"""Webinterface, FTP-controles en wachtrij. Start één instantie per catalogus."""
from datetime import datetime, timedelta
import errno
from ipaddress import IPv4Address
from io import BytesIO
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import tempfile
import time

from flask import Flask, Response, abort, jsonify, request, send_file, session
from waitress import serve

import exports
import humax
import incoming
import sidecar as sc
import library as lib
import media
import monitor
import preferences as pref
import remnants

app = Flask(__name__)
app.config.update(MAX_CONTENT_LENGTH=8192, SECRET_KEY=secrets.token_bytes(32),
                  SESSION_COOKIE_NAME="recorder", SESSION_COOKIE_SAMESITE="Strict",
                  SESSION_COOKIE_HTTPONLY=True, PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
                  SESSION_REFRESH_EACH_REQUEST=False)
busy = threading.Lock()
video_wakeup = threading.Event()
video_guard = threading.Lock()
review = None
activity = None
sync_guard = threading.Lock()
sync_process = None
download = None
transfer = None
watch = monitor.Monitor()
SYNC_TASKS = ("Handmatige controle", "Automatische controle")
STOPPING = "Synchronisatie stoppen"


def protect_private(f):
    # Een NAS kan bij het aanmaken ruimere rechten van de map overnemen.
    # Controleer het geopende bestand vóór er een code in wordt geschreven.
    os.fchmod(f.fileno(), 0o600)
    if os.fstat(f.fileno()).st_mode & 0o777 != 0o600:
        raise PermissionError("Privébestand vereist rechten 0600.")


def init_login():
    if "access" in pref.OVERRIDES:
        app.config["LOGIN_CODE"] = pref.OVERRIDES["access"]
        return
    path = lib.CONFIG / "toegangscode.txt"
    if not path.exists():
        with path.open("x", encoding="ascii") as f:
            protect_private(f)
            f.write(secrets.token_urlsafe(24) + "\n")
    if path.is_symlink() or path.stat().st_mode & 0o077:
        raise PermissionError("Beperk de rechten van toegangscode.txt tot de eigenaar (0600).")
    code = path.read_text(encoding="ascii").strip()
    pref.validate("access", code)
    app.config["LOGIN_CODE"] = code


@app.before_request
def guard():
    if not any(IPv4Address(request.remote_addr) in network for network in pref.LAN):
        abort(403)
    if request.method == "POST" and (
        request.headers.get("Origin") not in ("http://" + request.host, "https://" + request.host)
        or not request.is_json
        or request.headers.get("X-Humax") != "1"
    ):
        abort(403)
    if request.endpoint not in ("login", "home", "static") and not session.get("authenticated"):
        abort(401)


@app.post("/api/login")
def login():
    body = request.get_json()
    code = body.get("code") if isinstance(body, dict) else None
    if not isinstance(code, str) or not code.isascii() or not secrets.compare_digest(
            code.strip(), app.config["LOGIN_CODE"]):
        abort(401)
    session.clear()
    session.permanent = True
    session["authenticated"] = True
    return "", 204


@app.post("/api/logout")
def logout():
    session.clear()
    return "", 204


@app.after_request
def headers(response):
    response.headers.update({
        "Content-Security-Policy": "default-src 'self'; media-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; object-src 'none'",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
        "X-Accel-Buffering": "no",
    })
    return response


@app.get("/")
def home():
    return app.send_static_file("index.html" if session.get("authenticated") else "login.html")


def download_status():
    current = download
    if not current:
        return None
    job, received_at = current
    # Gebruik het tijdstip van het laatste blok; bij stilstand daalt het gemiddelde.
    elapsed = job["ms"] / 1000 + max(0, time.monotonic() - received_at - 1)
    speed = round(job["received"] / elapsed) if elapsed >= 1 and job["received"] else None
    return {**job, "speed": speed}


@app.get("/api/progress")
def progress():
    return jsonify(download=download_status(), conversion=media.progress())


def sync_paused(opts=None):
    # Een opgeslagen pauze mag handmatig synchroniseren niet blokkeren,
    # ook niet als AUTO_SYNC via Compose is uitgezet.
    return bool(lib.get("paused") and (opts or lib.options())["automatic"])


