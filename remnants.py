"""Handmatige controle van afgebroken proxy's uit Recorder t/m bèta 4."""
import fcntl
import os
from pathlib import Path
import re
import stat
import time
from typing import NamedTuple


# FFmpeg heeft de lengte van mdat nog niet ingevuld en de MP4-index ontbreekt.
UNFINISHED = (b"\x00\x00\x00\x20ftypisom\x00\x00\x02\x00isomiso2avc1mp41"
              b"\x00\x00\x00\x08free\x00\x00\x00\x00mdat")
AGE = 3600


class Identity(NamedTuple):
    device: int
    inode: int
    changed: int
    modified: int
    size: int


def identity(info):
    return Identity(info.st_dev, info.st_ino, info.st_ctime_ns, info.st_mtime_ns, info.st_size)


def inspect_folder(parent, name, approved=None):
    if not re.fullmatch(r"\.recorder-[a-z0-9_]{8}", name):
        return None
    folder = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        directory = os.fstat(folder)
        if directory.st_uid != os.geteuid() or os.listdir(folder) != ["proxy.mp4"]:
            return None
        info = os.stat("proxy.mp4", dir_fd=folder, follow_symlinks=False)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1
                or info.st_mtime > time.time() - AGE or info.st_size <= len(UNFINISHED)):
            return None
        snapshot = identity(directory), identity(info)
        if approved is not None and snapshot != approved:
            return None
        fd = os.open("proxy.mp4", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if identity(os.fstat(fd)) != snapshot[1] or os.read(fd, len(UNFINISHED)) != UNFINISHED:
                return None
            if approved is not None:
                if (identity(os.stat(name, dir_fd=parent, follow_symlinks=False)) != snapshot[0]
                        or identity(os.stat("proxy.mp4", dir_fd=folder, follow_symlinks=False)) != snapshot[1]):
                    return None
                os.unlink("proxy.mp4", dir_fd=folder)
                os.rmdir(name, dir_fd=parent)
            return snapshot
        finally:
            os.close(fd)
    finally:
        os.close(folder)


def check(root, approved=None):
    """Zonder eerdere selectie uitsluitend kijken. Volg nooit door de client opgegeven paden."""
    found = {}
    for folder, dirs, _, parent in os.fwalk(root, follow_symlinks=False):
        for name in dirs:
            if not name.startswith(".recorder-"):
                continue
            path = str((Path(folder) / name / "proxy.mp4").relative_to(root))
            if approved is not None and path not in approved:
                continue
            try:
                snapshot = inspect_folder(parent, name, None if approved is None else approved[path])
            except OSError:
                continue  # Verdwenen, bezet, een koppeling of onvoldoende rechten.
            if snapshot:
                found[path] = snapshot
        dirs[:] = [d for d in dirs if not d.startswith((".", "#", "@"))]
    return found
