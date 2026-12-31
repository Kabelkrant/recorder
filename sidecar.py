"""Draagbare metadata en veilige bestandsbewerkingen naast de opname."""
from contextlib import contextmanager
from datetime import datetime
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import uuid


ORIGINALS = {".ts", ".nts", ".hmt", ".thm"}
DERIVED = {".jpg", ".mp4"}
MAX_INDEX = 1024 * 1024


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


@contextmanager
def video_workspace(parent):
    with tempfile.TemporaryDirectory(dir=parent, prefix=".recorder-video-") as work:
        with locked(work):
            yield Path(work)


def recover_video(parent, name):
    """Alleen eigen tijdelijke videomappen met bekende bestanden, zonder links."""
    if not re.fullmatch(r"\.recorder-video-[a-z0-9_]{8}", name):
        return False
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        names = set(os.listdir(fd))
        allowed = {"preview.jpg", "proxy.mp4", "stream.mp4", "stream.m3u8", "stream.m3u8.tmp"}
        if os.fstat(fd).st_uid != os.geteuid() or names - allowed:
            return False
        for item in names:
            info = os.stat(item, dir_fd=fd, follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1:
                return False
        for item in names:
            os.unlink(item, dir_fd=fd)
        os.rmdir(name, dir_fd=parent)
        return True
    finally:
        os.close(fd)


def videos(root, on_part=None, on_workspace=None):
    def failed(error):
        raise error
    for folder, dirs, names, fd in os.fwalk(root, onerror=failed):
        if on_workspace:
            for name in dirs:
                if name.startswith(".recorder-video-"):
                    on_workspace(fd, name)
        dirs[:] = [d for d in dirs if not d.startswith((".", "#", "@"))]
        for name in names:
            if on_part and re.fullmatch(r"\.recorder-[a-z0-9_]{8}\.humax-part", name):
                on_part(fd, name)
                continue
            path = Path(folder) / name
            if (not name.startswith(".") and path.suffix.lower() == ".ts"
                    and not path.is_symlink() and path.is_file()):
                yield path


def describe(video, recorded):
    """Reserveer de identiteit al vóór de download, zonder een bestand te maken."""
    return {
        "id": uuid.uuid4().hex,
        "title": re.sub(r"_\d{8}_\d{4}(?:_\d+)?$", "", video.stem),
        "recorded": recorded.isoformat(),
    }


def new(video, recorded, description=None):
    return {
        "version": 1, **(description or describe(video, recorded)), "locked": False,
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
                or meta.get("pipeline") not in (None, "cpu", "hybrid", "qsv", "vaapi")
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


def hls_key(meta):
    entry = meta.get("hls")
    if (isinstance(entry, dict) and isinstance(entry.get("key"), str)
            and re.fullmatch("[0-9a-f]{24}", entry["key"])
            and isinstance(entry.get("index"), str) and 0 < len(entry["index"]) <= MAX_INDEX
            and entry.get("stamp") == meta["local"].get(".mp4") and ".mp4" in meta["local"]):
        return entry["key"]
    return None


def read(video):
    path = video.with_suffix(".json")
    if path.is_symlink():
        raise ValueError("Onveilig metadatapad")
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_size > 65536 + MAX_INDEX:
        raise ValueError("Ongeldig metadatabestand")
    try:
        raw = path.read_bytes()
        meta = json.loads(raw.decode("utf-8"))
    except RecursionError:
        raise ValueError("Te diep geneste metadata") from None
    if not valid(meta):
        raise ValueError("Onbekende metadata")
    if len(raw) > 65536 and (not hls_key(meta) or len(raw) - len(meta["hls"]["index"]) > 65536):
        raise ValueError("Metadatabestand te groot")
    return meta


def write(video, meta):
    if not valid(meta):
        raise ValueError("Ongeldige metadata")
    for key, ext in (("mediaInfo", ".ts"), ("proxyInfo", ".mp4")):
        entry = meta.get(key)
        if not isinstance(entry, dict) or entry.get("stamp") != meta["local"].get(ext):
            meta.pop(key, None)
    if not hls_key(meta):
        meta.pop("hls", None)
    extra = len(meta["hls"]["index"]) if "hls" in meta else 0
    # Afgeleide informatie mag een bestaande set nooit onleesbaar maken.
    for key in ("mediaInfo", "proxyInfo", "program", None):
        if len(json.dumps(meta, indent=2, ensure_ascii=False).encode()) < 65536 + extra:
            break
        if key is None:
            raise ValueError("Metadatabestand te groot")
        meta.pop(key, None)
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