@app.get("/api")
def overview():
    # Na de laatste downloadmelding moet de opname ook in de catalogus staan.
    # Lees de catalogus daarom pas na de twee voortgangsmetingen.
    downloading = download_status()
    converting = media.progress()
    items = lib.overview()
    stored = lib.local_options()
    opts = lib.options(stored)
    pin_set = lib.pin_set()
    local = set(stored) | {"access"}
    if pin_set:
        local.add("pin")
    sources = {k: pref.LOCKS.get(k, "Lokaal" if k in local else "Standaard") for k in pref.NAMES}
    running = app.config.get("LISTENER", pref.listener(opts))
    task = activity
    return jsonify(items=items, activity=task, can_stop=task in SYNC_TASKS, stopping=task == STOPPING,
                   tuner=watch.status(opts["automatic"] and lib.configured(opts), sync_paused(opts)),
                   configured=lib.configured(opts),
                   options=opts, sources=sources, locked=pref.LOCKS, pin_set=pin_set,
                   restart=running != pref.listener(opts),
                   report=lib.get("diagnose"), qsv=media.qsv_available(),
                   video_test=lib.get("video_test"), benchmark=lib.get("benchmark"), conversion=converting,
                   download=downloading, free=lib.free_bytes)


@app.get("/api/events")
def events():
    return jsonify(lib.events())


def changes(allowed):
    body = request.get_json()
    if not isinstance(body, dict) or not body or body.keys() - allowed:
        abort(400, "Onbekende of ontbrekende instelling.")
    for key, value in body.items():
        if key in pref.LOCKS:
            abort(409, f"{pref.LOCKS[key]} wordt beheerd via Docker.")
        if key != "current":
            try:
                pref.validate(key, value)
            except ValueError as exc:
                abort(400, str(exc))
    return body


@app.errorhandler(400)
@app.errorhandler(409)
def invalid(error):
    return error.description, error.code, {"Content-Type": "text/plain; charset=utf-8"}


def save_private(name, content):
    with tempfile.NamedTemporaryFile(mode="w", dir=lib.CONFIG, delete=False) as f:
        temp = Path(f.name)
        try:
            try:
                protect_private(f)
            except OSError:
                abort(409, f"Opslaan afgebroken: {name} vereist rechten 0600. Controleer de map /config.")
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
            temp.replace(lib.CONFIG / name)
        finally:
            temp.unlink(missing_ok=True)


@app.post("/api/options")
def settings():
    global watch
    body = changes({"host", "ftpPort", "pin", "interval", "automatic", "connectTimeout",
                    "stableChecks", "timezone", "days", "cleanup", "growing",
                    "bind", "port", "layout"})
    if not busy.acquire(False):
        return "Wacht tot de huidige taak klaar is.", 409
    try:
        stored = lib.local_options()
        for key in pref.VIDEO:
            stored.pop(key, None)
        pin = body.pop("pin", None)
        opts = lib.options(stored | body)
        address = pref.listener(opts)
        running = app.config.get("LISTENER")
        if address[1] in humax.DATA_PORTS:
            return "Poorten 51000–51003 zijn gereserveerd voor actieve FTP.", 400
        if {"bind", "port"} & body.keys() and address != running:
            try:
                with socket.socket() as sock:
                    sock.bind(address)
            except OSError:
                return "Dit webadres of deze poort is op de server niet beschikbaar.", 400
        if pin:
            save_private("ftp.json", json.dumps(["HumaxFTP", pin]))
        lib.refresh_pin()
        updates = {"options": stored | body}
        if body.get("automatic") is False:
            updates["paused"] = False
        lib.put_many(updates)
        if pin or body.keys() & {"host", "ftpPort", "interval", "automatic", "connectTimeout", "stableChecks", "growing"}:
            watch = monitor.Monitor()
        if "timezone" in body:
            pref.apply_timezone(opts["timezone"])
    finally:
        busy.release()
    lib.log("Instellingen opgeslagen.", "Systeem")
    return "", 204


@app.post("/api/access")
def access():
    body = changes({"access", "current"})
    current = body.get("current")
    if ("access" not in body or not isinstance(current, str) or not current.isascii()
            or not secrets.compare_digest(current.strip(), app.config["LOGIN_CODE"])):
        return "Controleer je huidige toegangscode.", 400
    save_private("toegangscode.txt", body["access"] + "\n")
    app.config["LOGIN_CODE"] = body["access"]
    app.secret_key = secrets.token_bytes(32)
    session.clear()
    lib.log("Toegangscode gewijzigd. Alle sessies zijn beëindigd.", "Systeem")
    return "", 204


@app.post("/api/video")
def video_options():
    body = changes(pref.VIDEO)
    lib.put_many(body)
    opts = lib.options()
    mode = {"cpu": "Alleen CPU", "auto": "Intel met CPU-terugval",
            "required": "Hardware verplicht, geen CPU-terugval"}[opts["encoder"]]
    speed = f"{opts['speed']}×" if opts["speed"] else "onbeperkt"
    lib.log(f"{mode} · {speed} · audio: {opts['audio']} · voorkeur: {opts['intel']}", "Video")
    return "", 204


