from datetime import datetime
from pathlib import Path
import shutil
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import humax
import library as lib
import media
import server


class ContainerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        mounts = patch.multiple(lib, DATA=root / "data", CONFIG=root / "config")
        mounts.start()
        self.addCleanup(mounts.stop)
        lib.DATA.mkdir()
        lib.CONFIG.mkdir()
        lib.init()
        server.init_login()
        self.client = server.app.test_client()
        self.address = "http://192.168.1.20:8045"
        self.client.environ_base["REMOTE_ADDR"] = "192.168.1.25"
        self.assertEqual(self.login().status_code, 204)
        self.movie = lib.DATA / "2026-12/30 Woensdag/Film_20261230_2044.ts"
        self.movie.parent.mkdir(parents=True)
        self.movie.write_bytes(b"0123456789")
        self.movie.with_suffix(".nts").write_bytes(b"abc")
        entry = {"day": "2026-12-30", "files": {p.name: [p.stat().st_size,"Dec","30","20:44"]
                                                 for p in self.movie.parent.iterdir()}}
        humax.save(lib.DATA / ".humax.json", {self.movie.stem: entry})
        lib.index()
        self.other = {Path("iets.ts"): (3, "Dec", "30", "20:45")}
        lib.put("options", dict(lib.DEFAULTS, cleanup=True))

    def post(self, path, body=None):
        return self.client.post("/api/" + path, base_url=self.address, json=body or {},
                                headers={"Origin": self.address, "X-Humax": "1"})

    def login(self):
        return self.post("login", {"code": (lib.CONFIG / "toegangscode.txt").read_text()})

    def get(self, path="/api", **kwargs):
        return self.client.get(path, base_url=self.address, **kwargs)

    def observe(self, day):
        lib.observe(self.other, self.other, True, day*86400)

    def test_retention(self):
        self.observe(1)
        self.observe(7)
        self.assertTrue(self.movie.exists())
        self.observe(8)
        self.assertFalse(self.movie.exists())
        self.assertFalse(self.movie.with_suffix(".nts").exists())
        self.assertFalse(self.get().json["items"])

    def test_lock(self):
        self.assertEqual(self.post("items/1/lock").status_code, 204)
        self.observe(1)
        self.observe(9)
        lib.init()
        self.assertTrue(self.get().json["items"][0]["locked"])
        self.assertTrue(self.movie.exists())
        self.post("items/1/unlock")
        self.observe(10)
        self.assertFalse(self.movie.exists())

    def test_incomplete_or_empty(self):
        self.observe(1)
        lib.observe({}, {}, True, 900000)
        lib.observe(self.other, self.other, False, 900000)
        lib.observe({}, self.other, True, 900000)
        lib.observe({Path("anders.ts"): ()}, self.other, True, 900000)
        self.assertTrue(self.movie.exists())

    def test_return(self):
        self.observe(1)
        lib.observe({Path(self.movie.name): ()}, self.other)
        self.observe(9)
        self.assertTrue(self.movie.exists())

    def test_unmanaged_and_different_size(self):
        local = lib.DATA / "Lokaal.ts"
        local.write_bytes(b"xyz")
        self.movie.write_bytes(b"andere grootte")
        lib.index()
        self.observe(1)
        self.observe(10)
        self.assertTrue(local.exists())
        self.assertTrue(self.movie.exists())

    def test_no_cleanup_by_default(self):
        lib.put("options", lib.DEFAULTS)
        self.observe(1)
        self.observe(10)
        self.assertTrue(self.movie.exists())

    def test_origin_and_lan(self):
        self.assertEqual(self.client.get("/api").status_code, 401)
        self.assertEqual(self.client.post("/api/start/sync", base_url=self.address, json={}).status_code, 403)
        self.assertEqual(self.get(environ_overrides={"REMOTE_ADDR":"192.0.2.99"},
                                  headers={"X-Forwarded-For":"127.0.0.1"}).status_code, 403)
        self.assertEqual(self.client.post("/api/logout", base_url=self.address, json={},
                         headers={"Origin": "http://other.example", "X-Humax": "1"}).status_code, 403)
        self.assertEqual(self.get().status_code, 200)

    def test_access_control(self):
        self.assertEqual(self.post("logout").status_code, 204)
        for path in ("/api", "/api/events", "/media/1/original", "/media/1/play"):
            self.assertEqual(self.get(path).status_code, 401)
        self.assertEqual(self.post("login", {"code": ""}).status_code, 401)
        path = lib.CONFIG / "toegangscode.txt"
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        server.init_login()
        self.assertEqual(self.login().status_code, 204)
        self.assertNotIn(path.read_text().strip(), self.get().text)

    def test_optional_reverse_proxy(self):
        self.address = "https://tv.example.org"
        self.assertEqual(self.login().status_code, 204)
        self.assertEqual(self.get().status_code, 200)

    def test_encoder_independent(self):
        self.assertEqual(lib.options()["encoder"], "cpu")
        self.assertEqual(self.post("video", {"encoder":"auto"}).status_code, 204)
        self.assertEqual(self.post("options", {"windows":[], "cleanup":False}).status_code, 204)
        self.assertEqual(lib.options()["encoder"], "auto")
        self.assertEqual(self.post("video", {"encoder":"qsv"}).status_code, 400)
        self.assertEqual(self.post("video", {"encoder":"cpu"}).status_code, 204)
        self.assertEqual(lib.options()["windows"], [])

    def test_video_test_without_tuner(self):
        with patch.object(media,"qsv_available",return_value=False), \
             patch.object(media,"encode") as encode, patch.object(humax,"connect") as ftp:
            media.test_video()
            ftp.assert_not_called()
            self.assertEqual(encode.call_count, 1)
            self.assertFalse(encode.call_args.args[-1])

    def test_compose_documentation(self):
        project = Path(__file__).parent
        examples = re.findall(r"```yaml\n(.*?)```", (project/"README.md").read_text(), re.S)
        expected = [(project/name).read_text() for name in ("docker-compose.yml", "docker-compose.qsv.yml")]
        self.assertEqual(examples, expected)

    def test_cpu_on_missing_device_and_failure(self):
        with lib.db() as c:
            row = c.execute("SELECT * FROM items").fetchone()
        def fake_encode(inputs, target, hardware):
            if hardware:
                raise subprocess.CalledProcessError(1, "ffmpeg")
            target.write_bytes(b"mp4")
            return 10
        for mode, available, calls in (("cpu",True,[False]),("auto",False,[False]),("auto",True,[True,False])):
            lib.put("encoder", mode)
            with patch.object(media, "qsv_available", return_value=available), \
                 patch.object(media, "encode", side_effect=fake_encode) as encode, \
                 patch.object(subprocess, "run"):
                media.convert(row)
                self.assertEqual([call.args[-1] for call in encode.call_args_list], calls)

    def test_ranges(self):
        response = self.get("/media/1/original", headers={"Range":"bytes=2-4"})
        with response:
            self.assertEqual(response.status_code, 206)
            self.assertEqual(response.data, b"234")
            self.assertIn("attachment", response.headers["Content-Disposition"])

    def test_schedule(self):
        (lib.CONFIG / "ftp.json").touch()
        windows = [["01:00","02:00"],["14:30","15:00"]]
        self.assertEqual(self.post("options", dict(lib.DEFAULTS, windows=windows)).status_code, 204)
        with patch.object(server, "launch", return_value=True) as launch:
            for h,m in [(0,59),(1,0),(1,1),(2,0),(14,30),(14,35),(15,0)]:
                server.schedule(datetime(2026,12,30,h,m))
            self.assertEqual(launch.call_count, 2)
        windows[1] = ["01:30","04:00"]
        self.assertEqual(self.post("options", dict(lib.DEFAULTS, windows=windows)).status_code, 400)

    def test_concurrent(self):
        with server.busy:
            self.assertEqual(self.post("start/diagnose").status_code, 409)

    def test_diagnose(self):
        with patch.object(media,"encode",return_value=1):
            media.diagnose()
        report = self.get().json["report"]
        self.assertTrue(report["data"]["schrijven"])
        self.assertIn("aanmelden", report["FTP"])
        self.assertNotIn(self.movie.name, str(report))

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg ontbreekt")
    def test_real_conversion(self):
        subprocess.run(media.FF + media.TEST + ["-f","lavfi","-i","anullsrc=duration=1",
                       "-c:v","mpeg2video","-c:a","mp2","-f","mpegts",str(self.movie)],check=True)
        state = lib.manifest()
        state[self.movie.stem]["files"][self.movie.name][0] = self.movie.stat().st_size
        humax.save(lib.DATA / ".humax.json", state)
        lib.index()
        self.assertTrue(media.process_next())
        item = self.get().json["items"][0]
        self.assertEqual((item["proxy"],item["codec"]),("klaar","CPU"))
        audio = subprocess.check_output(["ffprobe","-v","error","-select_streams","a",
                     "-show_entries","stream=codec_name","-of","csv=p=0",str(lib.proxy(item))])
        self.assertIn(b"aac", audio)
        for kind in ("poster","play","proxy"):
            with self.get("/media/1/"+kind) as response:
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.data)
        self.observe(1)
        self.observe(9)
        self.assertFalse(lib.proxy(item).exists())
