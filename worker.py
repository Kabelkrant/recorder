"""Onderbreekbare download van de in het geheugen gecontroleerde opnames."""
from datetime import datetime
import ftplib
import json
from pathlib import Path
import signal
import sys

import humax
import growing
import library as lib


class Cancelled(BaseException):
    pass


def cancel(*_):
    raise Cancelled()


def notify(path, number):
    print(lib.DOWNLOADED + json.dumps([str(path), number]), flush=True)


def progress(status):
    print(lib.DOWNLOADING + json.dumps(status), flush=True)


def video(temp, count):
    info = temp.lstat()
    message = [str(temp.relative_to(lib.DATA)), count, info.st_dev, info.st_ino]
    print(lib.INCOMING + json.dumps(message), flush=True)


def run():
    signal.signal(signal.SIGTERM, cancel)
    request = json.load(sys.stdin)
    queue = request["queue"]
    files = {Path(p): tuple(stamp) for group in queue.values() for p, stamp in group["files"].items()}
    if any(p.is_absolute() or ".." in p.parts or p.suffix.lower() not in humax.EXTENSIONS for p in files):
        raise ValueError("Ongeldig bronpad")
    descriptions = {p: group["description"] for p, group in queue.items()}
    opts = lib.options()
    with humax.sync_lock(lib.DATA):
        if any(group.get("growing") for group in queue.values()):
            (path, entry), = queue.items()
            if not opts["automatic"] or not opts["growing"] or Path(path) not in files:
                return 3
            try:
                growing.download(lib.endpoint(opts), lib.DATA, Path(path), entry, opts, progress, video, notify)
            except humax.Changed:
                return 3
            return 0
        return humax.sync(lib.endpoint(opts), lib.DATA, files, files, datetime.now(), None, opts["layout"],
                          on_complete=notify, on_progress=progress, on_video=video, descriptions=descriptions,
                          next_check=request["next"])


if __name__ == "__main__":
    try:
        sys.exit(run())
    except Cancelled:
        sys.exit(2)
    except (humax.PinFileError, humax.UnexpectedDataPeer) as exc:
        sys.exit(str(exc))
    except ftplib.Error as exc:
        sys.exit("FTP-fout " + str(exc)[:3])
    except Exception as exc:
        sys.exit("Synchronisatie onderbroken: " + type(exc).__name__)
