"""Maak één keer per opname een afspeelbare MP4, met maximaal één encoder tegelijk."""
from datetime import datetime
import errno
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import humax
import library as lib
import sidecar as sc

RENDER = "/dev/dri/renderD128"
FF = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "2", "-filter_threads", "1"]
TEST = ["-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=1"]


def qsv_available():
    return os.access(RENDER, os.R_OK | os.W_OK)


def encode(inputs, target, hardware):
    device = ["-qsv_device", RENDER] if hardware else []
    encoder = (["-c:v", "h264_qsv", "-preset", "fast", "-b:v", "850k", "-pix_fmt", "nv12"]
               if hardware else ["-c:v", "libx264", "-threads", "2", "-preset", "veryfast",
                                 "-crf", "23", "-pix_fmt", "yuv420p"])
    args = FF + device + inputs + [
        "-map", "0:v:0", "-map", "0:a:0?", "-vf",
        "yadif=deint=interlaced,scale=trunc(360*dar/2)*2:360,setsar=1",
        *encoder, "-c:a", "aac", "-b:a", "96k", "-ac", "2",
        "-movflags", "+faststart", str(target)]
    subprocess.run(args, check=True, stderr=subprocess.DEVNULL,
                   timeout=30 if inputs == TEST else 12 * 3600)
    info = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "stream=codec_name,height:format=duration",
        "-of", "json", str(target)], timeout=30, stderr=subprocess.DEVNULL)
    meta = json.loads(info)
    if not any(s.get("height") == 360 and s["codec_name"] == "h264" for s in meta["streams"]):
        raise ValueError("Ongeldige proxy")
    return float(meta["format"]["duration"])


def thumbnail(source, target, duration=None):
    inputs = ["-protocol_whitelist", "file"]
    if duration is None:
        inputs += ["-f", "mpegts"]
    offset = 30 if duration is None else min(30, duration / 3)
    # Korte opnames en TS-bestanden zonder tijdindex: probeer het eerste
    # decodeerbare beeld als vooruitspoelen geen beeld oplevert.
    for seek in (["-ss", str(offset)], []):
        target.unlink(missing_ok=True)
        result = subprocess.run(FF + seek + inputs + ["-i", str(source), "-map", "0:v:0",
                                "-frames:v", "1", "-vf", "scale=trunc(360*dar/2)*2:360,setsar=1",
                                "-q:v", "4", "-update", "1", str(target)],
                                timeout=60, stderr=subprocess.DEVNULL)
        if not result.returncode and target.is_file() and target.stat().st_size:
            return
    raise ValueError("Geen miniatuur")


def convert(row):
    source = sc.safe(lib.DATA, row["path"])
    for ext in sc.DERIVED:
        if sc.stamp(source.with_suffix(ext)) and not sc.owned(source, row, ext):
            raise FileExistsError("Onbekend bijbestand")
    with tempfile.TemporaryDirectory(dir=source.parent, prefix=".recorder-") as work:
        thumb = Path(work) / "preview.jpg"
        outputs = {}
        poster = row["poster"] and sc.owned(source, row, ".jpg")
        if row["duration"] and sc.owned(source, row, ".mp4"):
            movie = source.with_suffix(".mp4")
            duration, codec = row["duration"], row["codec"]
        else:
            if not poster:
                try:
                    thumbnail(source, thumb)
                except (subprocess.SubprocessError, ValueError, OSError):
                    # Sommige TS-bestanden hebben geen bruikbare tijdindex.
                    # Probeer na de conversie opnieuw vanuit de MP4.
                    pass
                else:
                    lib.publish_poster(row, thumb)
                    poster = True
            movie = outputs[".mp4"] = Path(work) / "proxy.mp4"
            inputs = ["-protocol_whitelist", "file", "-f", "mpegts", "-i", str(source)]
            hardware = lib.options()["encoder"] == "auto" and qsv_available()
            try:
                duration = encode(inputs, movie, hardware)
            except (subprocess.SubprocessError, ValueError, KeyError, OSError):
                if not hardware:
                    raise
                lib.log("Quick Sync mislukt, opnieuw met CPU: " + row["title"], "Video")
                hardware = False
                duration = encode(inputs, movie, False)
            codec = "Quick Sync" if hardware else "CPU"
        if not poster:
            thumbnail(movie, thumb, duration)
            outputs[".jpg"] = thumb
        if lib.finish(row, outputs, codec, duration):
            lib.log(f"360p gereed via {codec}: {row['title']}", "Video")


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
        lib.log(f"Conversie mislukt: {row['title']} ({type(exc).__name__})", "Video")
    return True


def test_video():
    report = {"tijd": datetime.now().isoformat(timespec="seconds")}
    for hardware, label in ((True, "Quick Sync"), (False, "CPU")):
        if hardware and not qsv_available():
            report[label] = "Geen toegang tot het Intel-apparaat"
            continue
        try:
            with tempfile.TemporaryDirectory() as tmp:
                encode(TEST, Path(tmp) / "test.mp4", hardware)
            report[label] = "H.264 360p geslaagd"
        except Exception as exc:
            report[label] = "Mislukt: " + type(exc).__name__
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
