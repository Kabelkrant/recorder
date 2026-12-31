"""FFmpeg-opdrachten voor Intel-video en CPU, met voortgang via een pijp."""
import json
import math
import os
import subprocess
import threading
import time


RENDER = "/dev/dri/renderD128"
FF = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "2", "-filter_threads", "1"]
TEST = ["-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=1"]
TS = ["-protocol_whitelist", "file", "-f", "mpegts"]
LABELS = {"qsv": "Intel Quick Sync", "vaapi": "Intel VAAPI",
          "hybrid": "Quick Sync + CPU", "cpu": "CPU"}
DECODERS = {"h264": "h264_qsv", "mpeg2video": "mpeg2_qsv", "hevc": "hevc_qsv"}
INTERLACED = ("tt", "bb", "tb", "bt")
SOFTWARE = "yadif=deint=interlaced,scale=trunc(360*dar/2)*2:360,setsar=1"
VAAPI = ["-hwaccel", "vaapi", "-hwaccel_device", RENDER, "-hwaccel_output_format", "vaapi"]
AUDIO = {"copy": "AAC gekopieerd", "fast": "AAC snel", "standard": "AAC standaard", "none": "geen audio"}


def probe(path):
    """Een onleesbare tijdindex hoeft conversie niet te verhinderen."""
    try:
        info = json.loads(subprocess.check_output([
            "ffprobe", "-v", "error", *TS, "-show_entries",
            "stream=codec_type,codec_name,profile,channels,sample_rate,display_aspect_ratio,width,height,field_order:format=duration",
            "-of", "json", str(path)], timeout=30, stderr=subprocess.DEVNULL))
        stream = next(s for s in info["streams"] if s.get("codec_type") == "video")
        audio = next((s for s in info["streams"] if s.get("codec_type") == "audio"), None)
        width, height = stream["width"], stream["height"]
        if stream.get("display_aspect_ratio") not in (None, "N/A", "0:1"):
            width, height = map(int, stream["display_aspect_ratio"].split(":"))
        scaled = 2 * (180 * width // height)
        if not 2 <= scaled <= 4096:
            return {}
    except (OSError, ValueError, KeyError, TypeError, StopIteration, ZeroDivisionError, subprocess.SubprocessError):
        return {}
    try:
        duration = float(info["format"]["duration"])
    except (KeyError, ValueError, TypeError):
        duration = 0
    return {"width": scaled, "decoder": DECODERS.get(stream.get("codec_name")), "audio": audio,
            "fields": stream.get("field_order"), "duration": duration if 0 < duration < 1e9 else None}


def audio_mode(info, preference):
    stream = info.get("audio")
    if "audio" in info and stream is None:
        return "none"
    if (preference == "auto" and stream and stream.get("codec_name") == "aac"
            and stream.get("profile") == "LC" and stream.get("channels") in (1, 2)
            and stream.get("sample_rate") in ("44100", "48000")):
        return "copy"
    return "standard" if preference == "standard" else "fast"


def audio_args(mode):
    if mode == "copy":
        return ["-c:a", "copy", "-bsf:a", "aac_adtstoasc"]
    if mode == "none":
        return ["-an"]
    return ["-c:a", "aac", "-aac_coder", "fast" if mode == "fast" else "twoloop",
            "-b:a", "96k", "-ac", "2"]


def va_filter(width):
    return ("deinterlace_vaapi=mode=bob:rate=frame:auto=1,"
            f"scale_vaapi=w={width}:h=360:format=nv12,setsar=1")


def supports_qsv(info):
    return (info.get("decoder") in DECODERS.values() and info.get("width")
            and info.get("fields") in (*INTERLACED, "progressive"))


def video_args(route, info):
    """Voor de volledige routes blijven de beelden op het apparaat."""
    qsv = ["-c:v", "h264_qsv", "-preset", "fast", "-b:v", "850k"]
    if route == "qsv":
        if not supports_qsv(info):
            raise ValueError("Onbekend bronformaat voor Quick Sync")
        device = ["-init_hw_device", f"vaapi=va:{RENDER}", "-init_hw_device", "qsv=qs@va",
                  "-filter_hw_device", "qs", "-hwaccel", "qsv", "-hwaccel_device", "qs",
                  "-hwaccel_output_format", "qsv", "-c:v:0", info["decoder"], "-extra_hw_frames", "32"]
        deint = "" if info["fields"] == "progressive" else ":deinterlace=bob"
        return device, f"vpp_qsv=w={info['width']}:h=360:format=nv12{deint},setsar=1", qsv
    if route == "vaapi":
        return VAAPI, va_filter(info["width"]), ["-c:v", "h264_vaapi", "-b:v", "850k"]
    if route == "hybrid":
        return ["-qsv_device", RENDER], SOFTWARE, qsv + ["-pix_fmt", "nv12"]
    if route == "cpu":
        return [], SOFTWARE, ["-c:v", "libx264", "-threads", "2", "-preset", "veryfast",
                              "-crf", "23", "-pix_fmt", "yuv420p"]
    raise ValueError("Onbekende videoroute")


class Progress:
    """Eén conversie tegelijk. Publiceer complete momentopnamen in het geheugen."""
    def __init__(self, number, duration):
        self.number = number
        self.duration = duration
        self.started = time.monotonic()
        self.start("Miniatuur")

    def start(self, label):
        self.state = {"id": self.number, "route": label, "seconds": 0, "percent": None, "speed": None}
        self.cpu = self.wall = None

    def report(self, fields):
        try:
            seconds = max(0, int(fields["out_time_us"]) / 1000000)
        except (ValueError, KeyError):
            return
        try:
            speed = float(fields["speed"].rstrip("x"))
        except (KeyError, ValueError):
            speed = 0
        percent = min(99, int(seconds * 100 / self.duration)) if self.duration else None
        self.state = {**self.state, "seconds": int(seconds), "percent": percent,
                      "speed": round(speed, 2) if math.isfinite(speed) and speed > 0 else None}

    def snapshot(self):
        return {**self.state, "duration": self.duration, "elapsed": int(time.monotonic() - self.started)}


def run_video(args, progress, timeout=12 * 3600):
    # Een blokkerende readline mag de tijdslimiet niet uitschakelen.
    start = time.monotonic()
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          text=True, encoding="ascii", errors="replace") as proc:
        timer = threading.Timer(timeout, proc.kill)
        timer.daemon = True
        timer.start()
        try:
            fields = {}
            for line in proc.stdout:
                key, _, value = line.strip().partition("=")
                if key == "progress":
                    progress.report(fields)
                    fields = {}
                elif key in ("out_time_us", "speed"):
                    fields[key] = value.strip()
            # Meet uitsluitend dit FFmpeg-proces, ook als tegelijk FTP of ffprobe draait.
            try:
                _, status, usage = os.wait4(proc.pid, 0)
                proc.returncode = os.waitstatus_to_exitcode(status)
                progress.cpu = usage.ru_utime + usage.ru_stime
                progress.wall = time.monotonic() - start
            except ChildProcessError:
                # Bij een time-out kan Popen.kill() de exitstatus al hebben opgehaald.
                raise subprocess.TimeoutExpired(args, timeout) from None
            if proc.returncode:
                raise subprocess.CalledProcessError(proc.returncode, "ffmpeg")
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()


