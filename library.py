"""Index in het geheugen. De lokale opname en haar JSON-bestand zijn leidend."""
from datetime import datetime
from dataclasses import replace
import json
import os
from pathlib import Path
import shutil
import stat
import time
from zoneinfo import ZoneInfo

import hmt
import humax
import preferences as pref
import sidecar as sc

DATA = Path(os.environ.get("DATA_DIR", "/data"))
CONFIG = Path(os.environ.get("CONFIG_DIR", "/config"))
DEFAULTS = pref.DEFAULTS
DOWNLOADED = "@recorder:download "
DOWNLOADING = "@recorder:progress "
INCOMING = "@recorder:video "
_items = {}
_converting = None
_settings = None
_events = None
_local_pin = False
_poll_pin = None
free_bytes = None


def init():
    global _settings, _events
    if not (CONFIG / "settings.json").exists():
        from legacy import import_previous
        import_previous(CONFIG, DATA)
    # Planner en webinterface lezen in rust alleen uit het geheugen.
    _settings = load("settings.json", {})
    _events = load("events.json", [])
    refresh_pin()


def load(name, default):
    path = sc.safe(CONFIG, name)
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def settings():
    # De afzonderlijke sync-worker start zonder init() en leest zelf de instellingen.
    return _settings if _settings is not None else load("settings.json", {})


def get(key, default=None):
    return settings().get(key, default)


def put(key, value):
    put_many({key: value})


def put_many(updates):
    global _settings
    with sc.locked(CONFIG):
        state = load("settings.json", {})
        state.update(updates)
        sc.save(CONFIG / "settings.json", state)
        _settings = state


def events():
    return _events if _events is not None else load("events.json", [])


def log(message, kind="Sync"):
    global _events
    with sc.locked(CONFIG):
        # Ook de sync-worker kan intussen een melding hebben toegevoegd.
        rows = load("events.json", [])
        entry = {"at": datetime.now().isoformat(" ", "seconds"), "kind": kind, "message": message[:1000]}
        rows = [entry] + rows[:1999]
        sc.save(CONFIG / "events.json", rows)
        _events = rows


def local_options():
    state = settings()
    stored = dict(state.get("options", {}))
    if "windows" in stored and "automatic" not in stored:
        stored["automatic"] = False
    stored.update({key: state[key] for key in pref.VIDEO if key in state})
    return {k: v for k, v in stored.items() if k in DEFAULTS}


def options(stored=None):
    result = DEFAULTS | (local_options() if stored is None else stored)
    result.update({k: v for k, v in pref.OVERRIDES.items() if k in DEFAULTS})
    return result


def endpoint(opts=None):
    opts = opts or options()
    return humax.Endpoint(CONFIG / "ftp.json", opts["host"], opts["ftpPort"],
                          pref.OVERRIDES.get("pin"), connect_timeout=opts["connectTimeout"])


def refresh_pin():
    global _local_pin, _poll_pin
    _local_pin = (CONFIG / "ftp.json").is_file()
    _poll_pin = None
    if _local_pin and "pin" not in pref.OVERRIDES:
        try:
            _, _poll_pin = humax.read_credentials(CONFIG / "ftp.json")
        except humax.PinFileError:
            pass  # Diagnose geeft de precieze fout; controles blijven schijfvrij.


def poll_endpoint(opts):
    config = endpoint(opts)
    if config.pin is not None:
        return config
    if _poll_pin is None:
        raise humax.PinFileError("Controleer de opgeslagen FTP-pincode.")
    return replace(config, pin=_poll_pin)


def pin_set():
    return "pin" in pref.OVERRIDES or _local_pin


def configured(opts=None):
    return bool((opts or options())["host"] and pin_set())


def has_poster(meta):
    # Bij een opnieuw gedownloade .ts kan de vorige JPG nog op schijf staan.
    return meta["proxy"] == "klaar" or meta.get("poster_for") == meta["local"][".ts"]


def row(video, meta):
    # Bewaar in de catalogus alleen de sleutel, niet alle fragmentbereiken.
    return {**meta, "hls": sc.hls_key(meta), "path": str(video.relative_to(DATA)), "size": meta["local"][".ts"][0],
            "present": {ext for ext in meta["local"].keys() & sc.ORIGINALS
                        if sc.owned(video, meta, ext)},
            "poster": has_poster(meta) and sc.owned(video, meta, ".jpg")}