@app.get("/api/items/<number>/info/<kind>")
def recording_info(number, kind):
    try:
        if kind == "program":
            return jsonify(fields=lib.program(number))
        if kind in ("media", "proxy"):
            return jsonify(media.details(number, kind == "proxy"))
    except BlockingIOError:
        abort(409, "Er loopt al een analyse. Probeer het zo opnieuw.")
    except (KeyError, ValueError, OSError):
        pass
    abort(404)


@app.post("/api/items/<number>/<action>")
def change(number, action):
    try:
        lib.change(number, action)
        if action == "retry":
            video_wakeup.set()
    except (KeyError, ValueError, FileNotFoundError):
        abort(404)
    return "", 204


@app.post("/api/remnants")
def old_proxies():
    global review
    body = request.get_json()
    if not isinstance(body, dict) or body.keys() - {"confirm"}:
        abort(400, "Ongeldige opdracht.")
    if not busy.acquire(False):
        abort(409, "Wacht tot de huidige taak klaar is.")
    try:
        if not body:
            review = None
            found = remnants.check(lib.DATA)
            code = secrets.token_hex(16) if found else None
            if found:
                review = code, time.monotonic() + 300, found
            return jsonify(review=code, files=[{"path": path, "size": file.size, "modified": file.modified//10**9}
                                              for path, (_, file) in found.items()])
        if not review or body["confirm"] != review[0] or time.monotonic() >= review[1]:
            abort(409, "De controle is verlopen. Zoek opnieuw naar oude proxy’s.")
        approved = review[2]
        review = None
        with humax.sync_lock(lib.DATA), sc.locked(lib.DATA):
            removed = remnants.check(lib.DATA, approved)
            lib.free_bytes = shutil.disk_usage(lib.DATA).free
        total = sum(file.size for _, file in removed.values())
        skipped = len(approved) - len(removed)
        lib.log(f"Oude proxyrestanten: {len(removed)} verwijderd ({total/1e6:.1f} MB), "
                f"{skipped} overgeslagen.", "Opschoning")
        return jsonify(removed=len(removed), skipped=skipped, size=total)
    except (OSError, ValueError):
        abort(409, "Controleer de maprechten en of er een synchronisatie actief is. Zoek daarna opnieuw.")
    finally:
        busy.release()


@app.get("/media/<number>/preview/<key>/<name>")
def preview(number, key, name):
    try:
        data, mime = media.preview_part(number, key, name)
        return send_file(BytesIO(data), mimetype=mime, conditional=True, etag=False)
    except (OSError, KeyError, ValueError):
        abort(404)


def download_mp4(path, stamp):
    if request.method == "HEAD":
        response = Response(mimetype="video/mp4")
        response.automatically_set_content_length = False
        return response
    try:
        file = exports.open_mp4(path, stamp)
    except BlockingIOError:
        return "Er lopen al twee proxydownloads. Probeer het straks opnieuw.", 503
    except (OSError, subprocess.SubprocessError) as exc:
        if getattr(exc, "errno", None) == errno.ENOSPC:
            return "Onvoldoende vrije ruimte voor de MP4-download.", 507
        return "De MP4-download kon niet worden gemaakt.", 500
    try:
        response = send_file(file, mimetype="video/mp4", download_name=path.name,
                             as_attachment=True, conditional=False, etag=False)
        response.content_length = os.fstat(file.fileno()).st_size
        return response.make_conditional(request, accept_ranges=True, complete_length=response.content_length)
    except BaseException:
        file.close()
        raise


@app.get("/media/<number>/<kind>")
def stream(number, kind):
    try:
        if kind == "poster":
            image = media.incoming_poster(number)
            if image:
                return send_file(BytesIO(image), mimetype="image/jpeg", etag=False)
        original, row = lib.current(number)
        if kind == "original":
            path, mime = original, "video/mp2t"
        elif ((kind == "poster" and lib.has_poster(row)) or
              (kind in ("proxy", "play") and row["proxy"] == "klaar")):
            ext, mime = (".jpg", "image/jpeg") if kind == "poster" else (".mp4", "video/mp4")
            if not sc.owned(original, row, ext):
                abort(404)
            path = original.with_suffix(ext)
            if kind == "proxy" and sc.hls_key(row):
                return download_mp4(path, row["local"][ext])
        else:
            abort(404)
        return send_file(path, mimetype=mime, download_name=path.name, conditional=True,
                         as_attachment=kind in ("original", "proxy"))
    except (KeyError, ValueError, FileNotFoundError):
        abort(404)


def read_progress(line):
    job = json.loads(line[len(lib.DOWNLOADING):])
    if job is None:
        return None
    if (not isinstance(job, dict) or set(job)-{"phase"} != {"id", "title", "recorded", "size", "total", "received", "ms"}
            or job.get("phase") not in (None, "recording", "checking")
            or not isinstance(job["title"], str) or not re.fullmatch("[0-9a-f]{32}", job["id"])
            or not all(type(job[key]) is int and 0 <= job[key] < 2**53
                       for key in ("size", "received", "total", "ms"))
            or not job["total"] or job["received"] > job["total"]
            or (job.get("phase") and not job["size"] <= job["total"])):
        raise ValueError("Ongeldige downloadvoortgang")
    datetime.fromisoformat(job["recorded"])
    return job, time.monotonic()


def end_transfer(number=None):
    global transfer
    active, transfer = transfer, None
    if active:
        active.finish(number)


def worker_line(line):
    global download, transfer
    if line.startswith(lib.DOWNLOADING):
        try:
            download = read_progress(line)
        except (ValueError, TypeError, RecursionError):
            download = None
        if transfer:
            if download and download[0]["id"] == transfer.number:
                transfer.advance(download[0])
            else:
                end_transfer()
        return
    if line.startswith(lib.INCOMING):
        if download and not transfer and activity != STOPPING:
            try:
                transfer = incoming.Transfer(download[0], json.loads(line[len(lib.INCOMING):]))
            except (OSError, ValueError, TypeError, RecursionError):
                return  # De gewone videowachtrij verwerkt de volledige opname.
            video_wakeup.set()
        return
    if not line.startswith(lib.DOWNLOADED):
        # Routinemeldingen van de FTP-worker horen niet in het permanente logboek.
        return
    try:
        message = json.loads(line[len(lib.DOWNLOADED):])
        if not isinstance(message, list) or len(message) != 2 or not all(isinstance(s, str) for s in message):
            raise ValueError("Ongeldige melding")
        lib.downloaded(*message)
        end_transfer(message[1])
        watch.published(message[1])
    except (OSError, ValueError, RuntimeError):
        lib.log("Opname bij de eindscan opnieuw controleren.", "Systeem")
        return
    finally:
        end_transfer()
        download = None
    video_wakeup.set()
    lib.log(f"Opname gedownload: {message[0]}")


def check_tuner():
    global activity, sync_process, download
    opts = lib.options()
    if activity == STOPPING or sync_paused(opts):
        return
    if activity == SYNC_TASKS[0]:
        opts["growing"] = False
    queue = watch.check(opts, lambda: activity == STOPPING)
    if not queue or activity == STOPPING:
        return
    growing = any(group.get("growing") for group in queue.values())
    # Eén FTP-sessie tegelijk. Als een controle tijdens de download valt,
    # geeft de worker de verbinding na de lopende set weer vrij.
    payload = json.dumps({"queue": queue, "next": watch.due if opts["automatic"] else None})
    cmd = [sys.executable, "-u", str(Path(__file__).with_name("worker.py"))]
    with sync_guard:
        if activity == STOPPING or sync_paused(opts):
            return
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True)
        sync_process = proc
    attempted = False
    try:
        with proc:
            try:
                proc.stdin.write(payload)
                proc.stdin.close()
            except BrokenPipeError:
                pass
            for line in proc.stdout:
                worker_line(line)
                attempted |= download is not None
    finally:
        end_transfer()
    with sync_guard:
        sync_process = None
        download = None
        stopped = activity == STOPPING
        activity = "Downloads afronden"
    if stopped or proc.returncode:
        watch.reset_samples()
        if not stopped and growing:
            watch.message = "Vroege download gestopt. Recorder probeert het opnieuw zodra de opname stabiel is."
        elif not stopped and proc.returncode == 3:
            watch.message = "Opname gewijzigd tijdens de download. Bij de volgende controle opnieuw meten."
        elif not stopped:
            watch.message = "Overdracht mislukt. Controleer FTP, vrije ruimte en bestandsrechten."
    # Na een harde stop kan er nog een tijdelijk bestand achtergebleven zijn.
    if attempted and not (growing and proc.returncode in (1, 3)):
        lib.index()
        video_wakeup.set()


