"""Volg één nieuwe Humax-opname. Houd de hele set voorlopig tot de bron stabiel is."""
from contextlib import ExitStack, contextmanager
from datetime import datetime
import os
from pathlib import Path
import re
import shutil
import tempfile
import time

import hmt
import humax
import monitor
import sidecar as sc


LAG = 120
MAX_SECONDS = 12 * 3600
MAX_HMT = 4 * 1024**2

# Zoek alleen TS-pakketten met een adaptation field van minstens 7 bytes.
PCR = re.compile(rb"\x47[\x00-\x7f].[\x20-\x3f\x60-\x7f\xa0-\xbf\xe0-\xff]"
                 rb"[\x07-\xb7]", re.S)


class Pacer:
    """Laat eerst een voorsprong inlopen, lees daarna op het tempo van de zender."""
    def __init__(self, age, size):
        self.started = time.monotonic()
        self.lead = max(15, age - LAG)
        self.seconds_per_byte = age / size
        self.position = 0
        self.tail = b""
        self.pid = self.last = None
        self.since = 0

    def feed(self, block):
        # Behoud gesplitste pakketkoppen. Controleer de volgende twee sync-bytes
        # voor zowel gewone TS (188) als Humax/M2TS (192).
        data = self.tail + block
        limit = max(0, len(data)-384)
        self.tail = data[limit:]
        pos = 0
        for match in PCR.finditer(data):
            i = match.start()
            if i >= limit:
                break
            if not data[i+5] & 0x10:  # PCR-vlag
                continue
            if not (data[i+188] == data[i+376] == 0x47 or data[i+192] == data[i+384] == 0x47):
                continue
            pid = (data[i+1] & 31)*256 + data[i+2]
            if self.pid is not None and self.pid != pid:
                continue
            self.pid = pid
            clock = int.from_bytes(data[i+6:i+11], "big") >> 7
            self.since += (i-pos)*self.seconds_per_byte
            delta = ((clock-self.last) % (1 << 33))/90000 if self.last is not None else 0
            # Bij een onderbreking of kloksprong opnieuw aansluiten op de schatting.
            self.position += delta if 0 < delta <= 2 and self.since <= 3 else self.since
            self.last, self.since, pos = clock, 0, i
        self.since += (limit-pos)*self.seconds_per_byte
        elapsed = time.monotonic()-self.started
        delay = self.position + self.since - self.lead - elapsed
        if elapsed > MAX_SECONDS or delay > 10:
            raise humax.Changed()
        if delay > 0:
            time.sleep(delay)


def inventory(ftp, video):
    rows, _ = humax.listing(ftp)
    files = humax.group({video.parent / n: s for n, s in rows.items()}, video.with_suffix(""))
    if video not in files or len({p.suffix.lower() for p in files}) != len(files):
        raise humax.Changed()
    return files


def read_hmt(ftp, files):
    path = next((p for p in files if p.suffix.lower()==".hmt"), None)
    if not path or not 0 < files[path][0] <= MAX_HMT:
        raise humax.Changed()
    buf = bytearray()

    def receive(chunk):
        if len(buf)+len(chunk) > MAX_HMT:
            raise humax.Changed()
        buf.extend(chunk)

    if (not ftp.retrbinary("RETR "+path.name, receive, 262144).startswith("226")
            or len(buf) != files[path][0]):
        raise humax.Changed()
    fields = hmt.parse(bytes(buf))
    if not fields.get("start"):
        raise humax.Changed()
    return fields


@contextmanager
def temporary(parent):
    with tempfile.NamedTemporaryFile(dir=parent, prefix=".recorder-", suffix=".humax-part", delete=False) as f:
        try:
            yield f
        finally:
            Path(f.name).unlink(missing_ok=True)


def follow(ftp, video, stream, initial, pacer, progress, on_video):
    next_space = 0
    temp = Path(stream.name)
    with stream:
        def receive(chunk):
            nonlocal on_video, next_space
            pos = stream.tell()
            if pos >= next_space:
                remaining = max(humax.VIDEO_BLOCK, initial-pos)
                if shutil.disk_usage(temp.parent).free < remaining+humax.DOWNLOAD_RESERVE:
                    raise OSError("Onvoldoende vrije ruimte")
                next_space = pos + humax.VIDEO_BLOCK
            pacer.feed(chunk)
            stream.write(chunk)
            if on_video and stream.tell() >= humax.VIDEO_BLOCK:
                stream.flush()
                on_video(temp, stream.tell())
                on_video = None
            progress.add(len(chunk), stream)

        ftp.receive_buffer = 256 * 1024
        response = ftp.retrbinary("RETR "+video.name, receive, 65536)
        size = stream.tell()
        if not response.startswith("226") or size < initial:
            raise humax.Changed()
        stream.flush()
        os.fsync(stream.fileno())
        return os.fstat(stream.fileno())


