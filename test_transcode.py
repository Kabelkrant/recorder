import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import exports
import media
import preview
import transcode as tc


class VideoTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg ontbreekt")
    def test_preview_fragments_and_final_mp4(self):
        with tempfile.TemporaryDirectory() as work:
            src, target = Path(work)/"test.ts", Path(work)/"proxy.mp4"
            subprocess.run(tc.FF + ["-f","lavfi","-i","testsrc2=size=640x360:rate=25:duration=6",
                           "-f","lavfi","-i","anullsrc=duration=6","-c:v","mpeg2video","-c:a","aac",
                           "-f","mpegts",str(src)], check=True)
            job = tc.Progress("movie",6)
            info = tc.probe(src)
            self.assertEqual(tc.audio_mode(info,"auto"),"copy")
            duration = tc.encode(tc.TS + ["-i",str(src)],target,"cpu",info=info,progress=job,
                                 audio="copy",preview=True)
            self.assertAlmostEqual(duration,6,delta=0.15)
            self.assertAlmostEqual(job.snapshot()["available"],6,delta=0.15)
            video = job.proxy_info["video"]
            self.assertEqual((video["width"],video["height"],video["fps"]),(960,540,25))
            self.assertEqual(job.proxy_info["audio"][0]["codec_name"],"aac")
            stream = job.preview
            init = stream.read("init.mp4")[0]
            for name in ("0.m4s","1.m4s","2.m4s"):
                subprocess.run(tc.FF + ["-xerror","-i","pipe:0","-map","0:v","-map","0:a","-f","null","-"],
                               input=init+stream.read(name)[0],check=True,timeout=10)
            def packets(path):
                return subprocess.check_output(tc.FF + ["-i",str(path),"-map","0:v","-map","0:a",
                                                        "-c","copy","-f","streamhash","pipe:1"],timeout=10)
            self.assertEqual(stream.video,target)
            self.assertIn(b"moof",target.read_bytes())
            stream.index.unlink()
            self.assertEqual(preview.restore(stream.playlist.index,target.stat().st_size),stream.playlist)
            output = Path(work)/"download.mp4"
            with output.open("wb") as file:
                exports.remux(target,[target.stat().st_size,target.stat().st_mtime_ns],file)
            self.assertNotIn(b"moof",output.read_bytes())
            self.assertEqual(packets(output),packets(target))
            # De AAC-tijdstempel kan één beeld vóór het eerste videobeeld liggen.
            self.assertIn(int(tc.inspect_file(output,proxy=True)["streams"][0]["nb_frames"]),(150,151))

    def test_interlaced_and_anamorphic(self):
        stream = {"codec_type":"video", "codec_name": "h264", "display_aspect_ratio": "16:9",
                  "width": 1440, "height": 1080, "field_order": "tt"}
        with patch.object(subprocess, "check_output", return_value=json.dumps({
                "streams": [stream], "format": {"duration": "90.5"}})):
            info = tc.probe(Path("test.ts"))
        self.assertEqual(info.pop("technical")["video"]["width"], 1440)
        self.assertEqual(info, {"width": 960, "poster_width": 640, "duration": 90.5,
                                "decoder": "h264_qsv", "fields": "tt", "audio":None})
        with patch.object(media, "qsv_available", return_value=True):
            self.assertEqual(media.routes("required", info), ["qsv", "vaapi"])
            self.assertEqual(media.routes("required", info, "vaapi"), ["vaapi", "qsv"])
            self.assertEqual(media.routes("required", {**info, "fields": "unknown"}), ["vaapi"])
            with self.assertRaises(media.HardwareRequired):
                media.routes("required", {})
        for route in ("qsv", "vaapi"):
            device, filters, encoder = tc.video_args(route, info)
            self.assertEqual(device[device.index("-hwaccel_output_format")+1], route)
            self.assertIn("deinterlace", filters)
            self.assertIn("w=960:h=540", filters)
            self.assertNotIn("hwdownload", filters)
            self.assertNotIn("hwupload", filters)
            self.assertIn("h264_"+route, encoder)
        device, filters, encoder = tc.video_args("qsv", {**info, "fields": "progressive"})
        self.assertIn("h264_qsv", device)
        self.assertNotIn("deinterlace", filters)
        for route in ("hybrid","cpu"):
            self.assertIn("scale=trunc(540*dar/2)*2:540",tc.video_args(route,info)[1])

    def test_video_bitrate_per_resolution(self):
        info = {"width":960, "decoder":"h264_qsv", "fields":"tt"}
        for route in ("qsv","vaapi","hybrid"):
            for height,rate in ((540,"1912500"),(360,"850000")):
                encoder = tc.video_args(route,info,height)[2]
                self.assertEqual(encoder[encoder.index("-b:v")+1],rate)
        cpu = tc.video_args("cpu",info)[2]
        self.assertEqual(cpu[cpu.index("-crf")+1],"23")
        self.assertNotIn("-b:v",cpu)

    def test_sd_without_duration(self):
        stream = {"codec_type":"video", "codec_name": "mpeg2video", "display_aspect_ratio": "4:3",
                  "width": 720, "height": 576, "field_order": "bb"}
        with patch.object(subprocess, "check_output", return_value=json.dumps({"streams":[stream]})):
            info = tc.probe(Path("test.ts"))
        device, filters, _ = tc.video_args("qsv", info)
        self.assertIn("mpeg2_qsv", device)
        self.assertIn("w=720:h=540", filters)
        self.assertEqual(info["poster_width"],480)
        self.assertIsNone(info["duration"])
        with patch.object(subprocess, "check_output", side_effect=subprocess.TimeoutExpired("ffprobe", 30)):
            self.assertEqual(tc.probe(Path("test.ts")), {})

    def test_progress_pipe(self):
        progress = tc.Progress("movie", None)
        progress.start("CPU")
        tc.run_video([sys.executable, "-c", "print('out_time_us=2250000\\nspeed= 1.25x\\nprogress=end')"],
                     progress)
        self.assertEqual(progress.snapshot()["seconds"], 2)
        self.assertEqual(progress.snapshot()["speed"], 1.25)
        self.assertGreater(progress.wall, 0)
        self.assertGreaterEqual(progress.cpu, 0)
        self.assertIsNone(progress.snapshot()["percent"])
        progress = tc.Progress("movie", 10)
        progress.report({"out_time_us":"N/A", "speed":"N/A"})
        self.assertIsNone(progress.snapshot()["percent"])
        progress.report({"out_time_us":"11000000", "speed":"NaNx"})
        self.assertEqual(progress.snapshot()["percent"], 99)
        self.assertIsNone(progress.snapshot()["speed"])
        progress.start("Intel VAAPI")
        self.assertEqual(progress.snapshot()["seconds"], 0)
        with self.assertRaises(subprocess.CalledProcessError):
            tc.run_video([sys.executable, "-c", "raise SystemExit(1)"], progress)
        with self.assertRaises(subprocess.SubprocessError):
            tc.run_video([sys.executable, "-c", "import time; time.sleep(20)"], progress, timeout=.1)

    def test_audio_probe_and_fallback(self):
        video = {"codec_type":"video","codec_name":"h264","width":1920,"height":1080}
        audio = {"codec_type":"audio","codec_name":"aac","channels":2,"sample_rate":"48000","profile":"LC"}
        streams = [audio, video, {**audio, "channels":6}]
        with patch.object(subprocess, "check_output", return_value=json.dumps({"streams":streams})):
            info = tc.probe("test.ts")
        self.assertEqual(tc.audio_mode(info,"auto"),"copy")
        for mode in ("standard","fast"):
            self.assertEqual(tc.audio_mode(info,mode),mode)
        self.assertEqual(tc.audio_mode({},"auto"),"fast")
        self.assertEqual(tc.audio_mode({"audio":None},"auto"),"none")
        for change in ({"channels":6},{"codec_name":"mp2"},{"codec_name":"aac_latm"},
                       {"sample_rate":"32000"},{"profile":"HE-AAC"}):
            self.assertEqual(tc.audio_mode({"audio":audio|change},"auto"),"fast")
        job = tc.Progress("demo",10)
        with patch.object(media,"encode",side_effect=[ValueError(),10]) as encode, \
             patch.object(media.lib,"log"), patch.object(Path,"unlink"):
            result = media.make_proxy({"title":"Test"},Path("test.ts"),Path("test.mp4"),["qsv"],
                                      info,job,{"speed":2,"audio":"auto"})
        self.assertEqual(result,(10,"qsv","fast"))
        self.assertEqual([(c.args[2],c.kwargs["audio"],c.kwargs["speed"]) for c in encode.call_args_list],
                         [("qsv","copy",2),("qsv","fast",2)])

    def test_rate_option_and_field_isolation(self):
        meta = {"format":{"duration":1},"streams":[{"codec_name":"h264","width":960,"height":540}]}
        with patch.object(subprocess, "run") as run, patch.object(subprocess,"check_output",return_value=json.dumps(meta)):
            for speed in (4,2,1,0):
                tc.encode(["-i","test.ts"],"test.mp4","vaapi",info={"width":960},speed=speed)
                args = run.call_args.args[0]
                self.assertIn("fast",args)
                self.assertEqual(args.count("-readrate"),int(bool(speed)))
                if speed:
                    self.assertLess(args.index("-readrate"),args.index("-i"))
                    self.assertEqual(args[args.index("-readrate")+1],str(speed))
            with self.assertRaises(ValueError):
                tc.encode(["-i","test.ts"],"test.mp4","cpu",test_field=540)
        for route in ("qsv","vaapi"):
            self.assertIn("hwdownload,format=nv12,field=top,scale=960:540",tc.field_filter(route,540))
            self.assertIn("hwupload",tc.field_filter(route,360))

    def test_benchmark_independent_results(self):
        def encode(inputs, target, route, *, progress, **kwargs):
            if route=="qsv":
                raise ValueError()
            progress.cpu, progress.wall = 1.5, 2
            target.write_bytes(b"mp4")
        with patch.object(media,"qsv_available",return_value=True), patch.object(media,"test_source"), \
             patch.object(media,"encode",side_effect=encode):
            rows = media.benchmark()["rows"]
        self.assertEqual(len(rows),8)
        self.assertTrue(all("error" in r for r in rows[:4]))
        self.assertEqual([r["height"] for r in rows[4:]],[540,540,540,360])
        self.assertEqual((rows[4]["load"],rows[4]["perHour"],rows[4]["speed"],rows[4]["size"]),(75,900,3,3))

    def test_diagnostics_cover_full_routes(self):
        info = {"width":960, "poster_width":640, "decoder":"h264_qsv", "fields":"tt", "duration":1}
        with patch.object(media, "qsv_available", return_value=True), \
             patch.object(media, "test_source", return_value=info), \
             patch.object(media, "encode", side_effect=[ValueError(), 1, 1, 1]) as encode, \
             patch.object(media, "thumbnail") as thumb, patch.object(media.lib, "put"):
            result = media.test_video()
        self.assertEqual([call.args[2] for call in encode.call_args_list], ["qsv","vaapi","hybrid","cpu"])
        self.assertIn("Mislukt", result["Intel Quick Sync"])
        self.assertIn("1080i → 540p", result["Intel VAAPI"])
        self.assertEqual(thumb.call_args.kwargs["width"], 640)
