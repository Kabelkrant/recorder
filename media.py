"""Maak één keer per opname een afspeelbare MP4, met maximaal één encoder tegelijk."""
from datetime import datetime
import errno
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time

import humax
import incoming
import library as lib
import preview
import sidecar as sc
from transcode import (AUDIO, FF, INTERLACED, LABELS, PIPE, POSTER_HEIGHT, PROBE_LIMIT, PROXY_HEIGHT,
                       RENDER, TEST, TS, VAAPI, Progress,
                       audio_mode, encode, inspect_file, probe, supports_qsv, technical, va_filter)

_progress = None
_analysis = threading.Lock()
FF_ERRORS = (subprocess.SubprocessError, ValueError, KeyError, OSError)


def qsv_available():
    return os.access(RENDER, os.R_OK | os.W_OK)


def progress():
    current = _progress
    if current and current.transfer and current.transfer.cancelled:
        return None
    return current.snapshot() if current else None


def incoming_poster(number):
    current = _progress
    if current and current.number == number and current.transfer and not current.transfer.cancelled:
        return current.poster
    return None


def preview_part(number, key, name):
    current = _progress
    stream = current.preview if current and current.number == number else None
    if stream and stream.key == key:
        if current.transfer and current.transfer.cancelled:
            raise KeyError(number)
        try:
            return stream.read(name)
        except FileNotFoundError:
            # Dezelfde URL blijft geldig wanneer lib.finish de proxy verplaatst.
            # Wacht bij die ene overgang ook op het bijwerken van de JSON.
            with sc.locked(lib.DATA):
                source, meta = lib.current(number)
    else:
        source, meta = lib.current(number)
    if meta["proxy"] != "klaar" or sc.hls_key(meta) != key:
        raise KeyError(number)
    stamp = meta["local"][".mp4"]
    listing = preview.restore(meta["hls"]["index"], stamp[0])
    return listing.read(source.with_suffix(".mp4"), name, stamp=stamp)


def details(number, proxy):
    """Voer ontbrekende analyses van oudere opnames alleen op verzoek uit."""
    ext, key = (".mp4", "proxyInfo") if proxy else (".ts", "mediaInfo")

    def source():
        video, meta = lib.current(number)
        if proxy and (meta["proxy"] != "klaar" or not sc.owned(video, meta, ext)):
            raise KeyError(number)
        return video, meta, video.with_suffix(ext) if proxy else video

    video, meta, path = source()
    stamp = meta["local"][ext]
    cached = meta.get(key)
    result = {"name": path.name, "size": stamp[0]}
    if isinstance(cached, dict) and cached.get("stamp") == stamp and cached.get("fields"):
        return result | {"fields": cached["fields"]}
    if not _analysis.acquire(False):
        raise BlockingIOError
    try:
        try:
            fields = technical(inspect_file(path, proxy=proxy))
        except FF_ERRORS:
            fields = {}
        if fields:
            # Geen bibliotheekslot tijdens ffprobe. Neem wijzigingen aan het
            # slotje of de conversiestatus over en controleer het bestand opnieuw.
            with sc.locked(lib.DATA):
                video, meta, latest = source()
                if latest != path or meta["local"][ext] != stamp:
                    raise KeyError(number)
                meta[key] = {"stamp": stamp, "fields": fields}
                lib.update(video, meta)
        return result | {"fields": fields}
    finally:
        _analysis.release()


def thumbnail(source, target, duration=None, *, width=None):
    inputs = ["-protocol_whitelist", "file"]
    sample = source if isinstance(source, bytes) else None
    if duration is None:
        inputs = PIPE if sample is not None else TS
    if width:
        inputs = VAAPI + inputs
        image = ["-vf", va_filter(width, POSTER_HEIGHT), "-c:v", "mjpeg_vaapi", "-global_quality", "80"]
    else:
        image = ["-vf", f"scale=trunc({POSTER_HEIGHT}*dar/2)*2:{POSTER_HEIGHT},setsar=1", "-q:v", "4"]
    offset = 30 if duration is None else min(30, duration / 3)
    # Korte opnames en TS-bestanden zonder tijdindex: probeer het eerste
    # decodeerbare beeld als vooruitspoelen geen beeld oplevert.
    for seek in ([[]] if sample is not None else [["-ss", str(offset)], []]):
        target.unlink(missing_ok=True)
        result = subprocess.run(FF + seek + inputs + ["-i", "pipe:0" if sample is not None else str(source), "-map", "0:v:0",
                                "-frames:v", "1", *image, "-update", "1", str(target)],
                                input=sample, timeout=60, stderr=subprocess.DEVNULL)
        if not result.returncode and target.is_file() and target.stat().st_size:
            return
    raise ValueError("Geen miniatuur")


class HardwareRequired(Exception):
    pass


