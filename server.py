"""Webinterface, dagplanning en wachtrij. Start één instantie per catalogus."""
from datetime import datetime, timedelta
from ipaddress import IPv4Address, IPv4Network
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time

from flask import Flask, abort, jsonify, request, send_file, session
from waitress import serve

import humax
import library as lib
import media

app = Flask(__name__)
BIND = IPv4Address(os.environ.get("WEB_BIND", "127.0.0.1"))
PORT = int(os.environ.get("WEB_PORT", "8045"))
LAN = tuple(map(IPv4Network, ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
app.config.update(MAX_CONTENT_LENGTH=8192, SECRET_KEY=secrets.token_bytes(32),
                  SESSION_COOKIE_NAME=f"recorder_{PORT}", SESSION_COOKIE_SAMESITE="Strict",
                  SESSION_COOKIE_HTTPONLY=True, PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
                  SESSION_REFRESH_EACH_REQUEST=False)
busy = threading.Lock()
activity = None


def init_login():
    path = lib.CONFIG / "toegangscode.txt"
    if not path.exists():
        with path.open("x", encoding="ascii") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(secrets.token_urlsafe(24) + "\n")
    if path.is_symlink() or path.stat().st_mode & 0o077:
        raise PermissionError("Beperk de rechten van toegangscode.txt tot de eigenaar (0600).")
    code = path.read_text(encoding="ascii").strip()
    if len(code) < 24:
        raise ValueError("Ongeldige toegangscode.txt. Stop Recorder en verplaats het bestand.")
    app.config["LOGIN_CODE"] = code


@app.before_request
def guard():
    if not any(IPv4Address(request.remote_addr) in network for network in LAN):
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
        "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
        "X-Accel-Buffering": "no",
    })
    return response


@app.get("/")
def home():
    return app.send_static_file("index.html" if session.get("authenticated") else "login.html")


@app.get("/api")
def overview():
    with lib.db() as c:
        items = [dict(r) for r in c.execute("""SELECT id,title,recorded,size,locked,missing,
                 source IS NOT NULL AS managed,proxy,codec,duration FROM items
                 WHERE proxy!='offline' ORDER BY recorded DESC""")]
    return jsonify(items=items, activity=activity, configured=(lib.CONFIG / "ftp.json").exists(),
                   tuner=humax.HOST, timezone=os.environ.get("TZ", "Europe/Amsterdam"),
                   options=lib.options(), report=lib.get("diagnose"), qsv=media.qsv_available(),
                   video_test=lib.get("video_test"), free=shutil.disk_usage(lib.DATA).free)


@app.get("/api/events")
def events():
    with lib.db() as c:
        return jsonify([dict(r) for r in c.execute("SELECT * FROM events ORDER BY id DESC LIMIT 2000")])


