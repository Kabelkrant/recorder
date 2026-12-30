#!/usr/bin/env python3
"""Alleen lezen op de Humax; één lokale kopie per opname."""
import argparse
import contextlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import fcntl
import ftplib
from ipaddress import IPv4Address
from itertools import cycle
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import sys
import time

HOST = os.environ.get("HUMAX_HOST", "")
ROOT = "/media/My Video"
CONFIG = Path.home() / ".config" / "humax-sync" / "ftp.json"
DAYS = "Maandag Dinsdag Woensdag Donderdag Vrijdag Zaterdag Zondag".split()
EXTENSIONS = {".ts", ".nts", ".hmt", ".thm"}
DATA_PORTS = range(51000, 51004)
_ports = cycle(DATA_PORTS)


@dataclass(frozen=True)
class Endpoint:
    config: Path
    host: str
    port: int = 21
    pin: str | None = field(default=None, repr=False)
    active_ip: str = ""


class ActiveFTP(ftplib.FTP):
    active_ip = ""

    def ntransfercmd(self, cmd, rest=None):
        # Bind lokaal. Bij bridge-NAT moet PORT het LAN-adres van de host bevatten.
        with socket.socket() as listener:
            ip = self.sock.getsockname()[0]
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            for attempt in range(len(DATA_PORTS)):
                port = next(_ports)
                try:
                    listener.bind((ip, port))
                    break
                except OSError:
                    if attempt == len(DATA_PORTS) - 1:
                        raise
            listener.listen(1)
            listener.settimeout(self.timeout)
            self.sendport(self.active_ip or ip, port)
            response = self.sendcmd(cmd)
            if not response.startswith(("150", "125")):
                raise ftplib.error_reply(response)
            data, peer = listener.accept()
            if peer[0] != self.sock.getpeername()[0]:
                data.close()
                raise OSError("Onverwachte afzender op FTP-datapoort")
            data.settimeout(self.timeout)
            return data, None


@contextlib.contextmanager
def connect(config):
    endpoint = config if isinstance(config, Endpoint) else Endpoint(config, HOST)
    if not endpoint.host or IPv4Address(endpoint.host).is_unspecified:
        raise ValueError("Stel HUMAX_HOST in op het IPv4-adres van de tuner.")
    if endpoint.pin is None:
        if endpoint.config.stat().st_mode & 0o077:
            raise PermissionError("Beperk de rechten van ftp.json tot 0600")
        user, password = json.loads(endpoint.config.read_text())
    else:
        user, password = "HumaxFTP", endpoint.pin
    ftp = ActiveFTP(timeout=20)
    ftp.active_ip = endpoint.active_ip
    ftp.encoding = "utf-8"
    ftp.set_pasv(False)
    try:
        ftp.connect(endpoint.host, endpoint.port)
        ftp.login(user, password)
        ftp.cwd("My Video")
        if ftp.pwd().rstrip("/") not in (ROOT, "/mnt/hd2/My Video"):
            raise RuntimeError("Onverwachte FTP-map")
        yield ftp
        ftp.quit()
    finally:
        ftp.close()


def listing(ftp):
    files, dirs = {}, []
    rows = []
    ftp.retrlines("LIST", rows.append)
    for row in rows:
        fields = row.split(maxsplit=8)
        if len(fields) != 9:
            raise ValueError("Onbekend LIST-formaat")
        mode, _, _, _, size, month, day, stamp, name = fields
        if name in (".", ".."):
            continue
        if any(c in name for c in "/\\\r\n\0"):
            raise ValueError("Ongeldige FTP-naam")
        if mode.startswith("d"):
            dirs.append(name)
        elif mode.startswith("-") and Path(name).suffix.lower() in EXTENSIONS:
            files[name] = (int(size), month, day, stamp)
    return files, dirs


def enter(ftp, path):
    ftp.cwd(ROOT)
    for part in path.parts:
        ftp.cwd(part)


def scan(ftp, path=Path()):
    if len(path.parts) > 16:
        raise ValueError("Te veel submappen")
    enter(ftp, path)
    files, dirs = listing(ftp)
    result = {path / name: info for name, info in files.items()}
    for name in dirs:
        result.update(scan(ftp, path / name))
    return result


def recorded(path):
    match = re.search(r"_(\d{8}_\d{4})(?:_\d+)?$", path.stem)
    if match:
        try:
            return datetime.strptime(match[1], "%Y%m%d_%H%M")
        except ValueError:
            pass
    return None


def folder(day):
    return Path(day.strftime("%Y-%m")) / (day.strftime("%d ") + DAYS[day.weekday()])


def group(files, key):
    return {p: info for p, info in files.items() if p.with_suffix("") == key}


def unchanged(previous, current):
    # UNIX LIST kan bij oudere bestanden het tijdstip vervangen door een jaar.
    return previous == list(current) or (
        previous[:3] == list(current[:3]) and ":" in previous[3]
        and re.fullmatch(r"\d{4}", current[3]) is not None
    )


def save(path, state):
    temp = path.with_suffix(".tmp")
    with temp.open("w") as stream:
        json.dump(state, stream)
        stream.flush()
        os.fsync(stream.fileno())
    temp.replace(path)


class Changed(Exception):
    pass


