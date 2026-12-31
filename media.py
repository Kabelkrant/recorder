"""Maak één keer per opname een afspeelbare MP4, met maximaal één encoder tegelijk."""
from datetime import datetime
import errno
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

import humax
import library as lib
import sidecar as sc
from transcode import (FF, INTERLACED, LABELS, RENDER, TEST, TS, VAAPI, Progress,
                       encode, probe, supports_qsv, va_filter)

_progress = None
FF_ERRORS = (subprocess.SubprocessError, ValueError, KeyError, OSError)


def qsv_available():
    return os.access(RENDER, os.R_OK | os.W_OK)


def progress():
    current = _progress
    return current.snapshot() if current else None


def thumbnail(source, target, duration=None, *, width=None):
    inputs = ["-protocol_whitelist", "file"]
    if duration is None:
        inputs += ["-f", "mpegts"]
    if width:
        inputs = VAAPI + inputs
        image = ["-vf", va_filter(width), "-c:v", "mjpeg_vaapi", "-global_quality", "80"]
    else:
        image = ["-vf", "scale=trunc(360*dar/2)*2:360,setsar=1", "-q:v", "4"]
    offset = 30 if duration is None else min(30, duration / 3)
    # Korte opnames en TS-bestanden zonder tijdindex: probeer het eerste
    # decodeerbare beeld als vooruitspoelen geen beeld oplevert.
    for seek in (["-ss", str(offset)], []):
        target.unlink(missing_ok=True)
        result = subprocess.run(FF + seek + inputs + ["-i", str(source), "-map", "0:v:0",
                                "-frames:v", "1", *image, "-update", "1", str(target)],
                                timeout=60, stderr=subprocess.DEVNULL)
        if not result.returncode and target.is_file() and target.stat().st_size:
            return
    raise ValueError("Geen miniatuur")


class HardwareRequired(Exception):
    pass


def routes(mode, info):
    if mode == "cpu":
        return ["cpu"]
    paths = []
    if qsv_available():
        if supports_qsv(info):
            paths.append("qsv")
        if info.get("width"):
            paths.append("vaapi")
        if mode == "auto":
            paths.append("hybrid")
    if mode == "auto":
        paths.append("cpu")
    if not paths:
        raise HardwareRequired("Intel-apparaat niet toegankelijk of bronformaat onbekend")
    return paths


def make_proxy(row, source, movie, paths, info, progress):
    for route in paths:
        progress.start(LABELS[route])
        lib.log(f"360p gestart via {LABELS[route]}: {row['title']}", "Video")
        try:
            duration = encode(TS + ["-i", str(source)], movie, route, info=info, progress=progress)
            return duration, route
        except FF_ERRORS as exc:
            if route == "cpu":
                raise
            lib.log(f"{LABELS[route]} mislukt ({type(exc).__name__}): {row['title']}", "Video")
            movie.unlink(missing_ok=True)
    raise HardwareRequired("Volledige videoversnelling mislukt")


def convert(row):
    global _progress
    source = sc.safe(lib.DATA, row["path"])
    for ext in sc.DERIVED:
        if sc.stamp(source.with_suffix(ext)) and not sc.owned(source, row, ext):
            raise FileExistsError("Onbekend bijbestand")
    mode = lib.options()["encoder"]
    reuse = row["duration"] and sc.owned(source, row, ".mp4")
    if not reuse and mode == "required" and not qsv_available():
        raise HardwareRequired("Intel-apparaat niet toegankelijk")
    info = {} if reuse else probe(source)
    paths = [] if reuse else routes(mode, info)
    stats = ""
    with sc.video_workspace(source.parent) as work:
        thumb = work / "preview.jpg"
        outputs = {}
        poster = row["poster"] and sc.owned(source, row, ".jpg")
        if reuse:
            movie = source.with_suffix(".mp4")
            duration, codec = row["duration"], row["codec"]
            route = row.get("pipeline")
        else:
            job = _progress = Progress(row["id"], info.get("duration"))
            if not poster:
                try:
                    if paths[0] in ("qsv", "vaapi"):
                        thumbnail(source, thumb, width=info["width"])
                    else:
                        thumbnail(source, thumb)
                except FF_ERRORS:
                    # Sommige TS-bestanden hebben geen bruikbare tijdindex.
                    # Probeer na de conversie opnieuw vanuit de MP4.
                    pass
                else:
                    lib.publish_poster(row, thumb)
                    poster = True
            movie = outputs[".mp4"] = work / "proxy.mp4"
            try:
                duration, route = make_proxy(row, source, movie, paths, info, job)
                elapsed = max(time.monotonic() - job.started, 0.001)
                stats = f" in {elapsed:.1f} s (gemiddeld {duration / elapsed:.2f}×)"
            finally:
                _progress = None
            # Behoud het oude metadataveld voor eerdere versies van Recorder.
            codec = "CPU" if route == "cpu" else "Quick Sync"
        if not poster:
            thumbnail(movie, thumb, duration)
            outputs[".jpg"] = thumb
        if lib.finish(row, outputs, codec, duration, pipeline=route):
            lib.log(f"360p gereed via {LABELS.get(route, codec)}{stats}: {row['title']}", "Video")


