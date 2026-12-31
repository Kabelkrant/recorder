"""Publiceer alleen afgesloten HLS-fragmenten van de huidige FFmpeg-poging."""
from dataclasses import dataclass
import os
from pathlib import Path
import re
import secrets
import stat
import threading


_handoffs = {}
_lock = threading.Lock()


def handoff(number, key, name):
    with _lock:
        stream, fd = _handoffs[number, key]
        copy = os.dup(fd)
    return stream.read(name, copy)


@dataclass(frozen=True)
class Playlist:
    text: str
    ranges: dict
    seconds: float
    identity: tuple


def parse(text, info):
    """Vertaal FFmpeg-bereiken naar vaste, afzonderlijk opvraagbare fragmenten.

    Geef geen paden of andere instructies uit het tijdelijke bestand door.
    """
    header = re.search(r'^#EXT-X-MAP:URI="stream\.mp4",BYTERANGE="(\d+)@0"$', text, re.M)
    if not header:
        raise ValueError("Initialisatie ontbreekt")
    offset = int(header[1])
    if not 0 < offset <= 65536:
        raise ValueError("Ongeldige initialisatie")
    ranges = {"init.mp4": (0, offset)}
    seconds = 0
    target = 2
    segments = []
    for match in re.finditer(r"^#EXTINF:(\d+(?:\.\d+)?),\n#EXT-X-BYTERANGE:(\d+)@(\d+)\nstream\.mp4$", text, re.M):
        length, size, start = float(match[1]), int(match[2]), int(match[3])
        if start != offset or not 0 < size <= 8*1024**2 or not 0 < length <= 60:
            raise ValueError("Ongeldig fragment")
        name = f"{len(segments)}.m4s"
        ranges[name] = (offset, size)
        segments.append(f"#EXTINF:{length:.6f},\n{name}\n")
        seconds += length
        target = max(target, round(length))
        offset += size
    if len(segments) < 2 or offset > info.st_size:
        return None
    manifest = ("#EXTM3U\n#EXT-X-VERSION:7\n#EXT-X-PLAYLIST-TYPE:EVENT\n"
                f"#EXT-X-TARGETDURATION:{target}\n#EXT-X-MEDIA-SEQUENCE:0\n"
                '#EXT-X-INDEPENDENT-SEGMENTS\n#EXT-X-START:TIME-OFFSET=0\n#EXT-X-MAP:URI="init.mp4"\n')
    # De gewone MP4 neemt de sessie over zodra die gecontroleerd en gepubliceerd is.
    return Playlist(manifest + "".join(segments), ranges, seconds, (info.st_dev, info.st_ino))


class Preview:
    def __init__(self, directory):
        self.key = secrets.token_hex(12)
        self.video = Path(directory) / "stream.mp4"
        self.index = self.video.with_suffix(".m3u8")
        self.playlist = None
        self.stamp = None
        self.requested = False

    def update(self):
        # Alleen de encoder leest het manifest. Statusverzoeken blijven in RAM.
        try:
            fd = os.open(self.index, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as index:
                stamp = os.fstat(fd)
                if not owned(stamp) or stamp.st_size > 4*1024**2:
                    return
                signature = stamp.st_ino, stamp.st_size, stamp.st_mtime_ns
                if self.stamp == signature:
                    return
                info = self.video.lstat()
                if not owned(info) or (self.playlist and self.playlist.identity != (info.st_dev, info.st_ino)):
                    return
                listing = parse(index.read(stamp.st_size).decode("ascii"), info)
            if listing:
                self.playlist = listing
                self.stamp = signature
        except (OSError, ValueError):
            # Een ontbrekend of afwijkend manifest mag de MP4 niet blokkeren.
            return

    def open_video(self, listing):
        fd = os.open(self.video, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if not owned(info) or (info.st_dev, info.st_ino) != listing.identity:
                raise ValueError("Onbekend videobestand")
            return fd
        except (OSError, ValueError):
            os.close(fd)
            raise

    def finish(self, number, on_close=None):
        """Laat lopende verzoeken afronden na de atomaire wissel naar MP4."""
        if not self.requested or not self.playlist:
            return
        try:
            fd = self.open_video(self.playlist)
        except (OSError, ValueError):
            return
        token = (number, self.key)
        with _lock:
            _handoffs[token] = self, fd

        def expire():
            with _lock:
                _, original = _handoffs.pop(token)
            os.close(original)
            if on_close:
                on_close()

        # De map verdwijnt meteen. Alleen een geopende bestandsdescriptor
        # overbrugt de tijd tot de eerstvolgende statusupdate van de speler.
        timer = threading.Timer(10, expire)
        timer.daemon = True
        try:
            timer.start()
        except RuntimeError:
            expire()

    def read(self, name, fd=None):
        try:
            listing = self.playlist
            if not listing:
                raise KeyError(name)
            if name == "index.m3u8":
                self.requested = True
                end = "#EXT-X-ENDLIST\n" if fd is not None else ""
                return (listing.text + end).encode("ascii"), "application/vnd.apple.mpegurl"
            start, size = listing.ranges[name]
            if fd is None:
                fd = self.open_video(listing)
            data = os.pread(fd, size, start)
            if len(data) != size:
                raise ValueError("Onvolledig fragment")
            return data, "video/mp4"
        finally:
            if fd is not None:
                os.close(fd)


def owned(info):
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.geteuid()
