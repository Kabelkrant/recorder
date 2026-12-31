"""Voer FFmpeg uit het groeiende FTP-bestand, onafhankelijk van de downloadsnelheid."""
from contextlib import contextmanager
import errno
import os
from pathlib import Path
import re
import stat
import threading

import humax
import library as lib
import sidecar as sc


class Cancelled(Exception):
    pass


class Transfer:
    def __init__(self, job, message):
        if not isinstance(message, list) or len(message) != 4:
            raise ValueError("Ongeldige video-overdracht")
        name, count, device, inode = message
        if (not isinstance(name, str) or Path(name).is_absolute()
                or not re.fullmatch(r"\.recorder-[a-z0-9_]{8}\.humax-part", Path(name).name)
                or any(p.startswith((".", "#", "@")) for p in Path(name).parent.parts)
                or not all(type(v) is int for v in (count, device, inode))
                or not 0 < count < job["size"] <= job["total"]):
            raise ValueError("Ongeldige video-overdracht")
        path = sc.safe(lib.DATA, name)
        self.growing = job.get("phase") == "recording"
        self.sealed = False
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid()
                    or (info.st_dev, info.st_ino) != (device, inode)
                    or info.st_size < count or (not self.growing and info.st_size > job["size"])):
                raise ValueError("Onbekend downloadbestand")
        except BaseException:
            os.close(fd)
            raise
        self.fd = fd
        self.directory = path.parent
        self.number, self.title, self.size = job["id"], job["title"], job["size"]
        self.expected = device, inode, self.size
        self.total = job["total"]
        self.received = count
        self.available = count
        self.position = 0
        self.condition = threading.Condition()
        self.started = self.cancelled = False
        self.row = self.process = None

    def begin(self):
        with self.condition:
            if self.fd is None or self.started:
                return False
            self.started = True
            return True

    def close(self):
        with self.condition:
            if self.fd is not None:
                os.close(self.fd)
                self.fd = None

    def advance(self, job):
        with self.condition:
            if self.growing and not self.sealed:
                self.size = max(self.size, job["size"])
                self.total = max(self.total, job["total"])
                self.expected = (*self.expected[:2], self.size)
                self.sealed = job.get("phase") == "checking" and job["received"] >= self.size
            self.received = max(self.received, job["received"])
            self.available = min(self.size, self.received)
            self.condition.notify_all()

    def finish(self, number=None):
        """Koppel alleen de gecontroleerde opname aan de voorlopige conversie."""
        with self.condition:
            if self.fd is None or self.row:
                return
            try:
                if self.started and number == self.number and (not self.growing or self.sealed):
                    self.row = lib.claim(number, self.expected)
            finally:
                if self.row:
                    self.available = self.size
                else:
                    self.cancelled = True
                    if self.process:
                        self.process.kill()
                    if not self.started:
                        self.close()
                self.condition.notify_all()

    def check(self):
        if self.cancelled:
            raise Cancelled()

    def confirmed(self):
        # Laat FFmpeg de laatste fragmenten afsluiten tijdens de stabiliteitscontrole.
        with self.condition:
            self.condition.wait_for(lambda: self.row or self.cancelled)
            self.check()
            return self.row

    def protect_download(self):
        """Geef bij weinig vrije ruimte de resterende FTP-overdracht voorrang."""
        self.check()
        if not self.row:
            usage = os.fstatvfs(self.fd)
            if usage.f_bavail * usage.f_frsize < self.total - self.received + humax.DOWNLOAD_RESERVE:
                raise OSError(errno.ENOSPC, "Te weinig ruimte voor gelijktijdige conversie")

    def sample(self, limit):
        count = min(limit, self.size)
        with self.condition:
            self.condition.wait_for(lambda: self.cancelled or self.available >= count)
        self.protect_download()
        return os.pread(self.fd, count, 0)

    @contextmanager
    def pipe(self, process):
        """Een trage encoder blokkeert uitsluitend deze lezer, nooit de FTP-worker."""
        stopped = False
        self.position = 0
        errors = []

        def pump():
            try:
                with process.stdin as target:
                    while True:
                        with self.condition:
                            self.condition.wait_for(lambda: stopped or self.cancelled or
                                                   self.position < self.available or self.row or self.sealed)
                            if stopped or self.cancelled or self.position == self.size:
                                return
                            count = min(self.available - self.position, 262144)
                        block = os.pread(self.fd, count, self.position)
                        if not block:
                            raise OSError("Onvolledig downloadbestand")
                        target.write(block)
                        self.position += len(block)
            except OSError as exc:
                errors.append(exc)

        with self.condition:
            self.check()
            self.process = process
        reader = threading.Thread(target=pump, daemon=True)
        reader.start()
        try:
            yield
        finally:
            with self.condition:
                stopped = True
                self.process = None
                self.condition.notify_all()
            if process.poll() is None:
                process.kill()
            reader.join()
        self.check()
        if errors:
            raise errors[0]
        if not (self.row or self.sealed) or self.position != self.size:
            raise ValueError("Onvolledige videoinvoer")
