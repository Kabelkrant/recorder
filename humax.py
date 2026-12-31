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
import stat
import sys
import time
import tempfile

import sidecar as sc

HOST = os.environ.get("HUMAX_HOST", "")
ROOT = "/media/My Video"
CONFIG = Path.home() / ".config" / "humax-sync" / "ftp.json"
DAYS = "Maandag Dinsdag Woensdag Donderdag Vrijdag Zaterdag Zondag".split()
EXTENSIONS = sc.ORIGINALS
DATA_PORTS = range(51000, 51004)
DOWNLOAD_RESERVE = 256 * 1024**2
VIDEO_BLOCK = 2 * 1024**2
_ports = cycle(DATA_PORTS)


@dataclass(frozen=True)
class Endpoint:
    config: Path
    host: str
    port: int = 21
    pin: str | None = field(default=None, repr=False)
    connect_timeout: int = 5


class UnexpectedDataPeer(OSError):
    """De verbinding op de datapoort komt niet van de FTP-server."""


class ActiveFTP(ftplib.FTP):
    receive_buffer = None

    def ntransfercmd(self, cmd, rest=None):
        # Gebruik voor PORT hetzelfde lokale adres als voor de controleverbinding.
        with socket.socket() as listener:
            ip = self.sock.getsockname()[0]
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if self.receive_buffer and cmd.startswith("RETR "):
                # De Humax kan anders ver vooruit sturen terwijl Recorder gedoseerd leest.
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, self.receive_buffer)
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
            self.sendport(ip, port)
            response = self.sendcmd(cmd)
            if not response.startswith(("150", "125")):
                raise ftplib.error_reply(response)
            data, peer = listener.accept()
            if peer[0] != self.sock.getpeername()[0]:
                data.close()
                raise UnexpectedDataPeer(
                    f"Onverwachte afzender op FTP-datapoort {port}. "
                    "Controleer of het netwerk het bronadres van de Humax behoudt.")
            data.settimeout(self.timeout)
            return data, None


class PinFileError(PermissionError):
    """Alleen vaste meldingen over het lokale bestand, zonder inloggegevens."""


def read_credentials(path):
    def open_local(name, flags):
        return os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK)

    try:
        with open(path, encoding="utf-8", opener=open_local) as f:
            mode = os.fstat(f.fileno()).st_mode
            if not stat.S_ISREG(mode) or mode & 0o077:
                raise PinFileError("Onveilige rechten op ftp.json. Beperk de toegang tot de eigenaar (0600).")
            data = json.load(f)
            if not isinstance(data, list) or len(data) != 2 or not all(isinstance(s, str) for s in data):
                raise PinFileError("Ongeldig ftp.json. Sla de FTP-pincode opnieuw op bij Instellingen.")
            return data
    except PinFileError:
        raise
    except FileNotFoundError:
        raise PinFileError("ftp.json ontbreekt. Sla de FTP-pincode op bij Instellingen.") from None
    except (OSError, ValueError):
        raise PinFileError("Kan het lokale pincodebestand ftp.json niet lezen. Controleer /config.") from None


@contextlib.contextmanager
def connect(config):
    endpoint = config if isinstance(config, Endpoint) else Endpoint(config, HOST)
    if not endpoint.host or IPv4Address(endpoint.host).is_unspecified:
        raise ValueError("Stel HUMAX_HOST in op het IPv4-adres van de tuner.")
    if endpoint.pin is None:
        user, password = read_credentials(endpoint.config)
    else:
        user, password = "HumaxFTP", endpoint.pin
    ftp = ActiveFTP(timeout=endpoint.connect_timeout)
    ftp.encoding = "utf-8"
    ftp.set_pasv(False)
    try:
        ftp.connect(endpoint.host, endpoint.port)
        ftp.timeout = 20
        ftp.sock.settimeout(20)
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
    if not ftp.retrlines("LIST", rows.append).startswith(("226", "250")):
        raise ValueError("Onvolledige FTP-lijst")
    for row in rows:
        fields = row.split(maxsplit=8)
        if len(fields) != 9:
            raise ValueError("Onbekend LIST-formaat")
        mode, _, _, _, size, month, day, stamp, name = fields
        if name in (".", ".."):
            continue
        if any(c in name for c in "/\\\r\n\0") or name in files or name in dirs:
            raise ValueError("Ongeldige FTP-naam")
        if mode.startswith("d"):
            dirs.append(name)
        elif mode.startswith("-") and Path(name).suffix.lower() in EXTENSIONS:
            if not size.isascii() or not size.isdigit():
                raise ValueError("Ongeldige FTP-grootte")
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


