import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import media
import transcode as tc


class VideoTests(unittest.TestCase):
    def test_interlaced_and_anamorphic(self):
        stream = {"codec_name": "h264", "display_aspect_ratio": "16:9",
                  "width": 1440, "height": 1080, "field_order": "tt"}
        with patch.object(subprocess, "check_output", return_value=json.dumps({
                "streams": [stream], "format": {"duration": "90.5"}})):
            info = tc.probe(Path("test.ts"))
        self.assertEqual(info, {"width": 640, "duration": 90.5, "decoder": "h264_qsv", "fields": "tt"})
        with patch.object(media, "qsv_available", return_value=True):
            self.assertEqual(media.routes("required", info), ["qsv", "vaapi"])
            self.assertEqual(media.routes("required", {**info, "fields": "unknown"}), ["vaapi"])
            with self.assertRaises(media.HardwareRequired):
                media.routes("required", {})
        for route in ("qsv", "vaapi"):
            device, filters, encoder = tc.video_args(route, info)
            self.assertEqual(device[device.index("-hwaccel_output_format")+1], route)
            self.assertIn("deinterlace", filters)
            self.assertIn("w=640:h=360", filters)
            self.assertNotIn("hwdownload", filters)
            self.assertNotIn("hwupload", filters)
            self.assertIn("h264_"+route, encoder)
            self.assertIn("850k", encoder)
        device, filters, encoder = tc.video_args("qsv", {**info, "fields": "progressive"})
        self.assertIn("h264_qsv", device)
        self.assertNotIn("deinterlace", filters)

    def test_sd_without_duration(self):
        stream = {"codec_name": "mpeg2video", "display_aspect_ratio": "4:3",
                  "width": 720, "height": 576, "field_order": "bb"}
        with patch.object(subprocess, "check_output", return_value=json.dumps({"streams":[stream]})):
            info = tc.probe(Path("test.ts"))
        device, filters, _ = tc.video_args("qsv", info)
        self.assertIn("mpeg2_qsv", device)
        self.assertIn("w=480:h=360", filters)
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

    def test_diagnostics_cover_full_routes(self):
        info = {"width":640, "decoder":"h264_qsv", "fields":"tt", "duration":1}
        with patch.object(media, "qsv_available", return_value=True), \
             patch.object(media, "test_source", return_value=info), \
             patch.object(media, "encode", side_effect=[ValueError(), 1, 1, 1]) as encode, \
             patch.object(media, "thumbnail") as thumb, patch.object(media.lib, "put"):
            result = media.test_video()
        self.assertEqual([call.args[2] for call in encode.call_args_list], ["qsv","vaapi","hybrid","cpu"])
        self.assertIn("Mislukt", result["Intel Quick Sync"])
        self.assertIn("1080i", result["Intel VAAPI"])
        self.assertEqual(thumb.call_args.kwargs["width"], 640)