def managed_rows():
    return [r for r in _items.copy().values() if r["source"]]


def overview():
    keys = ("id", "title", "recorded", "size", "locked", "missing", "proxy", "codec", "duration", "poster")
    zone = ZoneInfo(options()["timezone"])
    items = []
    for r in _items.copy().values():
        item = {**{k: r[k] for k in keys}, "managed": bool(r["source"]), "pipeline": r.get("pipeline")}
        if r["proxy"] == "klaar" and r["hls"]:
            item["hls"] = r["hls"]
        fields = program_fields(r)
        title = fields.get("title")
        if isinstance(title, str) and title.strip():
            item["title"] = title.strip()
        channel = fields.get("channel")
        if isinstance(channel, str) and channel.strip():
            item["channel"] = channel.strip()
        # Ook vóór de conversie kan de Humax de opnameduur al kennen.
        duration = fields.get("duration")
        if not item["duration"] and type(duration) is int and 0 < duration <= 604800:
            item["duration"] = duration
        scheduled = fields.get("scheduled")
        if hmt.valid_time(scheduled):
            # Zelfde lokale ISO-formaat als de opnametijd uit de bestandsnaam.
            item["scheduledLocal"] = datetime.fromtimestamp(scheduled, zone).replace(tzinfo=None).isoformat()
        items.append(item)
    return sorted(items, key=lambda r: r.get("scheduledLocal", r["recorded"]), reverse=True)


def enrich_program(video, meta):
    """Lees een gewijzigd HMT zonder het als beheerd bijbestand te markeren."""
    path = video.with_suffix(".hmt")
    try:
        stamp = sc.stamp(path)
        if stamp is None:
            path = video.with_suffix(".HMT")
            stamp = sc.stamp(path)
        if not stamp:
            return meta.pop("program", None) is not None
        cached = meta.get("program")
        if isinstance(cached, dict) and cached.get("stamp") == stamp:
            return False
        meta["program"] = {"stamp": stamp, "fields": hmt.read(path, stamp)}
        return True
    except (ValueError, OSError):
        return meta.pop("program", None) is not None


def program_fields(row):
    entry = row.get("program")
    fields = entry.get("fields") if isinstance(entry, dict) else None
    return fields if isinstance(fields, dict) else {}


def program(number):
    return program_fields(_items[number])


def scan_video(video):
    stamp = sc.stamp(video)
    meta = sc.read(video)
    dirty = not meta
    if not meta:
        meta = sc.new(video, humax.recorded(video) or datetime.fromtimestamp(video.stat().st_mtime))
    elif meta["local"][".ts"] != stamp:
        # Een lokaal vervangen opname mag nooit op grond van oude metadata worden gewist.
        meta.update(source=None, missing=None, checks=0, proxy="wachtrij", codec=None, duration=None)
        meta.pop("pipeline", None)
        meta["local"] = {k: v for k, v in meta["local"].items() if k in sc.DERIVED}
        meta["local"][".ts"] = stamp
        dirty = True
    if meta["proxy"] == "bezig" and meta["id"] != _converting:
        meta["proxy"] = "wachtrij"
        dirty = True
    if meta["proxy"] == "klaar" and not all(sc.owned(video, meta, ext) for ext in sc.DERIVED):
        meta["proxy"] = "wachtrij"
        dirty = True
    if enrich_program(video, meta) or dirty:
        sc.write(video, meta)
    return meta


def remove_part(directory, name):
    """Alleen eigen, gewone tijdelijke bestanden, nooit tijdens een download."""
    try:
        with humax.sync_lock(DATA):
            info = os.stat(name, dir_fd=directory, follow_symlinks=False)
            if (stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                    and info.st_nlink == 1):
                os.unlink(name, dir_fd=directory)
                log(f"Onvoltooide download opgeruimd ({info.st_size / 1e6:.1f} MB).", "Opschoning")
    except (BlockingIOError, FileNotFoundError):
        pass  # Synchronisatie actief of het bestand is intussen verdwenen.
    except (OSError, ValueError):
        log("Tijdelijke download niet opgeruimd. Controleer het synchronisatieslot en de rechten.", "Systeem")


