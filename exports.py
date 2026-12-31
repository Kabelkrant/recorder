"""Maak een gewone MP4 alleen voor de duur van een download."""
from concurrent.futures import Future
import errno
import io
import os
import shutil
import stat
import subprocess
import tempfile
import threading

from transcode import FF


_lock = threading.Lock()
_jobs = {}


def remux(path, stamp, target):
    if shutil.disk_usage(path.parent).free < stamp[0] + 64 * 1024**2:
        raise OSError(errno.ENOSPC, "Onvoldoende ruimte voor de download")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or [info.st_size, info.st_mtime_ns] != stamp:
            raise ValueError("Gewijzigde proxy")
        # Linux: laat FFmpeg uitsluitend de al geopende bestanden gebruiken.
        # De uitvoer is seekable voor de MP4-index, zonder zichtbaar restbestand.
        out = target.fileno()
        subprocess.run(FF + ["-protocol_whitelist", "file", "-f", "mov", "-i", f"/proc/self/fd/{fd}",
                             "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy", "-movflags", "+faststart",
                             "-f", "mp4", f"/proc/self/fd/{out}"], pass_fds=(fd, out), check=True,
                       timeout=3600, stderr=subprocess.DEVNULL)
        if not os.fstat(out).st_size:
            raise OSError("Lege download")
    finally:
        os.close(fd)


class Export:
    def __init__(self, key):
        self.key = key
        self.users = 0
        self.ready = Future()

    def release(self):
        with _lock:
            self.users -= 1
            if self.users:
                return
            del _jobs[self.key]
        if self.ready.exception() is None:
            self.ready.result().close()


class Download(io.FileIO):
    """Iedere kijker heeft een eigen leespositie. WSGI sluit ook bij annulering."""
    job = None

    def close(self):
        try:
            super().close()
        finally:
            if self.job:
                job, self.job = self.job, None
                job.release()


def open_mp4(path, stamp):
    key = path, tuple(stamp)
    with _lock:
        # Laat ook bij meerdere grote downloads ruimte voor de speler en de API.
        if sum(job.users for job in _jobs.values()) >= 2:
            raise BlockingIOError("Er lopen al twee proxydownloads")
        first = key not in _jobs
        if first:
            _jobs[key] = Export(key)
        job = _jobs[key]
        job.users += 1
    try:
        if first:
            temp = None
            try:
                temp = tempfile.TemporaryFile(dir=path.parent)
                remux(path, stamp, temp)
                job.ready.set_result(temp)
            except BaseException as exc:
                job.ready.set_exception(exc)
                if temp is not None:
                    temp.close()
                raise
        result = Download(f"/proc/self/fd/{job.ready.result().fileno()}", "rb")
        result.job = job
        return result
    except BaseException:
        job.release()
        raise