def folder(day, layout="YYYY-MM-DD"):
    if layout == "legacy":
        return Path(day.strftime("%Y-%m")) / (day.strftime("%d ") + DAYS[day.weekday()])
    if layout == "flat":
        return Path()
    pattern = {"YYYY-MM-DD": "%Y-%m-%d", "YYYY/MM/DD": "%Y/%m/%d", "YYYY-MM": "%Y-%m"}
    return Path(day.strftime(pattern[layout]))


def group(files, key):
    return {p: info for p, info in files.items() if p.with_suffix("") == key}


def unchanged(previous, current):
    # UNIX LIST kan bij oudere bestanden het tijdstip vervangen door een jaar.
    return previous == list(current) or (
        previous[:3] == list(current[:3]) and ":" in previous[3]
        and re.fullmatch(r"\d{4}", current[3]) is not None
    )


class Changed(Exception):
    pass


@contextlib.contextmanager
def sync_lock(root):
    """Hetzelfde exclusieve slot voor downloaden en herstel na een harde stop."""
    fd = os.open(root / ".humax.lock", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Ongeldig synchronisatieslot")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


@contextlib.contextmanager
def finish_write():
    # Een stop mag niet tussen het vervangen van de opname en haar JSON vallen.
    previous = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM, signal.SIGALRM})
    try:
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, previous)


class DownloadProgress:
    """Tel ontvangen bytes van de hele set, inclusief ontbrekende bijbestanden."""
    def __init__(self, description, size, total, send, *, growing=False):
        self.details = {k: description[k] for k in ("id", "title", "recorded")}
        self.details.update(size=size, total=total)
        if growing:
            self.details["phase"] = "recording"
        self.send = send
        self.received = self.reported = 0
        self.started = self.last = time.monotonic()
        send({**self.details, "received": 0, "ms": 0})

    def add(self, count, stream=None, *, force=False):
        self.received += count
        now = time.monotonic()
        growing = self.details.get("phase") == "recording"
        if growing and self.received > self.details["size"]:
            self.details.update(size=self.received, total=self.received)
        if (force or now - self.last >= 1 or self.received-self.reported >= VIDEO_BLOCK
                or (not growing and self.received == self.details["total"])):
            if stream:
                stream.flush()
            self.last = now
            self.reported = self.received
            self.send({**self.details, "received": self.received, "ms": int((now-self.started)*1000)})


def download(ftp, path, expected, target, commit=None, progress=None, on_video=None):
    size = expected[path][0]
    target.parent.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(target.parent).free < size + DOWNLOAD_RESERVE:
        raise OSError("Onvoldoende vrije ruimte")
    start = time.monotonic()
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".recorder-", suffix=".humax-part",
                                     delete=False) as stream:
        temp = Path(stream.name)
        try:
            def receive(data):
                nonlocal on_video
                if stream.tell() + len(data) > size:
                    raise Changed()
                stream.write(data)
                if on_video and VIDEO_BLOCK <= stream.tell() < size:
                    # Meld alleen al geschreven bytes. Een flush doet geen fsync.
                    stream.flush()
                    on_video(temp, stream.tell())
                    on_video = None
                if progress:
                    progress.add(len(data), stream)

            response = ftp.retrbinary("RETR " + path.name, receive, 262144)
            if not response.startswith("226") or stream.tell() != size:
                raise Changed()
            stream.flush()
            os.fsync(stream.fileno())
            current, _ = listing(ftp)
            actual = {path.parent / name: info for name, info in current.items()}
            if group(actual, path.with_suffix("")) != expected:
                raise Changed()
            if commit:
                commit(temp)
            else:
                temp.replace(target)
            return size / max(0.001, time.monotonic() - start)
        finally:
            temp.unlink(missing_ok=True)


def destination(dest, known, source, day, layout):
    if str(source) in known:
        return known[str(source)]
    directory = dest / folder(day, layout)
    if layout == "legacy":
        directory /= source.parent
    for i in range(1, 1001):
        name = source.stem if i == 1 else f"{source.stem}_{i}"
        movie = sc.safe(dest, directory / (name + ".ts"))
        try:
            meta = sc.read(movie)
        except ValueError:
            return None
        if not meta or not meta["source"] or meta["source"]["path"] == str(source):
            return movie
        # Twee Humax-mappen kunnen een opname met dezelfde naam bevatten.
    return None


