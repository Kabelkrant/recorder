"""Vluchtige FTP-metingen. Stabiele sets gaan vóór een voorlopige overdracht."""
from dataclasses import dataclass
from datetime import datetime, timedelta
import ftplib
import time

import humax
import library as lib
import sidecar as sc


MIN_STABLE = 90


@dataclass
class Sample:
    files: dict
    since: float
    count: int
    description: dict
    growing: bool

    def stable(self, now, checks):
        return self.count >= checks and now - self.since >= MIN_STABLE


def local_matches(row, files):
    if not row:
        return False
    known = row["source"]["files"]
    for path, stamp in files.items():
        ext = path.suffix.lower()
        if ext not in row["present"] or ext not in known or not humax.unchanged(known[ext], stamp):
            return False
    return True


class Monitor:
    def __init__(self):
        self.due = 0
        self.last = None
        self.online = None
        self.message = ""
        self.tried = set()
        self.reset_samples()

    def reset_samples(self):
        self.samples = {}
        self.previous = {}
        self.equal_since = None
        self.equal_count = 0
        self.empty = None
        self.pending = {}

    def status(self, automatic, paused):
        return {"online": self.online, "last": self.last, "message": self.message, "paused": paused,
                "empty": None if paused else self.empty,
                "next": max(0, round(self.due - time.monotonic())) if automatic and not paused else None,
                "pending": [] if paused else list(self.pending.values())}

    def check(self, opts, cancelled):
        self.message = ""
        try:
            with humax.connect(lib.poll_endpoint(opts)) as ftp:
                files = humax.scan(ftp)
        except humax.PinFileError:
            self.message = "Controleer de opgeslagen FTP-pincode."
        except humax.UnexpectedDataPeer:
            self.message = "Onverwachte FTP-afzender. Controleer het netwerk."
        except ftplib.error_perm as error:
            self.message = "FTP-toegang geweigerd. Controleer de pincode." if str(error).startswith("530") else "FTP-toegang geweigerd."
        except (OSError, EOFError, ftplib.error_temp):
            self.message = "Humax offline of onbereikbaar"
        except (ftplib.Error, RuntimeError, ValueError):
            self.message = "FTP-inventaris onvolledig"
        else:
            self.online = True
            if cancelled():
                self.reset_samples()
                return {}
            return self.measure(files, time.monotonic(), opts["stableChecks"],
                                early=opts["automatic"] and opts["growing"])
        finally:
            self.last = int(time.time())
            self.due = time.monotonic() + opts["interval"] * 60
        self.online = False
        self.reset_samples()
        return {}

    def inventory_stable(self, files, now, checks):
        if self.equal_since is None or self.previous != files:
            self.equal_since, self.equal_count = now, 0
        self.equal_count += 1
        return self.equal_count >= checks and now - self.equal_since >= MIN_STABLE

    def measure(self, files, now, checks, *, early=False):
        if not files:
            # Een geslaagde maar lege LIST is alleen een aanwijzing voor de
            # interface. Onderbreek de downloadreeks en raak het bewaarbeleid niet.
            if self.previous:
                self.reset_samples()
            self.empty = "repeated" if self.inventory_stable(files, now, checks) else "checking"
            return {}
        self.empty = None
        if not any(p.suffix.lower() == ".ts" and not p.name.startswith(".") and stamp[0] > 0
                   for p, stamp in files.items()):
            # Zelfs een los bijbestand kan een eerdere afwezigheid ontkrachten.
            lib.observe({}, files)
            self.reset_samples()
            return {}
        groups = {}
        for path, stamp in files.items():
            groups.setdefault(path.with_suffix(""), {})[path] = stamp
        local = {row["source"]["path"]: row for row in lib.managed_rows()}
        samples, pending, queue = {}, {}, {}
        candidates = []
        for video, stamp in files.items():
            if video.suffix.lower() != ".ts" or video.name.startswith("."):
                continue
            group = groups[video.with_suffix("")]
            row = local.get(str(video))
            if local_matches(row, group):
                continue
            old = self.samples.get(video)
            prior = self.previous.get(video)
            grew = bool(prior and stamp[0] > prior[0])
            if old and old.files == group:
                sample = Sample(group, old.since, old.count+1, old.description, old.growing)
            else:
                date = humax.recorded(video) or datetime.now() - timedelta(days=1)
                desc = old.description if old else sc.describe(video, date)
                if row:
                    desc = {k: row[k] for k in ("id", "title", "recorded")}
                sample = Sample(group, now, 1, desc, grew)
            samples[video] = sample
            state = "growing" if sample.growing else "measuring"
            if video in self.tried:
                state = "deferred"
            if stamp[0] and sample.stable(now, checks):
                state = "queued"
                queue[str(video)] = {"description": sample.description,
                                      "files": {str(p): s for p, s in group.items()}}
            elif (early and grew and not row and video not in self.tried
                  and stamp[0] >= 8*1024**2 and any(p.suffix.lower()==".hmt" for p in group)):
                candidates.append(video)
            pending[sample.description["id"]] = {**sample.description, "size": stamp[0], "remote": state}
        # Na inhalen of uitval niet telkens opnieuw vanaf byte nul beginnen.
        self.tried.intersection_update(samples)
        if candidates and not queue:
            video = min(candidates, key=lambda p: (samples[p].description["recorded"], str(p)))
            self.tried.add(video)
            sample = samples[video]
            queue[str(video)] = {"description": sample.description, "growing": True,
                                 "files": {str(p): s for p, s in sample.files.items()}}
        self.samples, self.pending = samples, pending
        # Bewaarbeleid vereist twee gelijke volledige lijsten, ook na uitval.
        stable = self.inventory_stable(files, now, checks)
        lib.observe(self.previous, files, complete=stable and not queue)
        self.previous = files
        return queue

    def published(self, number):
        self.pending = {key: row for key, row in self.pending.items() if key != number}
