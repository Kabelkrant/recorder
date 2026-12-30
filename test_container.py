from datetime import datetime
from pathlib import Path
import shutil
import re
import secrets
import socket
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import humax
import library as lib
import media
import preferences as pref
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
        env = patch.multiple(pref, OVERRIDES={}, LOCKS={})
        env.start()
        self.addCleanup(env.stop)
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
        lib.put("options", {"cleanup": True})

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
        readme = (project / "README.md").read_text()
        base, devices = re.findall(r"```yaml\n(.*?)```", readme, re.S)
        self.assertEqual(base, (project / "docker-compose.yml").read_text())
        self.assertEqual(base + "\n" + devices, (project / "docker-compose.qsv.yml").read_text())
        for name in ("docker-compose.yml", "docker-compose.qsv.yml", "docker-compose.host.yml"):
            self.assertIn("image: ghcr.io/kabelkrant/recorder:latest\n", (project / name).read_text())

    def test_settings_coverage(self):
        project = Path(__file__).parent
        readme = (project / "README.md").read_text()
        page = (project / "static/index.html").read_text()
        self.assertEqual(set(pref.NAMES), set(pref.DEFAULTS) | pref.SECRETS)
        self.assertEqual(set(pref.NAMES), set(re.findall(r'data-source="(\w+)"', page)))
        for key, name in pref.NAMES.items():
            self.assertIn(f"`{name}`", readme)
            if key in pref.SECRETS:
                self.assertIn(f"`{name}_FILE`", readme)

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
        self.assertEqual(self.post("options", {"host":"192.168.1.50", "windows":windows}).status_code, 204)
        with patch.object(server, "launch", return_value=True) as launch:
            for h,m in [(0,59),(1,0),(1,1),(2,0),(14,30),(14,35),(15,0)]:
                server.schedule(datetime(2026,12,30,h,m))
            self.assertEqual(launch.call_count, 2)
        windows[1] = ["01:30","04:00"]
        self.assertEqual(self.post("options", {"windows":windows}).status_code, 400)

    def test_environment_locks(self):
        variables = {
            "HUMAX_HOST":"192.168.1.22", "HUMAX_PORT":"2121", "FTP_ACTIVE_IP":"192.168.1.20",
            "HUMAX_PIN":str(secrets.randbelow(10000)).zfill(4),
            "WEB_BIND":"127.0.0.1", "WEB_PORT":"8050", "WEB_ACCESS_CODE":secrets.token_urlsafe(),
            "TZ":"Europe/Brussels", "QUICK_SYNC":"true", "AUTO_DELETE":"false",
            "MANUAL_SYNC_MINUTES":"120", "SYNC_WINDOWS":"01:00-03:00, 13:15-14:00",
            "RETENTION_DAYS":"30",
        }
        pref.OVERRIDES, pref.LOCKS = pref.environment(variables)
        self.assertEqual(set(pref.LOCKS),set(pref.NAMES))
        data = self.get().json
        self.assertTrue(data["configured"])
        self.assertEqual(data["locked"], pref.NAMES)
        self.assertEqual(data["options"]["windows"], [["01:00","03:00"],["13:15","14:00"]])
        self.assertFalse(data["options"]["cleanup"])
        self.assertEqual(data["options"]["encoder"],"auto")
        self.assertTrue(pref.SECRETS.isdisjoint(data["options"]))
        for key in pref.NAMES:
            path = {"access":"access", "encoder":"video"}.get(key,"options")
            self.assertEqual(self.post(path,{key:None}).status_code,409)
        self.assertFalse((lib.CONFIG/"ftp.json").exists())
        self.assertTrue(lib.get("options")["cleanup"])

    def test_precedence_and_removal(self):
        self.assertEqual(self.post("options", {"days":14}).status_code,204)
        pref.OVERRIDES, pref.LOCKS = pref.environment({"RETENTION_DAYS":"45", "SYNC_WINDOWS":"off"})
        self.assertEqual(lib.options()["days"],45)
        self.assertEqual(lib.options()["windows"],[])
        self.assertEqual(self.post("options", {"days":5,"minutes":30}).status_code,409)
        self.assertEqual(lib.options()["minutes"],60)
        self.assertEqual(self.post("options", {"minutes":30}).status_code,204)
        pref.OVERRIDES, pref.LOCKS = pref.environment({})
        self.assertEqual(lib.options()["days"],14)
        self.assertEqual(lib.options()["minutes"],30)
        self.assertEqual(lib.options()["windows"],[["01:00","02:00"]])

    def test_environment_secrets_from_file(self):
        path = lib.CONFIG / "input"
        path.write_text(secrets.token_urlsafe()+"\n")
        pref.OVERRIDES,pref.LOCKS = pref.environment({"WEB_ACCESS_CODE_FILE":str(path)})
        server.init_login()
        self.post("logout")
        self.assertEqual(self.login().status_code,401)
        self.assertEqual(self.post("login", {"code":path.read_text()}).status_code,204)
        self.assertEqual(self.get().json["sources"]["access"],"WEB_ACCESS_CODE_FILE")
        self.assertFalse(path.read_text().strip() in self.get().text)
        path.write_text(str(secrets.randbelow(10000)).zfill(4)+"\n")
        pref.OVERRIDES,pref.LOCKS = pref.environment({"HUMAX_PIN_FILE":str(path)})
        self.assertTrue(lib.endpoint().pin == path.read_text().strip())
        with self.assertRaises(ValueError):
            pref.environment({"HUMAX_PIN_FILE":str(path),"HUMAX_PIN":path.read_text()})

    def test_invalid_environment(self):
        for name, value in [("HUMAX_HOST","example.org"), ("HUMAX_PORT","0"), ("TZ","bad/zone"),
                            ("FTP_ACTIVE_IP","127.0.0.1"), ("FTP_ACTIVE_IP","0.0.0.0"),
                            ("WEB_BIND","0.0.0.0"), ("WEB_PORT","80"), ("HUMAX_PIN",""),
                            ("MANUAL_SYNC_MINUTES","1"), ("RETENTION_DAYS","-2"),
                            ("QUICK_SYNC","yes"), ("AUTO_DELETE","1"),
                            ("SYNC_WINDOWS","09:00-11:00,10:30-12:00")]:
            with self.assertRaises(ValueError,msg=name):
                pref.environment({name:value})

    def test_manual_duration_and_ftp(self):
        target = {"host":"192.168.1.30", "ftpPort":2121, "minutes":90,
                  "activeIp":"192.168.1.20",
                  "pin":str(secrets.randbelow(10000)).zfill(4)}
        self.assertEqual(self.post("options",target).status_code,204)
        now = server.time.time()
        with patch.object(server.time,"time",return_value=now), patch.object(server,"launch") as launch:
            self.assertEqual(self.post("start/sync").status_code,202)
            launch.assert_called_once_with("Handmatige synchronisatie",now+5400)
        with patch.object(humax,"ActiveFTP") as client:
            client.return_value.pwd.return_value=humax.ROOT
            with humax.connect(lib.endpoint()):
                client.return_value.connect.assert_called_once_with(target["host"],2121)
                self.assertEqual(client.return_value.active_ip, target["activeIp"])
                self.assertTrue(client.return_value.login.call_args.args[1] == target["pin"])
        self.assertNotIn("pin",lib.get("options"))
        self.assertEqual((lib.CONFIG/"ftp.json").stat().st_mode & 0o777,0o600)

    def test_retention_configurable(self):
        self.assertEqual(self.post("options", {"days":0}).status_code,400)
        self.assertEqual(self.post("options", {"days":14}).status_code,204)
        self.observe(1)
        self.observe(14)
        self.assertTrue(self.movie.exists())
        self.observe(15)
        self.assertFalse(self.movie.exists())

    def test_web_address_and_port(self):
        with patch.dict(server.app.config, LISTENER=("127.0.0.1",8045)):
            self.assertEqual(self.post("options",{"bind":"0.0.0.0"}).status_code,400)
            self.assertEqual(self.post("options",{"port":51000}).status_code,400)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1",0))
                port=sock.getsockname()[1]
                self.assertEqual(self.post("options",{"port":port}).status_code,400)
            self.assertEqual(self.post("options",{"port":port}).status_code,204)
            self.assertTrue(self.get().json["restart"])

    def test_change_access(self):
        code = secrets.token_urlsafe()
        self.assertEqual(self.post("access",{"access":code}).status_code,400)
        current=(lib.CONFIG/"toegangscode.txt").read_text()
        self.assertEqual(self.post("access",{"current":current,"access":code}).status_code,204)
        self.assertEqual(self.get().status_code,401)
        server.init_login()
        self.assertEqual(self.post("login",{"code":current}).status_code,401)
        self.assertEqual(self.post("login",{"code":code}).status_code,204)
        self.assertFalse(code in self.get().text)

    def test_timezone(self):
        with patch.object(pref,"apply_timezone") as apply:
            self.assertEqual(self.post("options",{"timezone":"not/a/zone"}).status_code,400)
            self.assertEqual(self.post("options",{"timezone":"Europe/Brussels"}).status_code,204)
            apply.assert_called_once_with("Europe/Brussels")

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