def execute(kind):
    global activity, sync_process, download
    try:
        if kind == "Bibliotheek scannen":
            count = lib.index()
            video_wakeup.set()
            lib.log(f"Bibliotheek gescand: {count} opnames.", "Systeem")
            return
        if kind == "Diagnose":
            media.diagnose()
            return
        if kind == "Videotest":
            media.test_video()
            return
        if kind == "Prestatietest":
            lib.put("benchmark", media.benchmark())
            return
        check_tuner()
    except Exception as exc:
        if kind in SYNC_TASKS:
            watch.reset_samples()
            watch.message = "Controle onderbroken. Controleer de instellingen en maprechten."
            watch.due = time.monotonic() + lib.options()["interval"] * 60
            return
        if kind == "Prestatietest":
            lib.put("benchmark", {"error": "Test onderbroken. Controleer het logboek en /tmp."})
        lib.log("Taak afgebroken: " + type(exc).__name__, "Systeem")
    finally:
        if kind == "Prestatietest":
            video_guard.release()
        with sync_guard:
            if kind in SYNC_TASKS and (activity == STOPPING or sync_paused()):
                watch.reset_samples()
            sync_process = None
            download = None
            activity = None
        busy.release()


def launch(kind):
    global activity
    if not busy.acquire(False):
        return False
    if kind == "Prestatietest" and not video_guard.acquire(False):
        busy.release()
        return False
    with sync_guard:
        if kind in SYNC_TASKS and (sync_paused() or
                                  (kind == SYNC_TASKS[1] and not lib.options()["automatic"])):
            busy.release()
            return False
        activity = kind
    threading.Thread(target=execute, args=(kind,), daemon=True).start()
    return True