def download(ftp, path, expected, target):
    size = expected[path][0]
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.parent / ("." + target.name + ".humax-part")
    temp.unlink(missing_ok=True)
    if shutil.disk_usage(target.parent).free < size + 256 * 1024**2:
        raise OSError("Onvoldoende vrije ruimte")
    start = time.monotonic()
    try:
        with temp.open("xb") as stream:
            def receive(data):
                if stream.tell() + len(data) > size:
                    raise Changed()
                stream.write(data)

            response = ftp.retrbinary("RETR " + path.name, receive, 262144)
            if not response.startswith("226") or stream.tell() != size:
                raise Changed()
            stream.flush()
            os.fsync(stream.fileno())
        current, _ = listing(ftp)
        actual = {path.parent / name: info for name, info in current.items()}
        if group(actual, path.with_suffix("")) != expected:
            raise Changed()
        temp.replace(target)
        return size / max(0.001, time.monotonic() - start)
    finally:
        temp.unlink(missing_ok=True)


def sync(config, dest, first, second, now, end):
    statefile = dest / ".humax.json"
    state = json.loads(statefile.read_text()) if statefile.exists() else {}
    videos = [p for p in second if p.suffix.lower() == ".ts"]
    speed = None
    failures = copied = skipped = delayed = 0
    for video in sorted(videos, key=lambda p: recorded(p) or now, reverse=True):
        key = video.with_suffix("")
        expected = group(second, key)
        if group(first, key) != expected or not second[video][0]:
            print("Gewijzigd of leeg, volgende nacht opnieuw:", video)
            delayed += 1
            continue
        day = (recorded(video) or (now - timedelta(days=1))).date()
        entry = state.setdefault(str(key), {"day": day.isoformat(), "files": {}})
        directory = dest / folder(datetime.strptime(entry["day"], "%Y-%m-%d")) / video.parent
        pending = []
        for path in sorted(expected, key=lambda p: p != video):
            target = directory / path.name
            if dest.resolve() not in target.resolve().parents or target.is_symlink():
                raise ValueError("Onveilig doelpad")
            previous = entry["files"].get(path.name)
            size = expected[path][0]
            if target.exists():
                if previous is None or target.stat().st_size != previous[0] or size < previous[0]:
                    print("Lokaal conflict; bestand behouden:", target)
                    failures += 1
                    pending = []
                    break
                if unchanged(previous, expected[path]):
                    skipped += 1
                    continue
            pending.append((path, target))
        if not pending:
            continue
        if speed and sum(expected[p][0] for p, _ in pending) / speed * 1.1 > end - time.time():
            print("Te weinig tijd, volgende nacht opnieuw:", video)
            delayed += 1
            continue
        save(statefile, state)
        try:
            with connect(config) as ftp:
                enter(ftp, video.parent)
                for path, target in pending:
                    print("Kopieer:", target, flush=True)
                    rate = download(ftp, path, expected, target)
                    if path == video:
                        speed = rate
                        print("Snelheid: %.2f MB/s" % (rate / 1e6))
                    entry["files"][path.name] = list(expected[path])
                    save(statefile, state)
                    copied += 1
        except Changed:
            print("Gewijzigd of onvolledig, uitgesteld:", video)
            delayed += 1
        except (ftplib.error_perm, ftplib.error_temp) as error:
            print("FTP-fout", str(error)[:3], video)
            failures += 1
    print(f"Bestanden: {copied} gekopieerd, {skipped} al aanwezig. "
          f"Opnames: {delayed} uitgesteld, {failures} fouten.")
    return int(bool(failures))


class Deadline(BaseException):
    pass


def stop(*_):
    raise Deadline()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, default=CONFIG)
    parser.add_argument("--doel", type=Path, default=Path("/data"))
    parser.add_argument("--sync", action="store_true", help="Kopieer tussen 01:00 en 02:00")
    args = parser.parse_args()
    now = datetime.now()
    end = now.replace(hour=2, minute=0, second=0, microsecond=0).timestamp()
    with contextlib.ExitStack() as stack:
        if args.sync:
            if now.hour != 1:
                raise RuntimeError("Buiten het tijdvenster 01:00–02:00")
            signal.signal(signal.SIGALRM, stop)
            signal.setitimer(signal.ITIMER_REAL, max(.01, end - time.time()))
            args.doel.mkdir(exist_ok=True)
            lock = stack.enter_context((args.doel / ".humax.lock").open("a"))
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for attempt in range(6):
            try:
                with connect(args.config) as ftp:
                    first = scan(ftp)
                break
            except (ConnectionError, socket.timeout, ftplib.error_temp):
                if not args.sync or attempt == 5:
                    raise
                time.sleep(30)
        print(f"{len(first)} bestanden, {sum(v[0] for v in first.values()) / 1e9:.2f} GB. "
              "Tweede meting over 90 seconden.", flush=True)
        time.sleep(90)
        with connect(args.config) as ftp:
            second = scan(ftp)
        if args.sync:
            return sync(args.config, args.doel, first, second, now, end)
        for path in sorted(first.keys() | second.keys()):
            if path.suffix.lower() == ".ts":
                date = recorded(path)
                stable = group(first, path.with_suffix("")) == group(second, path.with_suffix(""))
                print("stabiel" if stable else "gewijzigd", path, "→",
                      folder(date) if date else "vorige dag")
        return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Deadline:
        sys.exit("02:00 bereikt; onvoltooide overdracht afgebroken.")
    except ftplib.Error as exc:
        sys.exit("FTP-fout " + str(exc)[:3])
    except (OSError, RuntimeError, ValueError) as exc:
        sys.exit(str(exc))