def process_next():
    global _progress
    row = lib.claim()
    if not row:
        return False
    try:
        convert(row)
    except Exception as exc:
        try:
            lib.finish(row)
        except (OSError, KeyError, ValueError):
            lib.discard_stale(row)
        if isinstance(exc, HardwareRequired):
            lib.log(f"{exc}. Hardware verplicht, geen CPU-terugval: {row['title']}", "Video")
        else:
            lib.log(f"Conversie mislukt: {row['title']} ({type(exc).__name__})", "Video")
    finally:
        _progress = None
    return True


def test_source(path):
    """Korte, lokale 1080i-bron voor dezelfde decoder en filters als bij tv-opnames."""
    subprocess.run(FF + ["-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=25:duration=1",
                         "-c:v", "libx264", "-threads", "2", "-preset", "ultrafast",
                         "-flags", "+ilme+ildct", "-x264-params", "tff=1", "-f", "mpegts", str(path)],
                   timeout=30, check=True, stderr=subprocess.DEVNULL)
    info = probe(path)
    if info.get("width") != 640 or info.get("fields") not in INTERLACED:
        raise ValueError("Ongeldige testbron")
    return info


def test_video():
    report = {"tijd": datetime.now().isoformat(timespec="seconds")}
    available = qsv_available()
    with tempfile.TemporaryDirectory() as tmp:
        source, target = Path(tmp) / "test.ts", Path(tmp) / "test.mp4"
        info = None
        if available:
            try:
                info = test_source(source)
            except FF_ERRORS:
                report["Testbron"] = "Kan de 1080i-testopname niet maken of lezen."
        for route in ("qsv", "vaapi", "hybrid", "cpu"):
            label = LABELS[route]
            if route != "cpu" and not available:
                report[label] = "Geen toegang tot het Intel-apparaat"
                continue
            try:
                if route in ("qsv", "vaapi"):
                    if not info:
                        report[label] = "Geen testbron"
                        continue
                    encode(TS + ["-i", str(source)], target, route, info=info)
                    report[label] = "1080i → 360p geslaagd"
                else:
                    encode(TEST, target, route)
                    report[label] = "H.264 360p geslaagd"
            except FF_ERRORS as exc:
                report[label] = "Mislukt: " + type(exc).__name__
        if info:
            try:
                thumbnail(source, Path(tmp) / "preview.jpg", width=info["width"])
                report["Miniatuur via VAAPI"] = "Geslaagd"
            except FF_ERRORS:
                report["Miniatuur via VAAPI"] = "Mislukt"
    lib.put("video_test", report)
    return report


def diagnose():
    report = {"tijd": datetime.now().isoformat(timespec="seconds"),
              "apparaten": {p: os.access(p, os.R_OK | os.W_OK) for p in (RENDER, "/dev/dri/card0")}}
    for label, root in (("data", lib.DATA), ("config", lib.CONFIG)):
        try:
            with tempfile.NamedTemporaryFile(dir=root) as f:
                f.write(b"test")
                f.flush()
            report[label] = {"schrijven": True, "vrij_GB": round(shutil.disk_usage(root).free / 1e9, 1)}
        except OSError:
            report[label] = {"schrijven": False}
    report.update(test_video())
    stage = "aanmelden"
    try:
        with humax.connect(lib.endpoint()) as ftp:
            stage = "actieve dataverbinding"
            files = humax.scan(ftp)
            report["FTP"] = {"lijst": True, "opnames": sum(p.suffix.lower() == ".ts" for p in files)}
    except (humax.PinFileError, humax.UnexpectedDataPeer) as exc:
        report["FTP"] = str(exc)
    except OSError as exc:
        reason = errno.errorcode.get(exc.errno, type(exc).__name__)
        report["FTP"] = f"Fout bij {stage}: {reason}"
    except Exception as exc:
        report["FTP"] = f"Fout bij {stage}: {type(exc).__name__}"
    lib.put("diagnose", report)
    lib.log("Diagnose afgerond. Bekijk het rapport bij Instellingen.", "Systeem")