def remove_workspace(directory, name):
    try:
        if sc.recover_video(directory, name):
            log("Tijdelijke videomap van een onderbroken conversie opgeruimd.", "Opschoning")
    except (BlockingIOError, FileNotFoundError):
        pass
    except OSError:
        log("Tijdelijke videomap overgeslagen. Controleer de maprechten.", "Systeem")


def index(*, startup=False):
    global _items, free_bytes
    found = {}
    conflicts = []
    with sc.locked(DATA):
        for video in sc.videos(DATA, on_part=remove_part, on_workspace=remove_workspace if startup else None):
            try:
                meta = scan_video(video)
                if meta["id"] in found:
                    # Bij dubbele identificatie is niet betrouwbaar vast te stellen
                    # welke set de gebruiker wil beheren. Behoud beide ongewijzigd.
                    conflicts.append(meta["id"])
                    continue
                found[meta["id"]] = row(video, meta)
            except FileNotFoundError:
                continue  # Verplaatst tijdens de scan.
            except (ValueError, PermissionError):
                log(f"Controleer metadatabestand en rechten bij {video.name}.", "Systeem")
        for number in set(conflicts):
            duplicate = found.pop(number)
            log(f"Dubbele opname-ID bij {duplicate['title']}. Controleer de kopieën.", "Systeem")
        _items = found
        free_bytes = shutil.disk_usage(DATA).free
        refresh_pin()
    return len(found)


def downloaded(path, number):
    """Werk alleen de gemelde opname bij. De eindscan vangt verplaatsingen op."""
    global free_bytes
    relative = Path(path)
    if (relative.is_absolute() or relative.suffix.lower() != ".ts" or relative.name.startswith(".")
            or any(part.startswith((".", "#", "@")) for part in relative.parent.parts)):
        raise ValueError("Ongeldig opnamepad")
    with sc.locked(DATA):
        video = sc.safe(DATA, relative)
        meta = sc.read(video)
        if not meta or meta["id"] != number or not meta["source"] or not sc.owned(video, meta, ".ts"):
            raise ValueError("Opname ontbreekt of is gewijzigd")
        if number in _items and _items[number]["path"] != path:
            raise ValueError("Dubbele opname-ID")
        if enrich_program(video, meta):
            sc.write(video, meta)
        _items[number] = row(video, meta)
        free_bytes = shutil.disk_usage(DATA).free


def current(number):
    """Lees vlak vóór bewerken opnieuw, ook als de worker intussen heeft geschreven."""
    item = _items[number]
    video = sc.safe(DATA, item["path"])
    meta = sc.read(video)
    if not meta or meta["id"] != number or not sc.owned(video, meta, ".ts"):
        raise KeyError(number)
    return video, meta


def update(video, meta):
    sc.write(video, meta)
    _items[meta["id"]] = row(video, meta)


def change(number, action):
    with sc.locked(DATA):
        video, meta = current(number)
        if action in ("lock", "unlock"):
            meta["locked"] = action == "lock"
        elif action == "retry" and meta["proxy"] == "fout":
            meta["proxy"] = "wachtrij"
        else:
            raise KeyError(action)
        update(video, meta)


def claim(number=None, expected=None):
    global _converting
    # Open zelfs de map voor het bestandsslot niet als er geen werk is.
    if _converting or not any(r["proxy"] == "wachtrij" for r in _items.copy().values()):
        return None
    with sc.locked(DATA):
        queue = (r for r in _items.values() if r["proxy"] == "wachtrij"
                 and (number is None or r["id"] == number))
        item = max(queue, key=lambda r: r["recorded"], default=None)
        if not item or _converting:
            return None
        try:
            video, meta = current(item["id"])
        except (KeyError, ValueError):
            _items.pop(item["id"], None)
            return None
        if expected is not None:
            info = video.stat()
            if (info.st_dev, info.st_ino, info.st_size) != expected or meta["proxy"] != "wachtrij":
                return None
        meta["proxy"] = "bezig"
        update(video, meta)
        _converting = meta["id"]
        return _items[_converting]


def store_outputs(video, meta, outputs):
    for ext in outputs:
        target = video.with_suffix(ext)
        if sc.stamp(target) and not sc.owned(video, meta, ext):
            raise FileExistsError("Onbekend bijbestand")
    for ext, temp in outputs.items():
        target = video.with_suffix(ext)
        temp.replace(target)
        meta["local"][ext] = sc.stamp(target)
    if ".jpg" in outputs:
        meta["poster_for"] = meta["local"][".ts"]


