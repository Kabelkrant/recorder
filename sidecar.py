"""Draagbare metadata en veilige bestandsbewerkingen naast de opname."""
from contextlib import contextmanager
from datetime import datetime
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile
import uuid


ORIGINALS = {".ts", ".nts", ".hmt", ".thm"}
DERIVED = {".jpg", ".mp4"}


@contextmanager
def locked(directory):
    """Kort slot voor alle threads en processen; nooit tijdens FTP of FFmpeg."""
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def safe(root, path):
    path = root / path
    if path.resolve() != path or root not in path.parents or ".." in path.parts:
        raise ValueError("Onveilig pad")
    return path


def stamp(path):
    if path.is_symlink():
        raise ValueError("Symbolische koppeling")
    if not path.exists():
        return None
    if not path.is_file():
        raise ValueError("Geen gewoon bestand")
    stat = path.stat()
    return [stat.st_size, stat.st_mtime_ns]


def save(path, data):
    if path.is_symlink():
        raise ValueError("Symbolische koppeling")
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=".recorder-", delete=False) as f:
        temp = Path(f.name)
        try:
            json.dump(data, f, indent=2, ensure_ascii=False, allow_nan=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def videos(root, on_part=None):
    def failed(error):
        raise error
    for folder, dirs, names, fd in os.fwalk(root, onerror=failed):
        dirs[:] = [d for d in dirs if not d.startswith((".", "#", "@"))]
        for name in names:
            if on_part and re.fullmatch(r"\.recorder-[a-z0-9_]{8}\.humax-part", name):
                on_part(fd, name)
                continue
            path = Path(folder) / name
            if (not name.startswith(".") and path.suffix.lower() == ".ts"
                    and not path.is_symlink() and path.is_file()):
                yield path


def new(video, recorded):
    return {
        "version": 1, "id": uuid.uuid4().hex,
        "title": re.sub(r"_\d{8}_\d{4}(?:_\d+)?$", "", video.stem),
        "recorded": recorded.isoformat(), "locked": False,
        "source": None, "missing": None, "checks": 0,
        "local": {".ts": stamp(video)}, "proxy": "wachtrij", "codec": None, "duration": None,
    }


def valid(meta):
    """Een onbekend of beschadigd bestand geeft nooit toestemming tot wijzigen."""
    try:
        duration = meta["duration"]
        if (meta["version"] != 1 or not re.fullmatch("[0-9a-f]{32}", meta["id"])
                or not isinstance(meta["title"], str) or type(meta["locked"]) is not bool
                or meta["proxy"] not in ("wachtrij", "bezig", "klaar", "fout")
                or meta["codec"] not in (None, "CPU", "Quick Sync")
                or type(meta["checks"]) is not int or meta["checks"] < 0
                or (meta["missing"] is not None and type(meta["missing"]) is not int)
                or (duration is not None and (type(duration) not in (int, float) or not 0 < duration < 1e9))):
            return False
        datetime.fromisoformat(meta["recorded"])
        local = meta["local"]
        if (".ts" not in local or local.keys() - (ORIGINALS | DERIVED)
                or (meta["proxy"] == "klaar" and (not duration or not DERIVED <= local.keys()))):
            return False
        if not all(isinstance(s, list) and len(s) == 2 and all(type(i) is int for i in s)
                   for s in local.values()):
            return False
        source = meta["source"]
        if source is None:
            return True
        path = Path(source["path"])
        files = source["files"]
        return (not path.is_absolute() and ".." not in path.parts and path.suffix.lower() == ".ts"
                and str(path) == source["path"] and "\0" not in str(path)
                and ".ts" in files and files.keys() == local.keys() & ORIGINALS
                and all(isinstance(v, list) and len(v) == 4 and type(v[0]) is int
                        and v[0] == local[k][0] and all(isinstance(x, str) for x in v[1:])
                        for k, v in files.items()))
    except (AttributeError, KeyError, TypeError, ValueError, IndexError):
        return False


def read(video):
    path = video.with_suffix(".json")
    if path.is_symlink():
        raise ValueError("Onveilig metadatapad")
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_size > 65536:
        raise ValueError("Ongeldig metadatabestand")
    try:
        meta = json.loads(path.read_text(encoding="utf-8"))
    except RecursionError:
        raise ValueError("Te diep geneste metadata") from None
    if not valid(meta):
        raise ValueError("Onbekende metadata")
    return meta


def write(video, meta):
    if not valid(meta):
        raise ValueError("Ongeldige metadata")
    save(video.with_suffix(".json"), meta)


def owned(video, meta, suffix):
    path = video if suffix == ".ts" else video.with_suffix(suffix)
    return suffix in meta["local"] and stamp(path) == meta["local"][suffix]


def managed(root):
    """Zoek op het oorspronkelijke FTP-pad, onafhankelijk van de lokale naam."""
    found = {}
    for video in videos(root):
        try:
            meta = read(video)
        except ValueError:
            continue
        if meta and meta["source"]:
            key = meta["source"]["path"]
            # Ook bij een gekopieerde set is automatisch overschrijven/wissen onveilig.
            found[key] = None if key in found else video
    return found
