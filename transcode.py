"""FFmpeg-opdrachten voor Intel-video en CPU, met voortgang via een pijp."""
from contextlib import nullcontext
import json
from fractions import Fraction
import math
import os
import select
import subprocess
import threading
import time
from pathlib import Path

from preview import Preview


RENDER = "/dev/dri/renderD128"
FF = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "2", "-filter_threads", "1"]
TEST = ["-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=1"]
PROBE_LIMIT = 8 * 1024**2
MPEGTS = ["-f", "mpegts", "-probesize", str(PROBE_LIMIT)]
TS = ["-protocol_whitelist", "file", *MPEGTS]
PIPE = ["-protocol_whitelist", "pipe", *MPEGTS]
LABELS = {"qsv": "Intel Quick Sync", "vaapi": "Intel VAAPI",
          "hybrid": "Quick Sync + CPU", "cpu": "CPU"}
DECODERS = {"h264": "h264_qsv", "mpeg2video": "mpeg2_qsv", "hevc": "hevc_qsv"}
INTERLACED = ("tt", "bb", "tb", "bt")
PROXY_HEIGHT = 540
POSTER_HEIGHT = 360
SOFTWARE = f"yadif=deint=interlaced,scale=trunc({PROXY_HEIGHT}*dar/2)*2:{PROXY_HEIGHT},setsar=1"
VAAPI = ["-hwaccel", "vaapi", "-hwaccel_device", RENDER, "-hwaccel_output_format", "vaapi"]
AUDIO = {"copy": "AAC gekopieerd", "fast": "AAC snel", "standard": "AAC standaard", "none": "geen audio"}


def inspect_file(path, *, proxy=False):
    inputs = ["-protocol_whitelist", "file", "-f", "mov"] if proxy else TS
    sample = path if isinstance(path, bytes) else None
    if sample is not None:
        inputs = PIPE
    return json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", *inputs, "-show_entries",
        "stream=codec_type,codec_name,profile,channels,channel_layout,sample_rate,display_aspect_ratio,"
        "width,height,field_order,pix_fmt,avg_frame_rate,r_frame_rate,nb_frames,bit_rate:"
        "stream_tags=language:format=duration,bit_rate",
        "-of", "json", "pipe:0" if sample is not None else str(path)],
        input=sample, timeout=30, stderr=subprocess.DEVNULL))


def technical(info):
    """Bewaar alleen de geselecteerde eigenschappen, geen vrije tags of paden."""
    streams = info.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not video:
        return {}
    def fields(source, keys):
        return {k: source[k] for k in keys.split()
                if isinstance(source.get(k), (str, int)) and len(str(source[k])) <= 64
                and source[k] not in ("unknown", "N/A", "0:1")}

    result = fields(info.get("format", {}), "duration bit_rate")
    result["video"] = fields(video, "codec_name profile width height display_aspect_ratio field_order pix_fmt bit_rate")
    for key in ("avg_frame_rate", "r_frame_rate"):
        try:
            fps = Fraction(video.get(key, "0"))
            if 0 < fps <= 1000:
                result["video"]["fps"] = round(float(fps), 3)
                break
        except (ValueError, TypeError, ZeroDivisionError):
            continue
    for kind in ("audio", "subtitle"):
        tracks = [s for s in streams if s.get("codec_type") == kind]
        result[kind] = [fields(s, "codec_name profile channels channel_layout sample_rate bit_rate")
                        | fields(s.get("tags", {}), "language") for s in tracks[:16]]
    return result