def publish_poster(item, thumb):
    """Maak de miniatuur al zichtbaar terwijl de videotaak actief blijft."""
    with sc.locked(DATA):
        video, meta = current(item["id"])
        if meta["local"][".ts"] != item["local"][".ts"] or meta["proxy"] != "bezig":
            raise ValueError("Opname is intussen vervangen")
        store_outputs(video, meta, {".jpg": thumb})
        update(video, meta)


def measure_free():
    global free_bytes
    try:
        free_bytes = shutil.disk_usage(DATA).free
    except OSError:
        pass  # Behoud de vorige meting bij een tijdelijk onbereikbaar volume.


def finish(item, outputs=None, codec=None, duration=None, *, pipeline=None, original_info=None, proxy_info=None,
           hls=None, retry=False):
    global _converting
    with sc.locked(DATA):
        try:
            video, meta = current(item["id"])
            if meta["local"][".ts"] != item["local"][".ts"]:
                return False
            if original_info:
                meta["mediaInfo"] = {"stamp": meta["local"][".ts"], "fields": original_info}
            if outputs is not None:
                store_outputs(video, meta, outputs)
                if ".mp4" in outputs:
                    meta.pop("hls", None)
                    if hls:
                        meta["hls"] = {**hls, "stamp": meta["local"][".mp4"]}
                if proxy_info:
                    meta["proxyInfo"] = {"stamp": meta["local"][".mp4"], "fields": proxy_info}
                meta.update(proxy="klaar", codec=codec, duration=duration)
                if pipeline:
                    meta["pipeline"] = pipeline
            else:
                meta["proxy"] = "wachtrij" if retry else "fout"
            update(video, meta)
            return True
        finally:
            _converting = None


def discard_stale(item):
    """Een tijdens conversie verdwenen set pas bij de volgende scan weer zoeken."""
    global _converting
    with sc.locked(DATA):
        # Na publicatie van de miniatuur is de rij in het geheugen vervangen.
        latest = _items.get(item["id"])
        if (latest and latest["proxy"] == "bezig" and latest["path"] == item["path"]
                and latest["local"][".ts"] == item["local"][".ts"]):
            _items.pop(item["id"], None)
        _converting = None


def observe(first, second, complete=False, now=None):
    """Alleen ongewijzigde bestanden van een unieke, bevestigde bron opruimen."""
    now = int(time.time()) if now is None else now
    seen = {p.with_suffix("") for p in set(first) | set(second)}
    confirmed = complete and first == second and any(p.suffix.lower() == ".ts" for p in first)
    opts = options()
    days = opts["days"]

    def due(meta):
        return (opts["cleanup"] and not meta["locked"] and meta["proxy"] != "bezig"
                and meta["missing"] is not None and now - meta["missing"] >= days * 86400)

    def changed(meta):
        if Path(meta["source"]["path"]).with_suffix("") in seen:
            return meta["missing"] is not None
        return confirmed and (meta["checks"] < 2 or due(meta))

    if not any(changed(meta) for meta in managed_rows()):
        return
    with humax.sync_lock(DATA), sc.locked(DATA):
        for source, video in sc.managed(DATA).items():
            if video is None:
                continue
            meta = sc.read(video)
            if not meta or not meta["source"] or not changed(meta) or not sc.owned(video, meta, ".ts"):
                continue
            if Path(source).with_suffix("") in seen:
                if meta["missing"] is not None:
                    meta.update(missing=None, checks=0)
                    update(video, meta)
                continue
            if not confirmed:
                continue
            if meta["missing"] is None:
                meta.update(missing=now, checks=0)
            if meta["checks"] < 2:
                meta["checks"] += 1
                update(video, meta)
            if meta["checks"] < 2 or not due(meta):
                continue
            targets = []
            for ext in meta["local"]:
                target = video if ext == ".ts" else video.with_suffix(ext)
                if target.is_symlink() or (target.exists() and not sc.owned(video, meta, ext)):
                    break
                if target != video and target.exists():
                    targets.append(target)
            else:
                if sc.read(video) != meta or not sc.owned(video, meta, ".ts"):
                    continue
                for target in targets:
                    target.unlink()
                video.unlink()
                video.with_suffix(".json").unlink()
                _items.pop(meta["id"], None)
                log(f"Na bewaartermijn ({days} d) verwijderd: {meta['title']}", "Opschoning")