def field_filter(route, height):
    """Alleen voor de prestatiemeting met een bekende 1080i50-bron."""
    filters = f"field=top,scale={height*16//9}:{height},setsar=1,setfield=prog"
    if route == "cpu":
        return filters
    return "hwdownload,format=nv12," + filters + ",format=nv12,hwupload=extra_hw_frames=32"


def encode(inputs, target, route, *, info=None, progress=None, speed=0, audio="fast",
           test_field=None, benchmark=False):
    device, filters, encoder = video_args(route, info or {})
    if test_field:
        if not benchmark or test_field not in (360, 540):
            raise ValueError("Veldselectie is alleen beschikbaar in de prestatietest")
        filters = field_filter(route, test_field)
    if speed:
        device = [*device, "-readrate", str(speed)]
    stats = ["-nostats", "-stats_period", "1", "-progress", "pipe:1"] if progress else []
    args = FF + stats + device + inputs + [
        "-map", "0:v:0", "-map", "0:a:0?", "-vf", filters, *encoder,
        *audio_args(audio), "-movflags", "+faststart", str(target)]
    if progress:
        run_video(args, progress, timeout=90 if benchmark else 12 * 3600)
    else:
        subprocess.run(args, check=True, stderr=subprocess.DEVNULL, timeout=30)
    meta = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries",
        "stream=codec_name,width,height,avg_frame_rate,nb_frames,field_order:format=duration",
        "-of", "json", str(target)], timeout=30, stderr=subprocess.DEVNULL))
    height = test_field or 360
    width = height*16//9 if benchmark else (info or {}).get("width")
    if not any(s.get("height") == height and s["codec_name"] == "h264"
               and (not (benchmark or route in ("qsv", "vaapi")) or s["width"] == width)
               and (not benchmark or (s.get("avg_frame_rate") == "25/1"
                                      and s.get("field_order") == "progressive"
                                      and int(s.get("nb_frames", 0)) == info["frames"]))
               for s in meta["streams"]):
        raise ValueError("Ongeldige proxy")
    if (benchmark or (info or {}).get("audio")) and not any(s.get("codec_name") == "aac" for s in meta["streams"]):
        raise ValueError("AAC-spoor ontbreekt")
    duration = float(meta["format"]["duration"])
    if not 0 < duration < 1e9:
        raise ValueError("Ongeldige speelduur")
    return duration