def valid_options(body):
    windows = body.get("windows")
    if (type(body.get("cleanup")) is not bool
            or not isinstance(windows, list) or len(windows) > 24):
        return False
    for pair in windows:
        if not isinstance(pair, list) or len(pair) != 2 or not all(
                isinstance(t, str) and re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", t) for t in pair):
            return False
    last = ""
    for start, end in sorted(windows):
        if start >= end or start < last:
            return False
        last = end
    return True


@app.post("/api/options")
def settings():
    body = request.get_json()
    if not isinstance(body, dict) or not valid_options(body):
        return "Kies geldige, niet-overlappende tijden binnen één dag.", 400
    pin = body.get("pin")
    if pin:
        if not isinstance(pin, str) or not re.fullmatch("[0-9]{4}", pin):
            return "Gebruik een pincode van vier cijfers.", 400
        if not busy.acquire(False):
            return "Wacht tot de huidige taak klaar is.", 409
        try:
            humax.save(lib.CONFIG / "ftp.json", ["HumaxFTP", pin])
        finally:
            busy.release()
    lib.put("options", {"windows": body["windows"], "cleanup": body["cleanup"]})
    lib.log("Instellingen opgeslagen.", "Systeem")
    return "", 204


@app.post("/api/video")
def video_options():
    body = request.get_json()
    if not isinstance(body, dict) or body.get("encoder") not in ("auto", "cpu"):
        return "Ongeldige videoinstelling.", 400
    lib.put("encoder", body["encoder"])
    lib.log("Intel Quick Sync met CPU-terugval" if body["encoder"] == "auto"
            else "Conversie via CPU ingesteld", "Video")
    return "", 204


@app.post("/api/items/<int:number>/<action>")
def change(number, action):
    with lib.db() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT * FROM items WHERE id=?", (number,)).fetchone()
        if not row:
            abort(404)
        if action in ("lock", "unlock"):
            c.execute("UPDATE items SET locked=? WHERE id=?", (action == "lock", number))
        elif action == "retry":
            c.execute("UPDATE items SET proxy='wachtrij' WHERE id=? AND proxy='fout'", (number,))
        else:
            abort(404)
    return "", 204


@app.get("/media/<int:number>/<kind>")
def stream(number, kind):
    with lib.db() as c:
        row = c.execute("SELECT * FROM items WHERE id=?", (number,)).fetchone()
    if not row:
        abort(404)
    original = lib.safe(lib.DATA, row["path"])
    if kind == "original":
        path, mime, filename = original, "video/mp2t", original.name
    elif row["proxy"] == "klaar" and kind in ("proxy", "play"):
        path, mime, filename = lib.proxy(row), "video/mp4", original.stem + ".360p.mp4"
    elif row["proxy"] == "klaar" and kind == "poster":
        path, mime, filename = lib.proxy(row, "jpg"), "image/jpeg", "poster.jpg"
    else:
        abort(404)
    if not path.is_file():
        abort(404)
    return send_file(path, mimetype=mime, download_name=filename, conditional=True,
                     as_attachment=kind in ("original", "proxy"))


def execute(kind, end):
    global activity
    try:
        if kind == "Diagnose":
            media.diagnose()
            return
        if kind == "Videotest":
            media.test_video()
            return
        lib.log(f"{kind} gestart tot {datetime.fromtimestamp(end):%H:%M}.")
        cmd = [sys.executable, "-u", str(Path(__file__).with_name("worker.py")), str(end)]
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) as proc:
            for line in proc.stdout:
                lib.log(line.strip())
        lib.index()
        lib.log("Synchronisatie afgerond." if not proc.returncode else "Synchronisatie niet volledig.")
    except Exception as exc:
        lib.log("Taak afgebroken: " + type(exc).__name__, "Systeem")
    finally:
        activity = None
        busy.release()


def launch(kind, end=None):
    global activity
    if not busy.acquire(False):
        return False
    activity = kind
    threading.Thread(target=execute, args=(kind, end), daemon=True).start()
    return True


@app.post("/api/start/<kind>")
def manual(kind):
    tasks = {"diagnose": "Diagnose", "sync": "Handmatige synchronisatie", "video": "Videotest"}
    if kind not in tasks:
        abort(404)
    if kind == "sync" and not (lib.CONFIG / "ftp.json").exists():
        return "Vul eerst de FTP-pincode in bij Instellingen.", 400
    if not launch(tasks[kind], time.time() + 3600):
        return "Er loopt al een taak.", 409
    return "", 202


def schedule(now):
    if not (lib.CONFIG / "ftp.json").exists():
        return
    for start, stop in lib.options()["windows"]:
        if start <= now.strftime("%H:%M") < stop:
            key = f"{now.date()} {start}"
            end = datetime.fromisoformat(f"{now.date()}T{stop}").timestamp()
            if (lib.get("last") != key and end - now.timestamp() > 90
                    and launch("Geplande synchronisatie", end)):
                lib.put("last", key)


def loop(video=False):
    while True:
        try:
            if video:
                if media.process_next():
                    continue
            else:
                schedule(datetime.now())
        except Exception as exc:
            print("Achtergrondtaak:", type(exc).__name__, flush=True)
        time.sleep(10)


if __name__ == "__main__":
    if not any(BIND in network for network in LAN):
        sys.exit("WEB_BIND vereist een specifiek intern IPv4-adres.")
    if not 1024 <= PORT <= 65535:
        sys.exit("Ongeldige WEB_PORT.")
    if not humax.HOST or IPv4Address(humax.HOST).is_unspecified:
        sys.exit("Stel HUMAX_HOST in op het IPv4-adres van de tuner.")
    os.umask(0o077)
    init_login()
    lib.init()
    lib.index()
    lib.log("Humax gestart.", "Systeem")
    for video in (False, True):
        threading.Thread(target=loop, args=(video,), daemon=True).start()
    serve(app, host=str(BIND), port=PORT, threads=8, max_request_body_size=8192)