def publish(dest, movie, video, path, expected, temp, stamp, identity, date, description=None):
    ext = path.suffix.lower()
    with sc.locked(dest), finish_write():
        target = sc.safe(dest, movie if ext == ".ts" else movie.with_suffix(ext))
        meta = sc.read(movie)
        if (sc.stamp(target) != stamp or (meta and meta["id"]) != identity
                or (meta and (not meta["source"] or meta["source"]["path"] != str(video)))):
            raise Changed()
        if ext != ".ts" and not sc.owned(movie, meta, ".ts"):
            raise Changed()
        temp.replace(target)
        if not meta:
            meta = sc.new(movie, date, description)
            meta["source"] = {"path": str(video), "files": {}}
        meta["source"]["files"][ext] = list(expected[path])
        meta["source"]["synced"] = datetime.now().isoformat(timespec="seconds")
        meta["local"][ext] = sc.stamp(target)
        if ext == ".ts":
            meta.update(proxy="wachtrij", codec=None, duration=None)
            meta.pop("pipeline", None)
        sc.write(movie, meta)
        return meta["id"]


def sync(config, dest, first, second, now, end, layout="YYYY-MM-DD", *, on_complete=None, on_progress=None,
         descriptions=None, next_check=None, on_video=None):
    known = sc.managed(dest)
    videos = [p for p in second if p.suffix.lower() == ".ts"]
    speed = None
    failures = copied = skipped = delayed = 0
    for video in sorted(videos, key=lambda p: recorded(p) or now, reverse=True):
        if next_check is not None and time.monotonic() >= next_check:
            break  # Eerst de inventaris verversen. Breek nooit een lopend bestand af.
        key = video.with_suffix("")
        expected = group(second, key)
        if (video.name.startswith(".") or len({p.suffix.lower() for p in expected}) != len(expected)
                or (layout == "legacy" and any(p.startswith((".", "#", "@")) for p in video.parent.parts))):
            print("Verborgen of dubbelzinnige naam, overgeslagen:", video)
            failures += 1
            continue
        if group(first, key) != expected or not second[video][0]:
            print("Gewijzigd of leeg, later opnieuw:", video)
            delayed += 1
            continue
        date = recorded(video) or (now - timedelta(days=1))
        movie = destination(dest, known, video, date, layout)
        if movie is None:
            print("Dubbele bron of metadataconflict:", video)
            failures += 1
            continue
        meta = sc.read(movie)
        identity = meta and meta["id"]
        if meta and (not meta["source"] or meta["source"]["path"] != str(video)):
            print("Lokale opname behouden:", movie)
            failures += 1
            continue
        files = meta["source"]["files"] if meta else {}
        pending = []
        for path in sorted(expected, key=lambda p: p != video):
            ext = path.suffix.lower()
            target = sc.safe(dest, movie if path == video else movie.with_suffix(ext))
            previous = files.get(ext)
            stamp = sc.stamp(target)
            size = expected[path][0]
            if stamp:
                if previous is None or not sc.owned(movie, meta, ext) or size < previous[0]:
                    print("Lokaal conflict; bestand behouden:", target)
                    failures += 1
                    pending = []
                    break
                if unchanged(previous, expected[path]):
                    skipped += 1
                    continue
            pending.append((path, target, stamp))
        if not pending:
            continue
        total = sum(expected[p][0] for p, _, _ in pending)
        if end is not None and speed and total / speed * 1.1 > end - time.time():
            print("Te weinig tijd, later opnieuw:", video)
            delayed += 1
            continue
        description = None if meta else (descriptions or {}).get(str(video)) or sc.describe(movie, date)
        progress = None
        try:
            with connect(config) as ftp:
                enter(ftp, video.parent)
                if on_progress and total:
                    progress = DownloadProgress(meta or description, second[video][0], total, on_progress)
                for path, target, stamp in pending:
                    def commit(temp):
                        nonlocal identity
                        identity = publish(dest, movie, video, path, expected, temp, stamp, identity, date,
                                           description)

                    print("Kopieer:", target, flush=True)
                    rate = download(ftp, path, expected, target, commit, progress,
                                    on_video if path == video else None)
                    if path == video:
                        speed = rate
                        print("Snelheid: %.2f MB/s" % (rate / 1e6))
                    copied += 1
            # Pas melden na de gecontroleerde overdracht van de hele set.
            if on_complete:
                on_complete(movie.relative_to(dest), identity)
        except Changed:
            print("Gewijzigd of onvolledig, uitgesteld:", video)
            delayed += 1
        except (ftplib.error_perm, ftplib.error_temp) as error:
            print("FTP-fout", str(error)[:3], video)
            failures += 1
        finally:
            if progress:
                on_progress(None)
    print(f"Bestanden: {copied} gekopieerd, {skipped} al aanwezig. "
          f"Opnames: {delayed} uitgesteld, {failures} fouten.")
    if delayed and not failures and end is None:
        return 3  # Opnieuw meten na een wijziging tijdens de overdracht.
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
            stack.enter_context(sync_lock(args.doel))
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
            return sync(args.config, args.doel, first, second, now, end,
                        os.environ.get("FOLDER_LAYOUT", "YYYY-MM-DD"))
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
