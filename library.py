"""Index in het geheugen. De lokale opname en haar JSON-bestand zijn leidend."""
from datetime import datetime
import json
import os
from pathlib import Path
import time

import humax
import preferences as pref
import sidecar as sc

DATA = Path(os.environ.get("DATA_DIR", "/data"))
CONFIG = Path(os.environ.get("CONFIG_DIR", "/config"))
DEFAULTS = pref.DEFAULTS
_items = {}
_converting = None


def init():
    if not (CONFIG / "settings.json").exists():
        from legacy import import_previous
        import_previous(CONFIG, DATA)


def load(name, default):
    path = sc.safe(CONFIG, name)
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def get(key, default=None):
    return load("settings.json", {}).get(key, default)


def put(key, value):
    with sc.locked(CONFIG):
        state = load("settings.json", {})
        state[key] = value
        sc.save(CONFIG / "settings.json", state)


def events():
    return load("events.json", [])


def log(message, kind="Sync"):
    with sc.locked(CONFIG):
        rows = events()
        entry = {"at": datetime.now().isoformat(" ", "seconds"), "kind": kind, "message": message[:1000]}
        sc.save(CONFIG / "events.json", [entry] + rows[:1999])


def local_options():
    state = load("settings.json", {})
    stored = state.get("options", {})
    if "encoder" in state:
        stored["encoder"] = state["encoder"]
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


def row(video, meta):
    return {**meta, "path": str(video.relative_to(DATA)), "size": meta["local"][".ts"][0]}


def overview():
    keys = ("id", "title", "recorded", "size", "locked", "missing", "proxy", "codec", "duration")
    items = [{**{k: r[k] for k in keys}, "managed": bool(r["source"])}
             for r in _items.copy().values()]
    return sorted(items, key=lambda r: r["recorded"], reverse=True)


def scan_video(video):
    stamp = sc.stamp(video)
    meta = sc.read(video)
    dirty = not meta
    if not meta:
        meta = sc.new(video, humax.recorded(video) or datetime.fromtimestamp(video.stat().st_mtime))
    elif meta["local"][".ts"] != stamp:
        # Een lokaal vervangen opname mag nooit op grond van oude metadata worden gewist.
        meta.update(source=None, missing=None, checks=0, proxy="wachtrij", codec=None, duration=None)
        meta["local"] = {k: v for k, v in meta["local"].items() if k in sc.DERIVED}
        meta["local"][".ts"] = stamp
        dirty = True
    if meta["proxy"] == "bezig" and meta["id"] != _converting:
        meta["proxy"] = "wachtrij"
        dirty = True
    if meta["proxy"] == "klaar" and not all(sc.owned(video, meta, ext) for ext in sc.DERIVED):
        meta["proxy"] = "wachtrij"
        dirty = True
    if dirty:
        sc.write(video, meta)
    return meta


def index():
    global _items
    found = {}
    conflicts = []
    with sc.locked(DATA):
        for video in sc.videos(DATA):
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
    return len(found)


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


def claim():
    global _converting
    with sc.locked(DATA):
        queue = (r for r in _items.values() if r["proxy"] == "wachtrij")
        item = max(queue, key=lambda r: r["recorded"], default=None)
        if not item or _converting:
            return None
        try:
            video, meta = current(item["id"])
        except (KeyError, ValueError):
            _items.pop(item["id"], None)
            return None
        meta["proxy"] = "bezig"
        update(video, meta)
        _converting = meta["id"]
        return _items[_converting]


def finish(item, outputs=None, codec=None, duration=None):
    global _converting
    with sc.locked(DATA):
        try:
            video, meta = current(item["id"])
            if meta["local"][".ts"] != item["local"][".ts"]:
                return
            if outputs:
                for ext in outputs:
                    target = video.with_suffix(ext)
                    if sc.stamp(target) and not sc.owned(video, meta, ext):
                        raise FileExistsError("Onbekend bijbestand")
                for ext, temp in outputs.items():
                    target = video.with_suffix(ext)
                    temp.replace(target)
                    meta["local"][ext] = sc.stamp(target)
                meta.update(proxy="klaar", codec=codec, duration=duration)
            else:
                meta["proxy"] = "fout"
            update(video, meta)
        finally:
            _converting = None


def observe(first, second, complete=False, now=None):
    """Alleen ongewijzigde bestanden van een unieke, bevestigde bron opruimen."""
    now = int(time.time()) if now is None else now
    seen = {p.with_suffix("") for p in set(first) | set(second)}
    confirmed = complete and first == second and any(p.suffix.lower() == ".ts" for p in first)
    opts = options()
    days = opts["days"]
    with sc.locked(DATA):
        for source, video in sc.managed(DATA).items():
            if video is None:
                continue
            meta = sc.read(video)
            if not meta or not sc.owned(video, meta, ".ts"):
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
            meta["checks"] += 1
            update(video, meta)
            if (not opts["cleanup"] or meta["locked"] or meta["proxy"] == "bezig"
                    or meta["checks"] < 2 or now - meta["missing"] < days * 86400):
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
