"""Eenmalige, alleen-lezen import van de eerste ontwikkelversie."""
from datetime import datetime
import json
from pathlib import Path

import humax
import sidecar as sc


def import_previous(config, data):
    settings, rows, events = {}, {}, []
    database = sc.safe(config, "humax.sqlite")
    if database.is_file():
        import sqlite3
        db = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
        db.row_factory = sqlite3.Row
        try:
            settings = {r["key"]: json.loads(r["value"]) for r in db.execute("SELECT * FROM settings")}
            rows = {r["path"]: dict(r) for r in db.execute("SELECT * FROM items")}
            events = [dict(r) for r in db.execute("SELECT at,kind,message FROM events ORDER BY id DESC LIMIT 2000")]
        finally:
            db.close()
    manifest = sc.safe(data, ".humax.json")
    if manifest.is_file():
        for key, entry in json.loads(manifest.read_text()).items():
            day = datetime.fromisoformat(entry["day"])
            source = Path(key)
            files = {Path(name).suffix.lower(): info for name, info in entry["files"].items()
                     if Path(name).stem == source.name and Path(name).name == name}
            for name in entry["files"]:
                if (Path(name).name != name or Path(name).stem != source.name
                        or Path(name).suffix.lower() != ".ts"):
                    continue
                relative = humax.folder(day, "legacy") / source.parent / name
                video = sc.safe(data, relative)
                if not video.is_file() or video.with_suffix(".json").exists():
                    continue
                row = rows.get(str(relative), {})
                meta = sc.new(video, humax.recorded(video) or day)
                meta["locked"] = bool(row.get("locked"))
                stamps = {ext: sc.stamp(video if ext == ".ts" else video.with_suffix(ext))
                          for ext in files if ext in sc.ORIGINALS}
                if (set(files) == stamps.keys() and row.get("source", key) == key
                        and row.get("mtime", video.stat().st_mtime_ns) == video.stat().st_mtime_ns
                        and all(stamps[ext] and stamps[ext][0] == info[0] for ext, info in files.items())):
                    meta["source"] = {"path": str(source.parent / name), "files": files}
                    meta["local"] = stamps
                sc.write(video, meta)
    for relative, row in rows.items():
        video = sc.safe(data, relative)
        if video.is_file() and not video.with_suffix(".json").exists():
            meta = sc.new(video, datetime.fromisoformat(row["recorded"]))
            meta["locked"] = bool(row["locked"])
            sc.write(video, meta)
    if events and not (config / "events.json").exists():
        sc.save(config / "events.json", events)
    sc.save(config / "settings.json", settings)
