"""Een groeiende en daarna blijvende HLS-stream uit één gefragmenteerde MP4."""
from dataclasses import dataclass
from functools import lru_cache
import os
from pathlib import Path
import re
import secrets
import stat


@dataclass(frozen=True)
class Playlist:
    text: str
    ranges: dict
    seconds: float
    index: str

    def read(self, path, name, *, identity=None, stamp=None):
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("Onbekend videobestand")
            if identity is not None and (info.st_uid != os.geteuid() or identity != (info.st_dev, info.st_ino)):
                raise ValueError("Andere conversiepoging")
            if stamp is not None and [info.st_size, info.st_mtime_ns] != stamp:
                raise ValueError("Gewijzigde proxy")
            if name == "index.m3u8":
                end = "#EXT-X-ENDLIST\n" if stamp is not None else ""
                return (self.text + end).encode("ascii"), "application/vnd.apple.mpegurl"
            start, size = self.ranges[name]
            data = os.pread(fd, size, start)
            if len(data) != size:
                raise ValueError("Onvolledig fragment")
            return data, "video/mp4"
        finally:
            os.close(fd)


def playlist(init, parts, size, final):
    """Bewaar alleen getallen in de JSON, nooit paden of HLS-instructies."""
    if not 0 < init <= 65536:
        raise ValueError("Ongeldige initialisatie")
    offset = init
    ranges = {"init.mp4": (0, init)}
    micros = 0
    target = 2
    segments, index = [], [str(init)]
    for length, duration in parts:
        if not 0 < length <= 8*1024**2 or not 0 < duration <= 60000000 or len(segments) >= 50000:
            raise ValueError("Ongeldig fragment")
        name = f"{len(segments)}.m4s"
        ranges[name] = (offset, length)
        seconds = duration / 1000000
        segments.append(f"#EXTINF:{seconds:.6f},\n{name}\n")
        # Een duur van twee seconden is de standaard en hoeft niet in de index.
        index.append(str(length) if duration == 2000000 else f"{length}:{duration}")
        micros += duration
        target = max(target, round(seconds))
        offset += length
    if final and (not segments or offset != size):
        raise ValueError("Onvolledige fragmentindex")
    if not final and (len(segments) < 2 or offset > size):
        return None
    manifest = ("#EXTM3U\n#EXT-X-VERSION:7\n#EXT-X-PLAYLIST-TYPE:EVENT\n"
                f"#EXT-X-TARGETDURATION:{target}\n#EXT-X-MEDIA-SEQUENCE:0\n"
                '#EXT-X-INDEPENDENT-SEGMENTS\n#EXT-X-START:TIME-OFFSET=0\n#EXT-X-MAP:URI="init.mp4"\n')
    return Playlist(manifest + "".join(segments), ranges, micros / 1000000, ",".join(index))


@lru_cache(maxsize=4)
def restore(index, size):
    """Houd alleen de laatst gebruikte afspeellijsten uitgewerkt in het geheugen."""
    fields = iter(index.split(",", 50001))
    init = int(next(fields))

    def parts():
        for field in fields:
            length, sep, duration = field.partition(":")
            yield int(length), int(duration) if sep else 2000000

    return playlist(init, parts(), size, True)


def parse(text, size, filename, final):
    name = re.escape(filename)
    header = re.search(rf'^#EXT-X-MAP:URI="{name}",BYTERANGE="(\d+)@0"$', text, re.M)
    if not header or (final and not text.rstrip().endswith("#EXT-X-ENDLIST")):
        raise ValueError("Onvolledige afspeellijst")
    init = int(header[1])

    def parts():
        offset = init
        pattern = rf"^#EXTINF:(\d+(?:\.\d+)?),\n#EXT-X-BYTERANGE:(\d+)@(\d+)\n{name}$"
        for match in re.finditer(pattern, text, re.M):
            duration, length, start = float(match[1]), int(match[2]), int(match[3])
            if start != offset or not 0 < duration <= 60:
                raise ValueError("Ongeldig fragmentbereik")
            yield length, round(duration * 1000000)
            offset += length

    return playlist(init, parts(), size, final)


class Preview:
    def __init__(self, directory, filename="stream.mp4"):
        self.key = secrets.token_hex(12)
        self.video = Path(directory) / filename
        self.index = self.video.with_name("stream.m3u8")
        self.playlist = self.identity = self.stamp = None

    def update(self, final=False):
        # Alleen de encoder leest het tijdelijke manifest. Statusverzoeken blijven in RAM.
        try:
            fd = os.open(self.index, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as index:
                stamp = os.fstat(fd)
                if not owned(stamp) or stamp.st_size > 4*1024**2:
                    raise ValueError("Ongeldige afspeellijst")
                signature = stamp.st_ino, stamp.st_size, stamp.st_mtime_ns
                if not final and self.stamp == signature:
                    return
                info = self.video.lstat()
                identity = info.st_dev, info.st_ino
                if not owned(info) or self.identity not in (None, identity):
                    raise ValueError("Onbekend videobestand")
                listing = parse(index.read(stamp.st_size).decode("ascii"), info.st_size, self.video.name, final)
            if listing:
                self.identity = identity
                self.playlist = listing
                self.stamp = signature
        except (OSError, ValueError):
            # Tijdens het schrijven kan de index kort ontbreken. Controleer hem
            # altijd volledig voordat de proxy definitief wordt opgeslagen.
            if final:
                raise

    def read(self, name):
        listing = self.playlist
        if not listing:
            raise KeyError(name)
        return listing.read(self.video, name, identity=self.identity)


def owned(info):
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.geteuid()