def probe(path):
    """Een onleesbare tijdindex hoeft conversie niet te verhinderen."""
    try:
        info = inspect_file(path)
        stream = next(s for s in info["streams"] if s.get("codec_type") == "video")
        audio = next((s for s in info["streams"] if s.get("codec_type") == "audio"), None)
        width, height = stream["width"], stream["height"]
        if stream.get("display_aspect_ratio") not in (None, "N/A", "0:1"):
            width, height = map(int, stream["display_aspect_ratio"].split(":"))
        scaled = 2 * (PROXY_HEIGHT * width // (2 * height))
        poster_width = 2 * (POSTER_HEIGHT * width // (2 * height))
        if not 2 <= scaled <= 4096 or poster_width < 2:
            return {}
    except (OSError, ValueError, KeyError, TypeError, StopIteration, ZeroDivisionError, subprocess.SubprocessError):
        return {}
    try:
        duration = float(info["format"]["duration"])
    except (KeyError, ValueError, TypeError):
        duration = 0
    return {"width": scaled, "poster_width": poster_width,
            "decoder": DECODERS.get(stream.get("codec_name")), "audio": audio,
            "technical": technical(info),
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


def va_filter(width, height):
    return ("deinterlace_vaapi=mode=bob:rate=frame:auto=1,"
            f"scale_vaapi=w={width}:h={height}:format=nv12,setsar=1")


def supports_qsv(info):
    return (info.get("decoder") in DECODERS.values() and info.get("width")
            and info.get("fields") in (*INTERLACED, "progressive"))


def video_args(route, info, height=PROXY_HEIGHT):
    """Voor de volledige routes blijven de beelden op het apparaat."""
    # Houd bij gelijke beeldverhouding en beeldsnelheid de bits per pixel gelijk.
    bitrate = str(850_000 * height**2 // 360**2)
    qsv = ["-c:v", "h264_qsv", "-preset", "fast", "-b:v", bitrate]
    if route == "qsv":
        if not supports_qsv(info):
            raise ValueError("Onbekend bronformaat voor Quick Sync")
        device = ["-init_hw_device", f"vaapi=va:{RENDER}", "-init_hw_device", "qsv=qs@va",
                  "-filter_hw_device", "qs", "-hwaccel", "qsv", "-hwaccel_device", "qs",
                  "-hwaccel_output_format", "qsv", "-c:v:0", info["decoder"], "-extra_hw_frames", "32"]
        deint = "" if info["fields"] == "progressive" else ":deinterlace=bob"
        return device, f"vpp_qsv=w={info['width']}:h={height}:format=nv12{deint},setsar=1", qsv
    if route == "vaapi":
        return VAAPI, va_filter(info["width"], height), ["-c:v", "h264_vaapi", "-b:v", bitrate]
    if route == "hybrid":
        return ["-qsv_device", RENDER], SOFTWARE, qsv + ["-pix_fmt", "nv12"]
    if route == "cpu":
        return [], SOFTWARE, ["-c:v", "libx264", "-threads", "2", "-preset", "veryfast",
                              "-crf", "23", "-pix_fmt", "yuv420p"]
    raise ValueError("Onbekende videoroute")


class Progress:
    """Eén conversie tegelijk. Publiceer complete momentopnamen in het geheugen."""
    def __init__(self, number, duration, transfer=None):
        self.number = number
        self.duration = duration
        self.transfer = transfer
        self.poster = None
        self.started = time.monotonic()
        self.start("Miniatuur")

    def start(self, label):
        self.preview = None
        self.proxy_info = None
        self.state = {"id": self.number, "route": label, "seconds": 0, "percent": None, "speed": None}
        self.cpu = self.wall = None

    def report(self, fields):
        if self.preview:
            self.preview.update()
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
        result = {**self.state, "duration": self.duration, "elapsed": int(time.monotonic() - self.started)}
        if self.transfer:
            data = self.transfer
            result.update(incoming=not data.row, poster=bool(self.poster))
            if not self.duration and data.position and not data.growing:
                # De volledige tijdindex ontbreekt nog. Geef geen exacte tijd
                # voor een variabele bitrate; toon het ingelezen aandeel.
                result.update(percent=min(99, 100*data.position//data.size), byBytes=True)
        stream = self.preview
        if stream and stream.playlist:
            result.update(preview=stream.key, available=stream.playlist.seconds)
        return result


def read_progress(pipe, progress):
    fields = {}
    pending = b""
    while True:
        if progress.transfer:
            progress.transfer.protect_download()
        # Bij een stilstaande FTP-overdracht schrijft FFmpeg geen voortgang.
        # Haal ook het laatste afgesloten fragment vóór die pauze op.
        if progress.transfer and not select.select([pipe], [], [], 1)[0]:
            if progress.preview:
                progress.preview.update()
            continue
        data = os.read(pipe.fileno(), 8192)
        if not data:
            break
        *lines, pending = (pending + data).split(b"\n")
        for line in lines:
            key, _, value = line.decode("ascii", "replace").strip().partition("=")
            if key == "progress":
                progress.report(fields)
                fields = {}
            elif key in ("out_time_us", "speed"):
                fields[key] = value.strip()


def run_video(args, progress, timeout=12 * 3600):
    # Een blokkerende readline mag de tijdslimiet niet uitschakelen.
    start = time.monotonic()
    transfer = progress.transfer
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          stdin=subprocess.PIPE if transfer else subprocess.DEVNULL) as proc:
        timer = threading.Timer(timeout, proc.kill)
        timer.daemon = True
        timer.start()
        try:
            with transfer.pipe(proc) if transfer else nullcontext():
                read_progress(proc.stdout, progress)
                # Meet uitsluitend dit FFmpeg-proces, ook als tegelijk FTP of ffprobe draait.
                try:
                    _, status, usage = os.wait4(proc.pid, 0)
                    proc.returncode = os.waitstatus_to_exitcode(status)
                    progress.cpu = usage.ru_utime + usage.ru_stime
                    progress.wall = time.monotonic() - start
                except ChildProcessError:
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
           test_field=None, benchmark=False, preview=False):
    if test_field is not None and (not benchmark or test_field not in (360, 540)):
        raise ValueError("Veldselectie is alleen beschikbaar in de prestatietest")
    height = test_field or PROXY_HEIGHT
    device, filters, encoder = video_args(route, info or {}, height)
    if test_field:
        filters = field_filter(route, test_field)
    if speed:
        device = [*device, "-readrate", str(speed)]
    stats = ["-nostats", "-stats_period", "1", "-progress", "pipe:1"] if progress else []
    args = FF + stats + device + inputs + [
        "-map", "0:v:0", "-map", "0:a:0?", "-vf", filters, *encoder,
        *audio_args(audio)]
    if preview:
        stream = progress.preview = Preview(Path(target).parent, Path(target).name)
        # Eén groeiende fMP4 met een index van afgesloten fragmenten.
        args += ["-g", "50", "-flags", "+cgop"]
        if route == "cpu":
            args += ["-sc_threshold", "0"]
        args += ["-f", "hls", "-hls_time", "2", "-hls_playlist_type", "event",
                 "-hls_segment_type", "fmp4", "-hls_flags", "single_file+independent_segments",
                 "-hls_segment_filename", str(stream.video), str(stream.index)]
        run_video(args, progress)
        stream.update(final=True)
    else:
        args += ["-movflags", "+faststart", str(target)]
        if progress:
            run_video(args, progress, timeout=90 if benchmark else 12 * 3600)
        else:
            subprocess.run(args, check=True, stderr=subprocess.DEVNULL, timeout=30)
    meta = inspect_file(target, proxy=True)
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
    if progress:
        progress.proxy_info = technical(meta)
    return duration