def check_target(movie):
    if any(sc.stamp(movie.with_suffix(ext)) for ext in sc.ORIGINALS | sc.DERIVED | {".json"}):
        raise humax.Changed()


def publish(root, movie, video, files, staged, description, original):
    with sc.locked(root), humax.finish_write():
        check_target(sc.safe(root, movie))
        current = staged[video].lstat()
        if (not os.path.samestat(current, original) or current.st_mtime_ns != original.st_mtime_ns
                or current.st_nlink != 1):
            raise humax.Changed()
        local = {}
        for path, temp in staged.items():
            stamp = sc.stamp(temp)
            if not stamp or stamp[0] != files[path][0]:
                raise humax.Changed()
            local[path.suffix.lower()] = stamp
        moved = {}
        try:
            # De .ts wordt als laatste zichtbaar. De encoder houdt dezelfde inode open.
            for path in sorted(staged, key=lambda p: p==video):
                target = movie.with_suffix(path.suffix.lower())
                staged[path].replace(target)
                moved[path] = target
            meta = sc.new(movie, datetime.fromisoformat(description["recorded"]), description)
            meta["local"] = local
            meta["source"] = {"path":str(video), "synced":datetime.now().isoformat(timespec="seconds"),
                              "files":{p.suffix.lower():list(s) for p,s in files.items()}}
            sc.write(movie, meta)
        except Exception:
            for path, target in reversed(moved.items()):
                if sc.stamp(target) == local[target.suffix]:
                    target.replace(staged[path])
            raise


def download(config, root, video, entry, opts, on_progress, on_video, on_complete):
    description = entry["description"]
    date = datetime.fromisoformat(description["recorded"])
    if (video.name.startswith(".") or str(video) in sc.managed(root)
            or opts["layout"]=="legacy" and any(p.startswith((".", "#", "@")) for p in video.parent.parts)):
        raise humax.Changed()
    movie = humax.destination(root, {}, video, date, opts["layout"])
    if not movie:
        raise humax.Changed()
    check_target(movie)
    with ExitStack() as stack:
        with humax.connect(config) as ftp:
            humax.enter(ftp, video.parent)
            files = inventory(ftp, video)
            fields = read_hmt(ftp, files)
            age = time.time()-fields["start"]
            initial = files[video][0]
            if not 30 <= age < MAX_SECONDS or initial < entry["files"][str(video)][0]:
                raise humax.Changed()
            movie.parent.mkdir(parents=True, exist_ok=True)
            stream = stack.enter_context(temporary(movie.parent))
            label = {**description, "title":fields.get("title") or description["title"]}
            if fields.get("scheduled"):
                label["recorded"] = datetime.fromtimestamp(fields["scheduled"]).isoformat()
            progress = humax.DownloadProgress(label, initial, initial, on_progress, growing=True)
            stack.callback(on_progress, None)
            original = follow(ftp, video, stream, initial, Pacer(age, initial), progress, on_video)
            size = original.st_size
            final = inventory(ftp, video)
            if final[video][0] != size or not files.keys() <= final.keys():
                raise humax.Changed()
            progress.details.update(phase="checking", size=size, total=sum(s[0] for s in final.values()))
            progress.add(0, force=True)

        # 226 betekent ook "het huidige einde bereikt". Controleer de héle set
        # opnieuw, zonder tijdens de wachttijd een FTP-verbinding te bezetten.
        checks = opts["stableChecks"]
        staged = {video:Path(stream.name)}
        for i in range(1, checks):
            time.sleep(monitor.MIN_STABLE/(checks-1))
            with humax.connect(config) as ftp:
                humax.enter(ftp, video.parent)
                if inventory(ftp, video) != final:
                    raise humax.Changed()
                if i < checks-1:
                    continue
                for path in final:
                    if path == video:
                        continue
                    placeholder = stack.enter_context(temporary(movie.parent))
                    placeholder.close()
                    target = staged[path] = Path(placeholder.name)
                    humax.download(ftp, path, final, target, progress=progress)
                    if path.suffix.lower()==".hmt":
                        saved = hmt.read(target, sc.stamp(target))
                        if (saved.get("start") != fields["start"]
                                or saved.get("channelNumber") != fields.get("channelNumber")
                                or not saved.get("end") or saved["end"] > time.time()):
                            raise humax.Changed()
        publish(root, movie, video, final, staged, description, original)
        on_complete(movie.relative_to(root), description["id"])