def routes(mode, info, intel="qsv"):
    if mode == "cpu":
        return ["cpu"]
    paths = []
    if qsv_available():
        if supports_qsv(info):
            paths.append("qsv")
        if info.get("width"):
            paths.append("vaapi")
        if intel == "vaapi":
            paths.reverse()
        if mode == "auto":
            paths.append("hybrid")
    if mode == "auto":
        paths.append("cpu")
    if not paths:
        raise HardwareRequired("Intel-apparaat niet toegankelijk of bronformaat onbekend")
    return paths


def make_proxy(row, source, movie, paths, info, progress, options):
    audio = audio_mode(info, options["audio"])
    speed = options["speed"]
    for route in paths:
        while True:
            if progress.transfer:
                progress.transfer.check()
            progress.start(LABELS[route])
            limit = f" · limiet {speed}×" if speed else ""
            lib.log(f"{PROXY_HEIGHT}p gestart via {LABELS[route]} · {AUDIO[audio]}{limit}: {row['title']}", "Video")
            try:
                inputs = PIPE + ["-i", "pipe:0"] if progress.transfer else TS + ["-i", str(source)]
                duration = encode(inputs, movie, route, info=info, progress=progress,
                                  speed=speed, audio=audio, preview=True)
                return duration, route, audio
            except FF_ERRORS as exc:
                if progress.transfer:
                    progress.transfer.check()
                if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
                    raise
                stream, progress.preview = progress.preview, None
                if stream:
                    stream.index.unlink(missing_ok=True)
                movie.unlink(missing_ok=True)
                if audio == "copy" and isinstance(exc, (subprocess.CalledProcessError, ValueError)):
                    lib.log("Conversie met audiokopie mislukt, opnieuw met AAC snel.", "Video")
                    audio = "fast"
                    continue
                if route == "cpu":
                    raise
                lib.log(f"{LABELS[route]} mislukt ({type(exc).__name__}): {row['title']}", "Video")
                break
    raise HardwareRequired("Volledige videoversnelling mislukt")


def conversion_stats(job, duration, audio):
    elapsed = max(time.monotonic() - job.started, 0.001)
    stats = f" in {elapsed:.1f} s (gemiddeld {duration / elapsed:.2f}×) · {AUDIO[audio]}"
    if job.wall:
        stats += (f" · FFmpeg: {job.cpu:.1f} CPU-s ({100*job.cpu/job.wall:.0f}%, "
                  f"{3600*job.cpu/duration:.0f} CPU-s/uur video)")
    return stats


def publish(row, outputs, info, job, duration, route, codec, stats):
    hls = None
    if job and job.preview:
        hls = {"key": job.preview.key, "index": job.preview.playlist.index}
    if lib.finish(row, outputs, codec, duration, pipeline=route, original_info=info.get("technical"),
                  proxy_info=job.proxy_info if job else None, hls=hls):
        if job:
            lib.log(f"{PROXY_HEIGHT}p gereed via {LABELS.get(route, codec)}{stats}: {row['title']}", "Video")
        else:
            lib.log(f"Miniatuur hersteld: {row['title']}", "Video")


def analyse_incoming(transfer):
    # Een TS kan midden in een beeldgroep beginnen, vóór de eerste
    # bruikbare beeldparameters. Wacht zonder schijfmetingen op meer data.
    limit = humax.VIDEO_BLOCK
    while True:
        sample = transfer.sample(limit)
        info = probe(sample)
        if info:
            return sample, info
        if limit >= min(transfer.size, PROBE_LIMIT):
            raise ValueError("Onvoldoende brongegevens")
        del sample
        limit = min(2 * limit, PROBE_LIMIT)


def process_incoming(transfer):
    """Voorlopige uitvoer blijft in de werkmap tot de hele set is bevestigd."""
    global _progress
    if not transfer.begin():
        return False
    try:
        options = lib.options()
        sample, info = analyse_incoming(transfer)
        paths = routes(options["encoder"], info, options["intel"])
        transfer.check()
        job = _progress = Progress(transfer.number, None, transfer)
        with sc.video_workspace(transfer.directory) as work:
            thumb, movie = work / "preview.jpg", work / "proxy.mp4"
            try:
                width = info["poster_width"] if paths[0] in ("qsv","vaapi") else None
                thumbnail(sample, thumb, width=width)
                job.poster = thumb.read_bytes()
            except FF_ERRORS:
                pass
            del sample
            duration, route, audio = make_proxy({"title":transfer.title}, None, movie, paths, info, job, options)
            # De pijp kan pas succesvol sluiten na worker.notify en lib.claim.
            row = transfer.row
            source = sc.safe(lib.DATA, row["path"])
            full = probe(source)
            if full and (full["width"] != info["width"] or bool(full["audio"]) != bool(info["audio"])):
                raise ValueError("Afwijkende bronanalyse")
            if not job.poster:
                thumbnail(movie, thumb, duration)
            publish(row, {".mp4":movie, ".jpg":thumb}, full, job, duration, route,
                    "CPU" if route == "cpu" else "Quick Sync", conversion_stats(job, duration, audio))
    except incoming.Cancelled:
        pass
    except Exception as exc:
        # Ook na een fout aan de encoderzijde mag FTP ongestoord verder.
        transfer.close()
        if transfer.row:
            try:
                lib.finish(transfer.row, retry=True)
            except (OSError, KeyError, ValueError):
                lib.discard_stale(transfer.row)
        if not transfer.cancelled:
            lib.log(f"Vroege conversie uitgesteld tot na download ({type(exc).__name__}): {transfer.title}", "Video")
    finally:
        transfer.close()
        _progress = None
        lib.measure_free()
    return True


