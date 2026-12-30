"""Webinterface, dagplanning en wachtrij. Start één instantie per catalogus."""
from datetime import datetime
from ipaddress import IPv4Address
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time

from flask import Flask, abort, jsonify, request, send_file
from waitress import serve

import humax
import library as lib
import media

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 8192
DOMAIN = os.environ.get("WEB_HOSTNAME", "recorder.example.org").lower()
GATEWAY = str(IPv4Address(os.environ.get("TRUSTED_PROXY", "127.0.0.1")))
BIND = IPv4Address(os.environ.get("WEB_BIND", "127.0.0.1"))
PORT = int(os.environ.get("WEB_PORT", "8045"))
busy = threading.Lock()
activity = None


@app.before_request
def guard():
    # Gebruik de echte TCP-afzender, nooit X-Forwarded-For.
    if request.remote_addr != GATEWAY or request.host != DOMAIN:
        abort(403)
    if request.method == "POST" and (
        request.headers.get("Origin") != "https://" + DOMAIN or not request.is_json
        or request.headers.get("X-Humax") != "1"
    ):
        abort(403)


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
    return app.send_static_file("index.html")


@app.get("/api")
def overview():
    with lib.db() as c:
        items = [dict(r) for r in c.execute("""SELECT id,title,recorded,size,locked,missing,
                 source IS NOT NULL AS managed,proxy,codec,duration FROM items
                 WHERE proxy!='offline' ORDER BY recorded DESC""")]
    return jsonify(items=items, activity=activity, configured=(lib.CONFIG / "ftp.json").exists(),
                   tuner=humax.HOST, timezone=os.environ.get("TZ", "Europe/Amsterdam"),
                   options=lib.options(), report=lib.get("diagnose"), free=shutil.disk_usage(lib.DATA).free)


@app.get("/api/events")
def events():
    with lib.db() as c:
        return jsonify([dict(r) for r in c.execute("SELECT * FROM events ORDER BY id DESC LIMIT 2000")])


def valid_options(body):
    windows = body.get("windows")
    if (type(body.get("cleanup")) is not bool or body.get("encoder") not in ("auto", "cpu", "qsv")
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
    lib.put("options", {k: body[k] for k in lib.DEFAULTS})
    lib.log("Instellingen opgeslagen.", "Systeem")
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
    if kind not in ("diagnose", "sync"):
        abort(404)
    if kind == "sync" and not (lib.CONFIG / "ftp.json").exists():
        return "Vul eerst de FTP-pincode in bij Instellingen.", 400
    if not launch("Diagnose" if kind == "diagnose" else "Handmatige synchronisatie", time.time() + 3600):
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
    if BIND.is_unspecified or BIND.is_multicast or not BIND.is_private:
        sys.exit("WEB_BIND vereist een specifiek intern IPv4-adres.")
    if not BIND.is_loopback and IPv4Address(GATEWAY).is_loopback:
        sys.exit("Gebruik een expliciete TRUSTED_PROXY voor een externe proxy.")
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]*[a-z0-9]", DOMAIN) or not 1024 <= PORT <= 65535:
        sys.exit("Ongeldige WEB_HOSTNAME of WEB_PORT.")
    if not humax.HOST or IPv4Address(humax.HOST).is_unspecified:
        sys.exit("Stel HUMAX_HOST in op het IPv4-adres van de tuner.")
    os.umask(0o077)
    lib.init()
    lib.index()
    lib.log("Humax gestart.", "Systeem")
    for video in (False, True):
        threading.Thread(target=loop, args=(video,), daemon=True).start()
    serve(app, host=str(BIND), port=PORT, threads=8, max_request_body_size=8192)
