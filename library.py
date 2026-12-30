"""Persistente catalogus. Alleen het FTP-manifest geeft toestemming tot opruimen."""
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sqlite3
import time

import humax
import preferences as pref

DATA = Path(os.environ.get("DATA_DIR", "/data"))
CONFIG = Path(os.environ.get("CONFIG_DIR", "/config"))
DEFAULTS = pref.DEFAULTS


@contextmanager
def db():
    con = sqlite3.connect(CONFIG / "humax.sqlite", timeout=15)
    con.row_factory = sqlite3.Row
    try:
        with con:
            yield con
    finally:
        con.close()


def init():
    (CONFIG / "proxies").mkdir(exist_ok=True)
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS items(
          id INTEGER PRIMARY KEY AUTOINCREMENT, path TEXT UNIQUE, source TEXT,
          title TEXT, recorded TEXT, size INTEGER, mtime INTEGER,
          locked INTEGER DEFAULT 0, missing INTEGER, checks INTEGER DEFAULT 0,
          proxy TEXT DEFAULT 'wachtrij', codec TEXT, duration REAL);
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, at TEXT, kind TEXT, message TEXT);
        """)
        c.execute("UPDATE items SET proxy='wachtrij' WHERE proxy='bezig'")


def log(message, kind="Sync"):
    with db() as c:
        c.execute("INSERT INTO events(at,kind,message) VALUES (?,?,?)",
                  (datetime.now().isoformat(" ", "seconds"), kind, message[:1000]))
        c.execute("DELETE FROM events WHERE id <= (SELECT max(id)-2000 FROM events)")


def get(key, default=None):
    with db() as c:
        row = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default


def put(key, value):
    with db() as c:
        c.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, json.dumps(value)))


def local_options():
    stored = get("options", {})
    encoder = get("encoder")
    if encoder is not None:
        stored["encoder"] = encoder
    return {k: v for k, v in stored.items() if k in DEFAULTS}


def options(stored=None):
    result = DEFAULTS | (local_options() if stored is None else stored)
    result.update({k: v for k, v in pref.OVERRIDES.items() if k in DEFAULTS})
    return result


def endpoint(opts=None):
    opts = opts or options()
    return humax.Endpoint(CONFIG / "ftp.json", opts["host"], opts["ftpPort"],
                          pref.OVERRIDES.get("pin"), opts["activeIp"])


def configured(opts=None):
    target = endpoint(opts)
    return bool(target.host and (target.pin or target.config.is_file()))


def safe(root, relative):
    path = root / relative
    if path.resolve() != path or root not in path.parents or ".." in path.parts:
        raise ValueError("Onveilig pad")
    return path


def proxy(row, ext="mp4"):
    return safe(CONFIG, f"proxies/{row['id']}.{ext}")


def manifest():
    path = safe(DATA, ".humax.json")
    return json.loads(path.read_text()) if path.exists() else {}


def managed(state):
    for source, entry in state.items():
        day = datetime.strptime(entry["day"], "%Y-%m-%d")
        for name, info in entry["files"].items():
            path = Path(name)
            if path.name != name or path.stem != Path(source).name:
                raise ValueError("Afwijkende manifestnaam")
            if path.suffix.lower() == ".ts":
                relative = humax.folder(day) / Path(source).parent / name
                yield str(relative), (source, info[0])


def index():
    known = dict(managed(manifest()))
    found = set()
    def failed(error):
        raise error
    with db() as c:
        for directory, _, names in os.walk(DATA, onerror=failed):
            for name in names:
                if not name.lower().endswith(".ts"):
                    continue
                path = Path(directory) / name
                if path.is_symlink() or not path.is_file():
                    continue
                rel = str(path.relative_to(DATA))
                found.add(rel)
                stat = path.stat()
                source, size = known.get(rel, (None, None))
                if size != stat.st_size:
                    source = None
                date = humax.recorded(path) or datetime.fromtimestamp(stat.st_mtime)
                title = re.sub(r"_\d{8}_\d{4}(?:_\d+)?$", "", path.stem)
                c.execute("""INSERT INTO items(path,source,title,recorded,size,mtime)
                    VALUES (?,?,?,?,?,?) ON CONFLICT(path) DO UPDATE SET
                    source=excluded.source, size=excluded.size, mtime=excluded.mtime,
                    proxy=CASE WHEN size!=excluded.size OR mtime!=excluded.mtime
                     THEN 'wachtrij' ELSE proxy END""",
                          (rel, source, title, date.isoformat(), stat.st_size, stat.st_mtime_ns))
        for row in c.execute("SELECT * FROM items").fetchall():
            if row["path"] not in found:
                # Behoud vergrendelingen, ook als het volume tijdelijk ontbreekt.
                c.execute("UPDATE items SET proxy='offline' WHERE id=?", (row["id"],))
            elif row["proxy"] == "offline" or (row["proxy"] == "klaar" and not proxy(row).is_file()):
                c.execute("UPDATE items SET proxy='wachtrij' WHERE id=?", (row["id"],))


def observe(first, second, complete=False, now=None):
    """Herstel aanwezigheid direct; tel afwezigheid alleen na een geslaagde taak."""
    now = int(time.time()) if now is None else now
    seen = {str(p.with_suffix("")) for p in set(first) | set(second)}
    videos = [{p for p in scan if p.suffix.lower() == ".ts"} for scan in (first, second)]
    confirmed = bool(videos[0]) and videos[0] == videos[1]
    opts = options()
    cleanup, days = opts["cleanup"], opts["days"]
    removed = []
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        for row in c.execute("SELECT * FROM items WHERE source IS NOT NULL").fetchall():
            if row["source"] in seen:
                c.execute("UPDATE items SET missing=NULL,checks=0 WHERE id=?", (row["id"],))
                continue
            if not complete or not confirmed or row["proxy"] == "offline":
                continue
            c.execute("UPDATE items SET missing=coalesce(missing,?),checks=checks+1 WHERE id=?",
                      (now, row["id"]))
            if (not cleanup or row["locked"] or row["checks"] < 1 or row["missing"] is None
                    or now - row["missing"] < days * 86400 or row["proxy"] == "bezig"):
                continue
            state = manifest()
            if dict(managed(state)).get(row["path"]) != (row["source"], row["size"]):
                continue
            video = safe(DATA, row["path"])
            if not video.is_file() or video.stat().st_mtime_ns != row["mtime"]:
                continue
            files = state[row["source"]]["files"]
            paths = [safe(DATA, video.parent / name) for name in files]
            if any(path.suffix.lower() not in humax.EXTENSIONS or
                   (path.exists() and path.stat().st_size != files[path.name][0]) for path in paths):
                continue
            for path in [proxy(row), proxy(row, "jpg"), *paths]:
                if path != video:
                    path.unlink(missing_ok=True)
            video.unlink()
            c.execute("DELETE FROM items WHERE id=?", (row["id"],))
            removed.append(row["title"])
    for title in removed:
        log(f"Na bewaartermijn ({days} d) verwijderd: {title}", "Opschoning")
