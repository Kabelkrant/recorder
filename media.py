"""Maak één keer per opname een afspeelbare MP4, met maximaal één encoder tegelijk."""
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import humax
import library as lib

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


def convert(row):
    source = lib.safe(lib.DATA, row["path"])
    inputs = ["-protocol_whitelist", "file", "-f", "mpegts", "-i", str(source)]
    temp = lib.proxy(row, "part.mp4")
    thumb = lib.proxy(row, "part.jpg")
    mode = lib.options()["encoder"]
    hardware = mode == "auto" and qsv_available()
    try:
        try:
            duration = encode(inputs, temp, hardware)
        except (subprocess.SubprocessError, ValueError, KeyError, OSError):
            if not hardware:
                raise
            lib.log("Quick Sync mislukt, opnieuw met CPU: " + row["title"], "Video")
            hardware = False
            duration = encode(inputs, temp, False)
        subprocess.run(FF + ["-ss", str(min(30, duration / 3)), "-i", str(temp),
                             "-frames:v", "1", "-q:v", "4", str(thumb)],
                       timeout=60, stderr=subprocess.DEVNULL)
        codec = "Quick Sync" if hardware else "CPU"
        with lib.db() as c:
            c.execute("BEGIN IMMEDIATE")
            if source.stat().st_mtime_ns != row["mtime"]:
                c.execute("UPDATE items SET proxy='wachtrij' WHERE id=?", (row["id"],))
                return
            temp.replace(lib.proxy(row))
            if thumb.is_file():
                thumb.replace(lib.proxy(row, "jpg"))
            c.execute("UPDATE items SET proxy='klaar',codec=?,duration=? WHERE id=?",
                      (codec, duration, row["id"]))
        lib.log(f"360p gereed via {codec}: {row['title']}", "Video")
    finally:
        temp.unlink(missing_ok=True)
        thumb.unlink(missing_ok=True)


def process_next():
    with lib.db() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT * FROM items WHERE proxy='wachtrij' ORDER BY recorded DESC LIMIT 1").fetchone()
        if not row:
            return False
        c.execute("UPDATE items SET proxy='bezig' WHERE id=?", (row["id"],))
    try:
        convert(row)
    except Exception as exc:
        with lib.db() as c:
            c.execute("UPDATE items SET proxy='fout' WHERE id=? AND proxy='bezig'", (row["id"],))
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
        with humax.connect(lib.CONFIG / "ftp.json") as ftp:
            stage = "actieve dataverbinding"
            files = humax.scan(ftp)
            report["FTP"] = {"lijst": True, "opnames": sum(p.suffix.lower() == ".ts" for p in files)}
    except Exception as exc:
        report["FTP"] = f"Fout bij {stage}: {type(exc).__name__}"
    lib.put("diagnose", report)
    lib.log("Diagnose afgerond. Bekijk het rapport bij Instellingen.", "Systeem")