def convert(row):
    global _progress
    try:
        _convert(row)
    finally:
        _progress = None
        # Pas meten als de werkmap is opgeruimd.
        lib.measure_free()


def _convert(row):
    global _progress
    source = sc.safe(lib.DATA, row["path"])
    for ext in sc.DERIVED:
        if sc.stamp(source.with_suffix(ext)) and not sc.owned(source, row, ext):
            raise FileExistsError("Onbekend bijbestand")
    options = lib.options()
    mode = options["encoder"]
    reuse = row["duration"] and sc.owned(source, row, ".mp4")
    if not reuse and mode == "required" and not qsv_available():
        raise HardwareRequired("Intel-apparaat niet toegankelijk")
    info = {} if reuse else probe(source)
    paths = [] if reuse else routes(mode, info, options["intel"])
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
                        thumbnail(source, thumb, width=info["poster_width"])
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
            duration, route, audio = make_proxy(row, source, movie, paths, info, job, options)
            stats = conversion_stats(job, duration, audio)
            # Behoud het oude metadataveld voor eerdere versies van Recorder.
            codec = "CPU" if route == "cpu" else "Quick Sync"
        if not poster:
            thumbnail(movie, thumb, duration)
            outputs[".jpg"] = thumb
        publish(row, outputs, info, None if reuse else job, duration, route, codec, stats)


def process_next():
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
    return True


def test_source(path, seconds=1):
    """Korte, lokale 1080i-bron voor dezelfde decoder en filters als bij tv-opnames."""
    subprocess.run(FF + ["-f", "lavfi", "-i", f"testsrc2=size=1920x1080:rate=50:duration={seconds}",
                         "-f", "lavfi", "-i", f"anoisesrc=color=pink:seed=14:r=48000:duration={seconds}",
                         "-vf", "tinterlace=mode=interleave_top", "-c:a", "mp2", "-ac", "2", "-b:a", "192k",
                         "-c:v", "libx264", "-threads", "2", "-preset", "ultrafast",
                         "-flags", "+ilme+ildct", "-x264-params", "tff=1", "-f", "mpegts", str(path)],
                   timeout=90, check=True, stderr=subprocess.DEVNULL)
    info = probe(path)
    if (info.get("width") != PROXY_HEIGHT*16//9 or info.get("fields") not in INTERLACED
            or (info.get("audio") or {}).get("codec_name") != "mp2"):
        raise ValueError("Ongeldige testbron")
    info["frames"] = 25 * seconds
    return info


def benchmark():
    """Vergelijk op dezelfde lokale testbron; raak de bibliotheek niet aan."""
    seconds = 6
    results = []
    report = {"time": datetime.now().isoformat(timespec="seconds"), "seconds": seconds, "rows": results}
    with tempfile.TemporaryDirectory() as tmp:
        source, target = Path(tmp) / "test.ts", Path(tmp) / "test.mp4"
        try:
            info = test_source(source, seconds)
        except FF_ERRORS:
            report["error"] = "Kan de 1080i-testbron niet maken of lezen. Controleer de ruimte in /tmp."
            return report
        for route in (("qsv", "vaapi") if qsv_available() else ("cpu",)):
            for field, audio in ((None, "standard"), (None, "fast"), (540, "fast"), (360, "fast")):
                method = "Veld via CPU" if field else ("YADIF" if route == "cpu" else "Bob")
                row = {"route": LABELS[route], "method": method, "height": field or PROXY_HEIGHT, "audio": AUDIO[audio]}
                results.append(row)
                job = Progress("test", seconds)
                try:
                    encode(TS + ["-i", str(source)], target, route, info=info, progress=job,
                           audio=audio, benchmark=True, test_field=field)
                    row.update(speed=round(seconds/job.wall, 2), cpu=round(job.cpu, 3),
                               load=round(job.cpu*100/job.wall, 1), perHour=round(job.cpu*3600/seconds),
                               size=target.stat().st_size)
                except FF_ERRORS as exc:
                    row["error"] = type(exc).__name__
                finally:
                    target.unlink(missing_ok=True)
    return report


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
                    report[label] = f"1080i → {PROXY_HEIGHT}p geslaagd"
                else:
                    encode(TEST, target, route)
                    report[label] = f"H.264 {PROXY_HEIGHT}p geslaagd"
            except FF_ERRORS as exc:
                report[label] = "Mislukt: " + type(exc).__name__
        if info:
            try:
                thumbnail(source, Path(tmp) / "preview.jpg", width=info["poster_width"])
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
    lib.log("Diagnose afgerond. Bekijk het rapport bij Instellingen → Diagnose.", "Systeem")
