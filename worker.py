"""Afzonderlijk proces: de eindtijd geldt ook tijdens blokkerende FTP-verbindingen."""
from datetime import datetime
import ftplib
import json
import signal
import sys
import time

import humax
import library as lib


class Cancelled(BaseException):
    pass


def cancel(*_):
    raise Cancelled()


def notify(path, number):
    print(lib.DOWNLOADED + json.dumps([str(path), number]), flush=True)


def progress(status):
    print(lib.DOWNLOADING + json.dumps(status), flush=True)


def run(end):
    config = lib.endpoint()
    signal.signal(signal.SIGALRM, humax.stop)
    signal.signal(signal.SIGTERM, cancel)
    signal.setitimer(signal.ITIMER_REAL, max(.01, end - time.time()))
    with humax.sync_lock(lib.DATA):
        now = datetime.now()
        for attempt in range(6):
            try:
                with humax.connect(config) as ftp:
                    first = humax.scan(ftp)
                break
            except (ConnectionError, TimeoutError, ftplib.error_temp):
                if attempt == 5:
                    raise
                print("Tuner tijdelijk niet bereikbaar. Nieuwe poging over 30 seconden.")
                time.sleep(30)
        lib.observe(first, {})
        print(f"{len(first)} bestanden gevonden. Tweede meting over 90 seconden.")
        time.sleep(90)
        with humax.connect(config) as ftp:
            second = humax.scan(ftp)
        lib.observe(first, second)
        result = humax.sync(config, lib.DATA, first, second, now, end, lib.options()["layout"],
                            on_complete=notify, on_progress=progress)
        if not result and first == second and second:
            # Laat een al gestarte lokale opruiming altijd afmaken.
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            lib.observe(first, second, complete=True)
        else:
            print("Bewaartermijnen niet bijgewerkt: onvolledige, lege of veranderde inventaris.")
        return result


if __name__ == "__main__":
    try:
        sys.exit(run(float(sys.argv[1])))
    except Cancelled:
        sys.exit(2)
    except humax.Deadline:
        sys.exit("Eindtijd bereikt. Onvoltooide bestanden zijn uitgesteld.")
    except (humax.PinFileError, humax.UnexpectedDataPeer) as exc:
        sys.exit(str(exc))
    except ftplib.Error as exc:
        sys.exit("FTP-fout " + str(exc)[:3])
    except Exception as exc:
        sys.exit("Synchronisatie onderbroken: " + type(exc).__name__)