@app.post("/api/stop")
@app.post("/api/pause")
def stop_sync():
    global activity
    with sync_guard:
        if request.path == "/api/pause":
            if not lib.options()["automatic"]:
                abort(409, "Automatisch controleren staat uit.")
            lib.put("paused", True)
            if activity not in SYNC_TASKS:
                return "", 204
        elif activity == STOPPING:
            return "", 202
        elif activity not in SYNC_TASKS or (sync_process is not None and sync_process.poll() is not None):
            abort(409, "Er loopt geen synchronisatie meer.")
        if sync_process is not None:
            sync_process.terminate()
        activity = STOPPING
    return "", 202


@app.post("/api/resume")
def resume_sync():
    global watch
    with sync_guard:
        if activity in SYNC_TASKS or activity == STOPPING:
            abort(409, "Wacht tot de controle is gestopt.")
        if lib.get("paused"):
            lib.put("paused", False)
            watch = monitor.Monitor()
    return "", 204


@app.post("/api/start/<kind>")
def manual(kind):
    tasks = {"diagnose": "Diagnose", "sync": SYNC_TASKS[0], "video": "Videotest", "benchmark": "Prestatietest",
             "scan": "Bibliotheek scannen"}
    if kind not in tasks:
        abort(404)
    opts = lib.options()
    if kind == "sync" and not lib.configured(opts):
        return "Stel eerst het Humax-adres en de FTP-pincode in.", 400
    if kind == "sync" and sync_paused(opts):
        return "Hervat eerst de synchronisatie.", 409
    if not launch(tasks[kind]):
        return "Er loopt al een taak of conversie.", 409
    return "", 202


def schedule(now):
    opts = lib.options()
    if opts["automatic"] and lib.configured(opts) and not lib.get("paused") and now >= watch.due:
        launch(SYNC_TASKS[1])


def video_step():
    active = transfer
    if active and media.process_incoming(active):
        return True
    return media.process_next()


def loop(video=False):
    while True:
        try:
            if video:
                video_wakeup.clear()
                with video_guard:
                    if video_step():
                        continue
            else:
                schedule(time.monotonic())
        except Exception as exc:
            print("Achtergrondtaak:", type(exc).__name__, flush=True)
        if video:
            video_wakeup.wait(10)
        else:
            time.sleep(1)


if __name__ == "__main__":
    os.umask(0o077)
    init_login()
    lib.init()
    config = lib.options()
    for key, value in config.items():
        if key != "host" or value:
            pref.validate(key, value)
    pref.apply_timezone(config["timezone"])
    if config["port"] in humax.DATA_PORTS:
        sys.exit("WEB_PORT 51000–51003 is gereserveerd voor actieve FTP.")
    bind, port = app.config["LISTENER"] = pref.listener(config)
    app.config["SESSION_COOKIE_NAME"] = f"recorder_{config['port']}"
    lib.index(startup=True)
    lib.log("Humax gestart.", "Systeem")
    for video in (False, True):
        threading.Thread(target=loop, args=(video,), daemon=True).start()
    serve(app, host=bind, port=port, threads=8, max_request_body_size=8192)
