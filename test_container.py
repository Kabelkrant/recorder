from datetime import datetime
import errno
import json
import os
from pathlib import Path
import shutil
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import exports
import humax
import library as lib
import media
import monitor
import preferences as pref
import preview
import remnants
import server
import sidecar as sc
from test_hmt import example as hmt_example


class ContainerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        mounts = patch.multiple(lib, DATA=root / "data", CONFIG=root / "config")
        mounts.start()
        self.addCleanup(mounts.stop)
        video = patch.object(lib, "_converting", None)
        video.start()
        self.addCleanup(video.stop)
        lib.DATA.mkdir()
        lib.CONFIG.mkdir()
        env = patch.multiple(pref, OVERRIDES={}, LOCKS={})
        env.start()
        self.addCleanup(env.stop)
        watch = patch.object(server, "watch", monitor.Monitor())
        watch.start()
        self.addCleanup(watch.stop)
        lib.init()
        server.init_login()
        self.client = server.app.test_client()
        self.address = "http://192.168.1.20:8045"
        self.client.environ_base["REMOTE_ADDR"] = "192.168.1.25"
        self.assertEqual(self.login().status_code, 204)
        self.movie = lib.DATA / "2026-12-30/Film_20261230_2044.ts"
        self.movie.parent.mkdir(parents=True)
        self.movie.write_bytes(b"0123456789")
        self.movie.with_suffix(".nts").write_bytes(b"abc")
        self.mark_managed()
        lib.index()
        self.other = {Path("iets.ts"): (3, "Dec", "30", "20:45")}
        lib.put("options", {"cleanup": True})

    def mark_managed(self):
        meta = sc.new(self.movie, humax.recorded(self.movie))
        meta["local"][".nts"] = sc.stamp(self.movie.with_suffix(".nts"))
        meta["source"] = {"path": self.movie.name, "files": {
            ext: [stamp[0], "Dec", "30", "20:44"] for ext, stamp in meta["local"].items()}}
        sc.write(self.movie, meta)
        self.number = meta["id"]

    def post(self, path, body=None):
        return self.client.post("/api/" + path, base_url=self.address, json=body or {},
                                headers={"Origin": self.address, "X-Humax": "1"})

    def login(self):
        return self.post("login", {"code": (lib.CONFIG / "toegangscode.txt").read_text()})

    def get(self, path="/api", **kwargs):
        return self.client.get(path, base_url=self.address, **kwargs)

    def observe(self, day):
        lib.observe(self.other, self.other, True, day*86400)

    def test_program_metadata(self):
        path = self.movie.with_suffix(".hmt")
        endpoint = f"/api/items/{self.number}/info/program"
        self.assertEqual(self.get(endpoint).json["fields"], {})
        original = sc.read(self.movie)
        path.write_bytes(hmt_example())
        lib.downloaded(str(self.movie.relative_to(lib.DATA)), self.number)
        meta = sc.read(self.movie)
        self.assertEqual(meta["program"]["fields"]["title"], "Café <test>")
        self.assertEqual(meta["title"], "Film")
        self.assertEqual(self.get().json["items"][0]["title"], "Café <test>")
        self.assertEqual(meta["local"], original["local"])
        self.assertNotIn("program", self.get().json["items"][0])
        with patch.object(lib.hmt, "read") as read, patch.object(sc, "write") as write:
            lib.index()
            with patch.object(sc, "stamp", side_effect=AssertionError):
                self.assertEqual(self.get(endpoint).json["fields"], meta["program"]["fields"])
                item, = self.get().json["items"]
                self.assertEqual((item["channel"], item["duration"]), ("Test HD", 2271))
                self.assertNotIn("channelNumber", item)
            read.assert_not_called()
            write.assert_not_called()
        path.write_bytes(b"invalid")
        lib.index()
        self.assertEqual(self.get(endpoint).json["fields"], {})
        item, = self.get().json["items"]
        self.assertEqual(item["title"], "Film")
        self.assertNotIn("channel", item)
        self.assertNotIn("channelNumber", item)
        self.assertIsNone(item["duration"])
        path.unlink()
        path.symlink_to(self.movie)
        lib.index()
        self.assertNotIn("program", sc.read(self.movie))
        self.assertEqual(self.get(endpoint).json["fields"], {})
        self.assertEqual(self.get("/api/items/notfound/info/program").status_code, 404)
        self.post("logout")
        for kind in ("program", "media", "proxy"):
            self.assertEqual(self.get(f"/api/items/{self.number}/info/{kind}").status_code, 401)

    def test_list_title_fallback(self):
        data = hmt_example()
        data[0x43E] = 0
        path = self.movie.with_suffix(".hmt")
        path.write_bytes(data)
        lib.index()
        self.assertEqual(lib.overview()[0]["title"], "Testfilm")
        data[0x29A:0x29A+8] = b" " * 8
        path.write_bytes(data + b"\0")
        lib.index()
        self.assertEqual(lib.overview()[0]["title"], "Film")
        self.assertEqual(lib.overview()[0]["channel"], "Test HD")

    def test_scheduled_start_across_midnight(self):
        film = lib.DATA / "Nachtfilm_20261230_2358.ts"
        film.write_bytes(b"test")
        data = hmt_example()
        data[0x420:0x424] = (1798671660).to_bytes(4, "little")  # 00:01 in Amsterdam
        film.with_suffix(".hmt").write_bytes(data)
        (lib.DATA / "Nieuws_20261230_2359.ts").write_bytes(b"test")
        lib.index()
        with patch.object(sc, "read", side_effect=AssertionError), patch.object(lib.hmt, "read", side_effect=AssertionError):
            first, second, _ = self.get().json["items"]
        self.assertEqual(first["title"], "Café <test>")
        self.assertEqual(first["scheduledLocal"], "2026-12-31T00:01:00")
        self.assertEqual(first["recorded"], "2026-12-30T23:58:00")
        self.assertEqual(second["title"], "Nieuws")
        self.assertNotIn("scheduledLocal", second)
        with patch.dict(pref.OVERRIDES, timezone="UTC"):
            self.assertEqual(lib.overview()[1]["scheduledLocal"], "2026-12-30T23:01:00")
        data[0x420:0x424] = bytes(4)
        film.with_suffix(".hmt").write_bytes(data + b"\0")
        lib.index()
        news, film_item, _ = lib.overview()
        self.assertEqual(news["title"], "Nieuws")
        self.assertEqual(film_item["title"], "Café <test>")
        self.assertNotIn("scheduledLocal", film_item)
        self.assertEqual(film_item["recorded"], first["recorded"])

    def test_existing_media_analysis(self):
        api = f"/api/items/{self.number}/info/"
        self.assertEqual(self.get(api+"proxy").status_code, 404)
        sample = {"streams":[{"codec_type":"video","width":1920,"height":1080,
                              "avg_frame_rate":"0/0","r_frame_rate":"30000/1001"},
                             {"codec_type":"audio","tags":{"language":"nld","private":"hidden"}},
                             {"codec_type":"subtitle","codec_name":"dvb_subtitle"}]}
        def analyze(path, proxy):
            self.assertFalse(proxy)
            lib.change(self.number, "lock")
            return sample
        with patch.object(media,"inspect_file",side_effect=analyze) as probe:
            data = self.get(api+"media").json
            self.assertEqual(data["fields"]["video"]["fps"], 29.97)
            self.assertEqual(data["fields"]["audio"], [{"language":"nld"}])
            self.assertEqual(data["fields"]["subtitle"], [{"codec_name":"dvb_subtitle"}])
            self.assertEqual(data["name"], self.movie.name)
            self.assertTrue(sc.read(self.movie)["locked"])
            lib.index()
            self.assertEqual(self.get(api+"media").json, data)
            probe.assert_called_once()
        self.movie.write_bytes(b"andere opname")
        lib.index()
        with patch.object(media,"inspect_file",side_effect=ValueError):
            self.assertEqual(self.get(api+"media").json["fields"], {})
        def replaced(path, proxy):
            path.write_bytes(b"vervangen tijdens analyse")
            return sample
        with patch.object(media, "inspect_file", side_effect=replaced):
            self.assertEqual(self.get(api+"media").status_code, 404)

    def test_retention(self):
        self.observe(1)
        self.observe(7)
        self.assertTrue(self.movie.exists())
        self.observe(8)
        self.assertFalse(self.movie.exists())
        self.assertFalse(self.movie.with_suffix(".nts").exists())
        self.assertFalse(self.get().json["items"])

    def test_lock(self):
        self.assertEqual(self.post(f"items/{self.number}/lock").status_code, 204)
        self.observe(1)
        self.observe(9)
        lib.init()
        self.assertTrue(self.get().json["items"][0]["locked"])
        self.assertTrue(self.movie.exists())
        self.post(f"items/{self.number}/unlock")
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

    def test_move_and_rescan(self):
        self.post(f"items/{self.number}/lock")
        new = lib.DATA / "Verplaatst.ts"
        for ext in (".ts", ".nts", ".json"):
            self.movie.with_suffix(ext).rename(new.with_suffix(ext))
        with patch.object(humax, "connect") as ftp:
            lib.index()
            ftp.assert_not_called()
        item, = self.get().json["items"]
        self.assertEqual(item["id"], self.number)
        self.assertTrue(item["locked"] and item["managed"])
        with self.get(f"/media/{self.number}/original") as response:
            self.assertEqual(response.data, b"0123456789")
        new.unlink()
        lib.index()
        self.assertFalse(self.get().json["items"])

    def test_missing_and_broken_json(self):
        path = self.movie.with_suffix(".json")
        path.unlink()
        lib.index()
        self.assertIsNone(sc.read(self.movie)["source"])
        self.assertFalse((lib.CONFIG / "humax.sqlite").exists())
        self.assertFalse((lib.CONFIG / "proxies").exists())
        path.write_text("ongeldig")
        lib.index()
        self.observe(1)
        self.observe(9)
        self.assertTrue(self.movie.exists())
        self.assertEqual(path.read_text(), "ongeldig")

    def test_modified_companion_protected(self):
        self.observe(1)
        self.movie.with_suffix(".nts").write_bytes(b"eigen")
        self.observe(10)
        self.assertTrue(self.movie.exists())
        self.assertEqual(self.movie.with_suffix(".nts").read_bytes(), b"eigen")

    def test_duplicate_source_protected(self):
        copy = lib.DATA / "Kopie"
        shutil.copytree(self.movie.parent, copy)
        lib.index()
        self.observe(1)
        self.observe(9)
        self.assertTrue(self.movie.exists())
        self.assertTrue((copy / self.movie.name).exists())
        self.assertFalse(lib.overview())

    def test_lock_during_conversion(self):
        item = lib.claim()
        lib.change(self.number, "lock")
        lib.index()
        self.assertEqual(lib.overview()[0]["proxy"],"bezig")
        lib.finish(item)
        self.assertTrue(sc.read(self.movie)["locked"])
        self.assertEqual(sc.read(self.movie)["proxy"],"fout")

    def test_symlink_sidecars_protected(self):
        other = lib.CONFIG / "toegangscode.txt"
        self.movie.with_suffix(".mp4").symlink_to(other)
        self.assertTrue(media.process_next())
        self.assertEqual(self.get(f"/media/{self.number}/play").status_code,404)
        meta = self.movie.with_suffix(".json")
        meta.unlink()
        meta.symlink_to(other)
        lib.index()
        self.assertFalse(lib.overview())
        self.assertEqual(self.login().status_code,204)

    def test_unrelated_proxy_not_overwritten(self):
        target = self.movie.with_suffix(".mp4")
        target.write_bytes(b"eigen")
        with patch.object(media,"encode") as encoder:
            self.assertTrue(media.process_next())
            encoder.assert_not_called()
        self.assertEqual(target.read_bytes(), b"eigen")
        self.assertEqual(sc.read(self.movie)["proxy"],"fout")

    def test_layout_precedence(self):
        self.assertEqual(lib.options()["layout"], "YYYY-MM-DD")
        self.assertEqual(self.post("options",{"layout":"../"}).status_code,400)
        self.assertEqual(self.post("options",{"layout":"flat"}).status_code,204)
        pref.OVERRIDES, pref.LOCKS = pref.environment({"FOLDER_LAYOUT":"YYYY-MM"})
        self.assertEqual(self.get().json["options"]["layout"],"YYYY-MM")
        self.assertEqual(self.post("options",{"layout":"legacy"}).status_code,409)
        pref.OVERRIDES, pref.LOCKS = pref.environment({})
        self.assertEqual(lib.options()["layout"],"flat")

    def test_legacy_import_once(self):
        import sqlite3
        old = lib.DATA / "2026-12/30 Woensdag" / self.movie.name
        old.parent.mkdir(parents=True)
        self.movie.rename(old)
        sc.save(lib.DATA / ".humax.json", {old.stem: {"day":"2026-12-30",
                "files":{old.name:[10,"Dec","30","20:44"]}}})
        db = sqlite3.connect(lib.CONFIG / "humax.sqlite")
        db.executescript("""
            CREATE TABLE settings(key TEXT, value TEXT);
            INSERT INTO settings VALUES ('options','{"days":15}');
            CREATE TABLE events(id INTEGER PRIMARY KEY, at TEXT, kind TEXT, message TEXT);
            CREATE TABLE items(path TEXT, source TEXT, locked INTEGER);
        """)
        db.execute("INSERT INTO items VALUES (?,?,1)", (str(old.relative_to(lib.DATA)), old.stem))
        db.commit()
        db.close()
        (lib.CONFIG / "settings.json").unlink()
        lib.init()
        lib.index()
        self.assertEqual(lib.options()["days"],15)
        self.assertTrue(sc.read(old)["locked"])
        self.assertEqual(sc.read(old)["source"]["path"],old.name)
        old.with_suffix(".json").unlink()
        lib.init()
        lib.index()
        self.assertIsNone(sc.read(old)["source"])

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
        self.assertEqual(self.post("options", {"automatic":False, "cleanup":False}).status_code, 204)
        self.assertEqual(lib.options()["encoder"], "auto")
        self.assertEqual(self.post("video", {"encoder":"qsv"}).status_code, 400)
        self.assertEqual(self.post("video", {"encoder":"cpu"}).status_code, 204)
        self.assertFalse(lib.options()["automatic"])

    def test_video_test_without_tuner(self):
        with patch.object(media,"qsv_available",return_value=False), \
             patch.object(media,"encode") as encode, patch.object(humax,"connect") as ftp:
            media.test_video()
            ftp.assert_not_called()
            self.assertEqual(encode.call_count, 1)
            self.assertEqual(encode.call_args.args[-1], "cpu")

    def test_video_preferences(self):
        opts = {"audio":"standard","speed":2,"intel":"vaapi","encoder":"required"}
        self.assertEqual(self.post("video",opts).status_code,204)
        self.assertEqual(self.post("options",{"days":14}).status_code,204)
        lib.init()
        self.assertTrue(opts.items() <= self.get().json["options"].items())
        pref.OVERRIDES,pref.LOCKS = pref.environment({"PROXY_SPEED":"0"})
        self.assertEqual(lib.options()["speed"],0)
        self.assertEqual(self.post("video",{"speed":1,"intel":"qsv"}).status_code,409)
        self.assertEqual(self.post("video",{"audio":"auto"}).status_code,204)
        pref.OVERRIDES,pref.LOCKS = pref.environment({})
        self.assertEqual(lib.options()["speed"],2)
        for value in (True,3,5,-1,"1",None):
            self.assertEqual(self.post("video",{"speed":value}).status_code,400)

    def test_benchmark_excludes_conversion(self):
        import threading
        entered, release = threading.Event(), threading.Event()
        def measure():
            entered.set()
            release.wait(5)
            return {"rows":[]}
        with server.video_guard:
            self.assertEqual(self.post("start/benchmark").status_code,409)
        with patch.object(media,"benchmark",side_effect=measure):
            try:
                self.assertEqual(self.post("start/benchmark").status_code,202)
                self.assertTrue(entered.wait(2))
                self.assertTrue(server.video_guard.locked())
                self.assertEqual(self.post("start/scan").status_code,409)
            finally:
                release.set()
                self.assertTrue(server.busy.acquire(timeout=5))
                server.busy.release()
        self.assertFalse(server.video_guard.locked())
        self.assertEqual(self.get().json["benchmark"],{"rows":[]})

    def old_movie(self, name):
        folder = self.movie.parent / name
        folder.mkdir()
        proxy = folder / "proxy.mp4"
        proxy.write_bytes(remnants.UNFINISHED+b"partial")
        os.utime(proxy,(100,100))
        return proxy

    def test_review_only_removes_confirmed_unchanged_files(self):
        one = self.old_movie(".recorder-1234ab_c")
        two = self.old_movie(".recorder-22222222")
        scannable = self.post("remnants").json
        self.assertEqual(len(scannable["files"]),2)
        self.assertTrue(one.is_file())
        self.assertEqual(self.post("remnants",{"confirm":"wrong"}).status_code,409)
        self.assertEqual(self.post("remnants",{"path":str(one)}).status_code,400)
        two.write_bytes(remnants.UNFINISHED+b"changed")
        os.utime(two,(100,100))
        three = self.old_movie(".recorder-33333333")
        approved = {"confirm":scannable["review"]}
        result = self.post("remnants",approved).json
        self.assertEqual((result["removed"],result["skipped"]),(1,1))
        self.assertFalse(one.parent.exists())
        self.assertTrue(two.exists() and three.exists() and self.movie.exists())
        self.assertEqual(self.post("remnants",approved).status_code,409)
        approved = {"confirm":self.post("remnants").json["review"]}
        with patch.object(server.time,"monotonic",return_value=server.time.monotonic()+301):
            self.assertEqual(self.post("remnants",approved).status_code,409)
        self.post("logout")
        self.assertEqual(self.post("remnants").status_code,401)

    def test_remnants_exclusions(self):
        real = self.old_movie(".recorder-00000000")
        self.old_movie(".recorder-video-00000001")
        extra = self.old_movie(".recorder-00000002")
        (extra.parent/"keep").touch()
        fresh = self.old_movie(".recorder-00000003")
        os.utime(fresh,None)
        complete = self.old_movie(".recorder-00000004")
        complete.write_bytes(remnants.UNFINISHED[:32]+b"moov"+b"x"*100)
        os.utime(complete,(100,100))
        link = self.old_movie(".recorder-00000005")
        link.unlink()
        link.symlink_to(real)
        (self.movie.parent/".recorder-00000006").symlink_to(real.parent,target_is_directory=True)
        hard = self.old_movie(".recorder-00000007")
        (self.movie.parent/"other.mp4").hardlink_to(hard)
        with sc.locked(real.parent):
            self.assertFalse(self.post("remnants").json["files"])
        with patch.object(os,"geteuid",return_value=os.geteuid()+1):
            self.assertFalse(self.post("remnants").json["files"])
        with server.busy:
            self.assertEqual(self.post("remnants").status_code,409)
        review = self.post("remnants").json
        self.assertEqual(len(review["files"]),1)
        with humax.sync_lock(lib.DATA):
            self.assertEqual(self.post("remnants",{"confirm":review["review"]}).status_code,409)
        self.assertTrue(real.is_file())

    def test_compose_documentation(self):
        project = Path(__file__).parent
        readme = (project / "README.md").read_text()
        base, devices = re.findall(r"```yaml\n(.*?)```", readme, re.S)
        self.assertEqual(base, (project / "docker-compose.yml").read_text())
        self.assertEqual(base + "\n" + devices, (project / "docker-compose.qsv.yml").read_text())
        self.assertIn("image: ghcr.io/kabelkrant/recorder:latest\n", base)
        self.assertIn("    network_mode: host\n", base)
        self.assertNotIn("SYNC_INTERVAL_MINUTES", base)
        self.assertIn('      WEB_BIND: "192.168.1.20"', base)
        self.assertNotIn("ports:", base)
        self.assertNotIn("FTP_ACTIVE_IP", base)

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
        row = lib.claim()
        self.addCleanup(lib.finish, row)
        def fake_encode(inputs, target, route, **kwargs):
            if route != "cpu":
                raise subprocess.CalledProcessError(1, "ffmpeg")
            target.write_bytes(b"mp4")
            return 10
        for mode, available, calls in (("cpu",True,["cpu"]),("auto",False,["cpu"]),
                                       ("auto",True,["qsv","vaapi","hybrid","cpu"])):
            lib.put("encoder", mode)
            with patch.object(media, "qsv_available", return_value=available), \
                 patch.object(media, "probe", return_value={"width":960,"poster_width":640,"decoder":"h264_qsv","fields":"tt"}), \
                 patch.object(media, "encode", side_effect=fake_encode) as encode, \
                 patch.object(media, "thumbnail"), patch.object(lib, "publish_poster"), patch.object(lib, "finish"):
                media.convert(row)
                self.assertEqual([call.args[-1] for call in encode.call_args_list], calls)

    def test_require_acceleration(self):
        self.assertEqual(self.post("video", {"encoder":"required"}).status_code, 204)
        lib.init()
        self.assertEqual(self.get().json["options"]["encoder"], "required")
        for available in (False, True):
            with patch.object(media, "qsv_available", return_value=available), \
                 patch.object(media, "probe", return_value={"width":960,"poster_width":640,"decoder":"h264_qsv","fields":"tt"}), \
                 patch.object(media, "thumbnail", side_effect=ValueError), \
                 patch.object(media, "encode", side_effect=subprocess.CalledProcessError(1,"ffmpeg")) as encode:
                self.assertTrue(media.process_next())
                self.assertEqual([c.args[2] for c in encode.call_args_list], ["qsv","vaapi"] if available else [])
                self.assertEqual(sc.read(self.movie)["proxy"], "fout")
                self.assertIn("geen CPU-terugval", lib.events()[0]["message"])
                self.assertFalse(self.movie.with_suffix(".mp4").exists())
                self.assertIsNone(self.get().json["conversion"])
                lib.change(self.number, "retry")
        self.assertEqual(self.post("video", {"encoder":"cpu"}).status_code, 204)
        pref.OVERRIDES, pref.LOCKS = pref.environment({"QUICK_SYNC":"required"})
        self.assertEqual(self.get().json["options"]["encoder"], "required")
        self.assertEqual(self.post("video", {"encoder":"auto"}).status_code, 409)

    def test_hw_retry_and_live_progress(self):
        lib.put("encoder", "required")
        def encode(inputs, target, route, *, info, progress, **kwargs):
            self.assertTrue(kwargs["preview"])
            self.assertIsNone(progress.preview)
            if route == "qsv":
                target.write_bytes(b"partial")
                stream = progress.preview = preview.Preview(target.parent, target.name)
                stream.video.write_bytes(b"partial")
                stream.index.write_bytes(b"partial")
                raise ValueError()
            self.assertEqual(route, "vaapi")
            self.assertFalse(target.exists())
            self.assertFalse((target.parent/"stream.m3u8").exists())
            progress.report({"out_time_us":"50000000","speed":" 2.45x"})
            with patch.object(sc, "save") as save:
                job = self.get().json["conversion"]
                save.assert_not_called()
            self.assertEqual((job["id"],job["speed"],job["percent"]), (self.number,2.45,25))
            self.assertEqual(job["route"],"Intel VAAPI")
            target.write_bytes(b"mp4")
            return 200
        info = {"width":960,"poster_width":640,"decoder":"h264_qsv","fields":"tt","duration":200}
        with patch.object(media, "qsv_available", return_value=True), \
             patch.object(media, "probe", return_value=info), \
             patch.object(media, "thumbnail", side_effect=lambda src,dst,**kw: dst.write_bytes(b"jpg")) as thumb, \
             patch.object(media, "encode", side_effect=encode):
            self.assertTrue(media.process_next())
            self.assertEqual(thumb.call_args.kwargs["width"], 640)
        lib.index()
        self.assertEqual(lib.overview()[0]["pipeline"], "vaapi")
        self.assertEqual(sc.read(self.movie)["proxy"], "klaar")
        self.assertIn("540p gereed", lib.events()[0]["message"])
        self.assertIn("gemiddeld", lib.events()[0]["message"])
        self.assertIsNone(media.progress())

    def test_interrupted_video_workspace(self):
        old = self.movie.parent / ".recorder-video-1234ab_c"
        old.mkdir()
        (old / "proxy.mp4").write_bytes(b"partial")
        for name in ("stream.mp4", "stream.m3u8", "stream.m3u8.tmp"):
            (old / name).write_bytes(b"partial")
        foreign = self.movie.parent / ".recorder-video-abcd1234"
        foreign.mkdir()
        (foreign / "preview.jpg").symlink_to(self.movie)
        legacy = self.movie.parent / ".recorder-12345678"
        legacy.mkdir()
        (legacy / "proxy.mp4").touch()
        with sc.video_workspace(self.movie.parent) as active:
            (active / "proxy.mp4").touch()
            lib.index()
            self.assertTrue(old.exists())
            lib.index(startup=True)
            self.assertTrue((active / "proxy.mp4").exists())
        self.assertFalse(old.exists())
        self.assertTrue((foreign / "preview.jpg").is_symlink())
        self.assertTrue((legacy / "proxy.mp4").exists())
        self.assertTrue(self.movie.exists())

    def test_preview_access_and_persistent_playlist(self):
        job = media.Progress(self.number, 100)
        with patch.object(media, "_progress", job), sc.video_workspace(lib.DATA) as work:
            stream = job.preview = preview.Preview(work)
            path = f"/media/{self.number}/preview/{stream.key}/"
            stream.video.write_bytes(b"initfirstlastunfinished")
            stream.index.write_text('#EXTM3U\n#EXT-X-MAP:URI="stream.mp4",BYTERANGE="4@0"\n'
                                    '#EXTINF:2.000000,\n#EXT-X-BYTERANGE:5@4\nstream.mp4\n')
            job.report({"out_time_us":"3200000"})
            self.assertNotIn("preview", media.progress())
            self.assertEqual(self.get(path+"index.m3u8").status_code, 404)
            with stream.index.open("a") as out:
                out.write('#EXTINF:2.000000,\n#EXT-X-BYTERANGE:4@9\nstream.mp4\n')
            job.report({"out_time_us":"5500000"})
            with patch.object(Path, "lstat", side_effect=AssertionError):
                result = self.get("/api/progress").json["conversion"]
                self.assertEqual((result["preview"],result["available"],result["seconds"]), (stream.key,4,5))
            with self.get(path+"index.m3u8") as res:
                self.assertIn(b"#EXT-X-PLAYLIST-TYPE:EVENT", res.data)
                self.assertIn(b"1.m4s", res.data)
                self.assertNotIn(b"stream.mp4", res.data)
                self.assertNotIn(b"ENDLIST", res.data)
                self.assertIn("no-store", res.headers["Cache-Control"])
            for name,expected in [("init.mp4",b"init"),("0.m4s",b"first"),("1.m4s",b"last")]:
                with self.get(path+name) as res:
                    self.assertEqual(res.data,expected)
            with self.get(path+"1.m4s", headers={"Range":"bytes=1-2"}) as res:
                self.assertEqual((res.status_code,res.data),(206,b"as"))
            for name in ("2.m4s","stream.mp4","proxy.mp4","stream.m3u8","../init.mp4"):
                self.assertEqual(self.get(path+name).status_code,404)
            for wrong in (self.number,stream.key):
                self.assertEqual(self.get(path.replace(wrong,"other")+"init.mp4").status_code,404)
            self.assertEqual(self.get(f"/media/{self.number}/proxy").status_code,404)
            self.post("logout")
            for name in ("index.m3u8","init.mp4","0.m4s"):
                self.assertEqual(self.get(path+name).status_code,401)
            self.login()
            with self.assertRaises(ValueError):
                stream.update(final=True)
            stream.video.write_bytes(b"initfirstlast")
            with stream.index.open("a") as out:
                out.write("#EXT-X-ENDLIST\n")
            stream.update(final=True)
            thumb = work/"preview.jpg"
            thumb.write_bytes(b"jpg")
            lib.finish(lib.claim(), {".mp4":stream.video,".jpg":thumb},"CPU",4,
                       hls={"key":stream.key,"index":stream.playlist.index})
            with self.get(path+"1.m4s") as res:
                self.assertEqual(res.data,b"last")
        lib.index(startup=True)
        item, = self.get().json["items"]
        self.assertEqual(item["hls"],stream.key)
        self.assertNotIn("index",item)
        lib.change(self.number,"lock")
        with self.get(path+"index.m3u8") as res:
            self.assertIn(b"#EXT-X-ENDLIST",res.data)
        with self.get(path+"0.m4s") as res:
            self.assertEqual(res.data,b"first")
        self.assertEqual(self.get(path+"2.m4s").status_code,404)
        self.movie.with_suffix(".mp4").write_bytes(b"changed")
        self.assertEqual(self.get(path+"0.m4s").status_code,404)

    def test_preview_invalid_ranges_and_encoder_retry(self):
        job = media.Progress(self.number, None)
        with patch.object(media, "_progress", job), sc.video_workspace(lib.DATA) as work:
            stream = job.preview = preview.Preview(work)
            stream.video.write_bytes(b"initfirstlast")
            header = '#EXT-X-MAP:URI="stream.mp4",BYTERANGE="4@0"\n'
            first = '#EXTINF:2,\n#EXT-X-BYTERANGE:5@4\nstream.mp4\n'
            for span in ("5@9","4@7","1@20","0@9"):
                stream.index.write_text(header+first+f"#EXTINF:2,\n#EXT-X-BYTERANGE:{span}\nstream.mp4\n")
                stream.update()
                self.assertIsNone(stream.playlist)
            stream.index.write_text(header+first+'#EXTINF:2,\n#EXT-X-BYTERANGE:4@9\nstream.mp4\n')
            stream.update()
            self.assertEqual(job.snapshot()["available"],4)
            self.assertIsNone(job.snapshot()["duration"])
            path = f"/media/{self.number}/preview/{stream.key}/"
            stream.video.unlink()
            stream.video.symlink_to(self.movie)
            self.assertEqual(self.get(path+"0.m4s").status_code,404)
            job.start("Intel VAAPI")
            self.assertNotIn("preview",job.snapshot())
            self.assertEqual(self.get(path+"index.m3u8").status_code,404)

    def test_ranges(self):
        response = self.get(f"/media/{self.number}/original", headers={"Range":"bytes=2-4"})
        with response:
            self.assertEqual(response.status_code, 206)
            self.assertEqual(response.data, b"234")
            self.assertIn("attachment", response.headers["Content-Disposition"])

    def test_on_demand_download_sharing_and_cancel(self):
        path = f"/media/{self.number}/proxy"
        with sc.video_workspace(lib.DATA) as work:
            src, thumb = work/"proxy.mp4", work/"preview.jpg"
            src.write_bytes(b"initfirstlast")
            thumb.write_bytes(b"jpg")
            lib.finish(lib.claim(), {".mp4":src,".jpg":thumb},"CPU",4,
                       hls={"key":"a"*24,"index":"4,5,4"})
        output = b"ordinary mp4"*5000

        def copy(source, stamp, target):
            self.assertEqual(source,self.movie.with_suffix(".mp4"))
            self.assertEqual(stamp[0],13)
            target.write(output)
            target.flush()

        with patch.object(exports,"remux",side_effect=copy) as remux:
            self.assertEqual(self.client.head(path,base_url=self.address).status_code,200)
            with self.get(path.replace("/proxy","/play")) as fallback:
                self.assertEqual(fallback.data,b"initfirstlast")
            remux.assert_not_called()
            with self.get(path) as first:
                self.assertEqual(first.content_length,len(output))
                self.assertIn("attachment",first.headers["Content-Disposition"])
                with self.get(path,headers={"Range":"bytes=11-22"}) as second:
                    self.assertEqual(self.get(path).status_code,503)
                    self.assertEqual((second.status_code,second.data),(206,output[11:23]))
                remux.assert_called_once()
                self.assertTrue(exports._jobs)
                self.assertTrue(output.startswith(next(iter(first.response))))
                # De eerste kijker breekt de download hier af.
            self.assertFalse(exports._jobs)
            with self.get(path,headers={"Range":"bytes=999999-"}) as invalid:
                self.assertEqual(invalid.status_code,416)
            self.assertFalse(exports._jobs)
        with patch.object(exports,"remux",side_effect=OSError(errno.ENOSPC,"full")):
            self.assertEqual(self.get(path).status_code,507)
        self.assertFalse(exports._jobs)
        self.assertEqual(self.movie.with_suffix(".mp4").read_bytes(),b"initfirstlast")
        self.assertEqual(self.get().json["items"][0]["proxy"],"klaar")

    def test_classic_mp4_needs_no_export(self):
        with sc.video_workspace(lib.DATA) as work:
            src, thumb = work/"proxy.mp4", work/"preview.jpg"
            src.write_bytes(b"classic")
            thumb.write_bytes(b"jpg")
            lib.finish(lib.claim(), {".mp4":src,".jpg":thumb},"CPU",4)
        lib.index(startup=True)
        self.assertNotIn("hls", self.get().json["items"][0])
        with patch.object(exports,"open_mp4",side_effect=AssertionError):
            for kind in ("play","proxy"):
                with self.get(f"/media/{self.number}/{kind}") as response:
                    self.assertEqual(response.data,b"classic")

    def test_long_hls_sidecar(self):
        # Zes uur aan fragmenten: ook een index boven 64 KiB moet leesbaar blijven.
        index = "1024" + ",210123"*10800 + ",2000:125000"
        size = 1024 + 10800*210123 + 2000
        meta = sc.read(self.movie)
        meta["local"][".mp4"] = [size,1]
        meta["hls"] = {"key":"a"*24,"index":index,"stamp":[size,1]}
        sc.write(self.movie,meta)
        saved = sc.read(self.movie)
        self.assertEqual(sc.hls_key(saved),"a"*24)
        listing = preview.restore(saved["hls"]["index"],size)
        self.assertEqual(listing.seconds,21600.125)
        self.assertEqual(listing.ranges["10800.m4s"],(size-2000,2000))
        with self.assertRaises(ValueError):
            preview.restore(index,size-1)
        with self.assertRaises(ValueError):
            preview.restore("1024,123:0",1147)
        meta["local"][".mp4"][1] = 2
        sc.write(self.movie,meta)
        self.assertNotIn("hls",sc.read(self.movie))

    def test_idle_without_disk_access(self):
        # Laat de videowachtrij leeglopen en simuleer een geconfigureerde tuner.
        lib.finish(lib.claim())
        lib.put("options", {"host":"192.168.1.50", "automatic":False})
        (lib.CONFIG / "ftp.json").touch()
        lib.init()
        lib.log("In rust", "Systeem")
        with patch.object(lib, "index") as scan, patch.object(sc, "locked") as lock, \
             patch.object(lib, "load") as load, patch.object(shutil, "disk_usage") as usage, \
             patch.object(Path, "is_file") as check:
            for video in (False, True):
                with patch.object(server.video_wakeup if video else server.time, "wait" if video else "sleep",
                                  side_effect=[None]*8+[StopIteration]), \
                     patch.object(server.time, "monotonic", side_effect=range(0, 1000, 10)):
                    with self.assertRaises(StopIteration):
                        server.loop(video)
            for _ in range(3):
                data = self.get().json
                self.assertTrue(data["configured"])
                self.assertGreater(data["free"], 0)
                self.assertEqual(self.get("/api/events").json[0]["message"], "In rust")
                self.assertEqual(self.get("/api/progress").json, {"download":None, "conversion":None})
            for call in (scan, lock, load, usage, check):
                call.assert_not_called()

    def test_progress_from_memory(self):
        job = {"id":"a"*32,"title":"Test","recorded":"2026-12-30T12:00:00",
               "size":50000000,"total":50000000,"ms":2000,"received":20000000}
        conversion = media.Progress(self.number, 100)
        conversion.report({"out_time_us":"20000000","speed":"2x"})
        with patch.object(server, "download", None), patch.object(media, "_progress", conversion), \
             patch.object(lib, "overview") as overview, patch.object(lib, "log") as log, \
             patch.object(sc, "read") as read, patch.object(sc, "save") as save, \
             patch.object(shutil, "disk_usage") as usage:
            server.worker_line(lib.DOWNLOADING + json.dumps(job))
            for _ in range(3):
                data = self.get("/api/progress").json
                self.assertEqual(data["download"]["speed"], 10000000)
                self.assertEqual(data["conversion"]["duration"], 100)
                self.assertEqual(data["conversion"]["percent"], 20)
            for line in ("null", "{}", "bad", json.dumps({**job,"total":1}), json.dumps({**job,"id":5})):
                server.worker_line(lib.DOWNLOADING + line)
                self.assertIsNone(self.get("/api/progress").json["download"])
            for call in (overview, log, read, save, usage):
                call.assert_not_called()
        self.post("logout")
        self.assertEqual(self.get("/api/progress").status_code, 401)

    def test_scan_after_sync(self):
        for code, kind in enumerate(server.SYNC_TASKS):
            with self.subTest(kind=kind), patch.object(subprocess, "Popen") as process, \
                 patch.object(server.watch, "check", return_value={"Test.ts":{}}), \
                 patch.object(lib, "index", wraps=lib.index) as scan:
                proc = process.return_value
                proc.stdout = [lib.DOWNLOADING + json.dumps({
                    "id":"a"*32,"title":"Test","recorded":"2026-12-30T12:00:00",
                    "size":500,"total":500,"ms":0,"received":0})]
                proc.returncode = code
                self.assertTrue(server.busy.acquire(False))
                server.execute(kind)
                scan.assert_called_once_with()
                self.assertFalse(server.busy.locked())
                self.assertIsNone(self.get("/api/progress").json["download"])

    def test_stop_requires_login_and_running_sync(self):
        self.assertEqual(self.post("stop").status_code, 409)
        with patch.object(server, "activity", "Diagnose"):
            self.assertFalse(self.get().json["can_stop"])
            self.assertEqual(self.post("stop").status_code, 409)
        self.assertEqual(self.client.post("/api/stop", base_url=self.address, json={}).status_code, 403)
        self.post("logout")
        self.assertEqual(self.post("stop").status_code, 401)
        self.assertEqual(self.post("pause").status_code, 401)
        self.assertEqual(self.post("resume").status_code, 401)

    def test_stop_before_worker_starts(self):
        for task in server.SYNC_TASKS:
            with patch.object(server, "activity", task), patch.object(subprocess, "Popen") as process:
                self.assertTrue(server.busy.acquire(False))
                self.assertTrue(self.get().json["can_stop"])
                self.assertEqual(self.post("stop").status_code, 202)
                self.assertTrue(self.get().json["stopping"])
                self.assertEqual(self.post("stop").status_code, 202)
                server.execute(task)
                process.assert_not_called()
                self.assertFalse(server.busy.locked())
                self.assertFalse(lib.events())

    def test_stop_during_download_and_recover_after_kill(self):
        # Echte worker en signalen, met een gesimuleerde FTP-overdracht die
        # na het eerste blok wacht. Het eerder opgeslagen origineel blijft intact.
        code = """
import contextlib, io, json, runpy, signal, sys
from datetime import datetime
from pathlib import Path
import humax, library as lib
from test_humax import Fake
lib.DATA, lib.CONFIG = map(Path, sys.argv[1:])
ftp = Fake()
def transfer(cmd, callback, size):
    callback(b'ab')
    print('Blok ontvangen')
    signal.pause()
ftp.retrbinary = transfer
humax.connect = lambda _: contextlib.nullcontext(ftp)
path, = ftp.files
group = {"files":{str(path):ftp.files[path]}, "description":lib.sc.describe(path, datetime.now())}
sys.stdin = io.StringIO(json.dumps({"queue":{str(path):group}, "next":None}))
runpy.run_module('worker', run_name='__main__')
"""
        for hard in (False, True):
            task = server.SYNC_TASKS[0]
            with subprocess.Popen([sys.executable, "-u", "-c", code,
                                   str(lib.DATA), str(lib.CONFIG)], stdout=subprocess.PIPE,
                                  text=True) as proc, patch.object(server, "activity", task), \
                 patch.object(server, "sync_process", proc):
                try:
                    self.assertTrue(any(line.strip() == "Blok ontvangen" for line in proc.stdout))
                    part, = lib.DATA.rglob("*.humax-part")
                    lib.index()
                    self.assertTrue(part.exists())
                    if hard:
                        proc.kill()
                    else:
                        self.assertEqual(self.post("stop").status_code, 202)
                    proc.wait(timeout=5)
                    self.assertEqual(proc.returncode, -9 if hard else 2)
                    self.assertEqual(part.exists(), hard)
                    lib.index()
                    self.assertFalse(part.exists())
                    self.assertEqual(self.movie.read_bytes(), b"0123456789")
                    self.assertFalse(list(lib.DATA.rglob("Film.ts")))
                finally:
                    if proc.poll() is None:
                        proc.kill()

    def test_cleanup_only_recorder_parts(self):
        folder = self.movie.parent
        part = folder / ".recorder-abc12_34.humax-part"
        part.write_bytes(b"unfinished")
        keep = [folder / "eigendom.humax-part", folder / ".recorder-other.humax-part",
                folder / ".recorder-12345678.humax-part.bak", lib.CONFIG / part.name,
                lib.DATA / "@eaDir" / part.name, lib.DATA / ".hidden" / part.name]
        for path in keep:
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"keep")
        (lib.DATA / "link").symlink_to(lib.CONFIG, target_is_directory=True)
        symlink = folder / ".recorder-11111111.humax-part"
        symlink.symlink_to(self.movie)
        hardlink = folder / ".recorder-22222222.humax-part"
        hardlink.hardlink_to(self.movie)
        lib.index()
        self.assertFalse(part.exists())
        self.assertTrue(symlink.is_symlink() and hardlink.exists())
        self.assertTrue(all(path.read_bytes() == b"keep" for path in keep))
        self.assertEqual(self.movie.read_bytes(), b"0123456789")
        self.assertIn("Onvoltooide download opgeruimd", lib.events()[0]["message"])
        part.touch()
        with patch.object(lib.os, "geteuid", return_value=part.stat().st_uid+1):
            lib.index()
        self.assertTrue(part.exists())

    def test_worker_updates_one_recording(self):
        import json
        path = str(self.movie.relative_to(lib.DATA))
        with patch.object(lib, "index") as scan, patch.object(server.video_wakeup, "set") as wake:
            for args in (["../x.ts", self.number], [path, "other"], [path], ["x.ts", self.number]):
                server.worker_line(lib.DOWNLOADED + json.dumps(args))
            wake.assert_not_called()
            server.worker_line(lib.DOWNLOADED + json.dumps([path, self.number]))
            wake.assert_called_once_with()
            scan.assert_not_called()
        self.assertEqual(len(lib.overview()), 1)
        self.assertNotIn(lib.DOWNLOADED, str(lib.events()))

    def test_preview_before_transcoding(self):
        item = lib.claim()
        def thumbnail(source, target):
            self.assertEqual(source, self.movie)
            target.write_bytes(b"preview")
        def encode(inputs, target, route, **kwargs):
            lib.index()  # De eindscan mag de lopende conversie niet opnieuw inplannen.
            self.assertIsNone(lib.claim())
            view, = self.get().json["items"]
            self.assertEqual(view["proxy"], "bezig")
            self.assertTrue(view["poster"])
            with self.get(f"/media/{self.number}/poster") as response:
                self.assertEqual(response.data, b"preview")
            self.assertEqual(self.get(f"/media/{self.number}/play").status_code, 404)
            self.assertEqual(self.get(f"/media/{self.number}/proxy").status_code, 404)
            lib.change(self.number, "lock")
            target.write_bytes(b"proxy")
            return 60
        with patch.object(media, "thumbnail", side_effect=thumbnail), patch.object(media, "encode", side_effect=encode):
            media.convert(item)
        self.assertTrue(sc.read(self.movie)["locked"])
        self.assertEqual(sc.read(self.movie)["proxy"], "klaar")
        self.assertIsNone(lib.claim())

    def test_preview_fallback_from_mp4(self):
        def thumbnail(source, target, duration=None):
            if source == self.movie:
                raise ValueError("Geen tijdindex")
            self.assertEqual(duration, 12)
            target.write_bytes(b"jpg")
        def encode(inputs, target, route, **kwargs):
            target.write_bytes(b"proxy")
            return 12
        with patch.object(media, "thumbnail", side_effect=thumbnail) as preview, \
             patch.object(media, "encode", side_effect=encode):
            media.convert(lib.claim())
        self.assertEqual(preview.call_count, 2)
        self.assertTrue(lib.overview()[0]["poster"])
        self.assertEqual(sc.read(self.movie)["proxy"], "klaar")

    def test_changed_source_during_conversion(self):
        item = lib.claim()
        thumb = lib.DATA / "preview.jpg"
        thumb.write_bytes(b"poster")
        lib.publish_poster(item, thumb)
        new = lib.DATA / "replacement"
        new.write_bytes(b"nieuwe versie")
        meta = sc.read(self.movie)
        source = Path(meta["source"]["path"])
        expected = {source: (new.stat().st_size, "Dec", "31", "20:00")}
        humax.publish(lib.DATA, self.movie, source, source, expected,
                      new, sc.stamp(self.movie), self.number, datetime.now())
        lib.downloaded(str(self.movie.relative_to(lib.DATA)), self.number)
        self.assertFalse(lib.overview()[0]["poster"])
        self.assertEqual(self.get(f"/media/{self.number}/poster").status_code, 404)
        self.assertFalse(lib.finish(item, {".mp4":lib.DATA/"old.mp4"}, "CPU", 90))
        self.assertFalse(self.movie.with_suffix(".mp4").exists())
        self.assertEqual(lib.overview()[0]["proxy"], "wachtrij")

    def test_manual_refresh_local_only(self):
        (lib.DATA / "Nieuw.ts").write_bytes(b"test")
        self.assertEqual(len(self.get().json["items"]), 1)
        with patch.object(humax, "connect") as ftp, patch.object(subprocess, "Popen") as worker:
            self.assertTrue(server.busy.acquire(False))
            server.execute("Bibliotheek scannen")
            ftp.assert_not_called()
            worker.assert_not_called()
        self.assertEqual(len(self.get().json["items"]), 2)

    def test_removed_during_conversion_does_not_scan(self):
        def removed(item):
            thumb = lib.DATA / "preview.jpg"
            thumb.write_bytes(b"preview")
            lib.publish_poster(item, thumb)
            self.movie.unlink()
            raise FileNotFoundError()
        with patch.object(media, "convert", side_effect=removed), patch.object(lib, "index") as scan:
            self.assertTrue(media.process_next())
            self.assertFalse(media.process_next())
            scan.assert_not_called()
        self.assertFalse(lib.overview())

    def test_schedule(self):
        self.assertEqual(self.post("options", {"host":"192.168.1.50", "pin":str(secrets.randbelow(10000)).zfill(4)}).status_code, 204)
        self.assertTrue(lib.options()["automatic"])
        self.assertTrue(lib.options()["growing"])
        self.assertEqual(lib.options()["interval"], 3)
        self.assertEqual(lib.options()["stableChecks"], 2)
        self.assertEqual(lib.options()["connectTimeout"], 5)
        with patch.object(server.time, "monotonic", return_value=100), \
             patch.object(humax, "connect", side_effect=ConnectionRefusedError):
            server.check_tuner()
            self.assertEqual(self.get().json["tuner"]["next"], 180)
        with patch.object(server, "launch", return_value=True) as launch:
            server.schedule(279)
            launch.assert_not_called()
            server.schedule(280)
            launch.assert_called_once_with(server.SYNC_TASKS[1])
            self.assertEqual(self.post("pause").status_code, 204)
            lib.init()
            self.assertTrue(self.get().json["tuner"]["paused"])
            self.assertIsNone(self.get().json["tuner"]["next"])
            self.assertEqual(self.post("start/sync").status_code, 409)
            server.schedule(600)
            launch.assert_called_once()
            self.assertEqual(self.post("resume").status_code, 204)
            server.schedule(601)
            self.assertEqual(launch.call_count, 2)
            self.assertEqual(self.post("options", {"automatic":False}).status_code, 204)
            server.schedule(800)
            self.assertEqual(launch.call_count, 2)
            self.assertEqual(self.post("start/sync").status_code, 202)
            self.assertEqual(launch.call_args.args, (server.SYNC_TASKS[0],))
        for bad in ({"windows":[]}, {"automatic":1}, {"growing":1}, {"interval":0}, {"stableChecks":1}, {"connectTimeout":61}):
            self.assertEqual(self.post("options",bad).status_code,400)

    def test_manual_sync_after_pause(self):
        opts = {"host":"192.168.1.50", "pin":str(secrets.randbelow(10000)).zfill(4)}
        self.assertEqual(self.post("options",opts).status_code,204)
        self.assertEqual(self.post("pause").status_code,204)
        self.assertEqual(self.post("options",{"automatic":False}).status_code,204)
        self.assertFalse(lib.get("paused"))
        self.assertEqual(self.post("options",{"automatic":True}).status_code,204)
        self.assertFalse(self.get().json["tuner"]["paused"])
        self.assertEqual(self.post("pause").status_code,204)
        pref.OVERRIDES, pref.LOCKS = pref.environment({"AUTO_SYNC":"false"})
        self.assertFalse(self.get().json["tuner"]["paused"])
        self.assertEqual(self.post("pause").status_code,409)
        with patch.object(humax,"connect"), patch.object(humax,"scan",return_value=self.other) as scan:
            self.assertEqual(self.post("start/sync").status_code,202)
            self.assertTrue(server.busy.acquire(timeout=3))
            server.busy.release()
            scan.assert_called_once()
            self.assertEqual(len(self.get().json["tuner"]["pending"]),1)

    def test_explicit_old_schedule_requires_opt_in(self):
        for windows in ([], [["01:00","02:00"]]):
            lib.put("options", {"windows":windows,"minutes":30})
            self.assertFalse(lib.options()["automatic"])
            self.assertEqual(self.post("options", {"automatic":True}).status_code,204)
            self.assertTrue(lib.options()["automatic"])
            self.assertNotIn("windows",lib.get("options"))
        pref.OVERRIDES, pref.LOCKS = pref.environment({"SYNC_WINDOWS":"01:00-03:00"})
        self.assertFalse(lib.options()["automatic"])
        self.assertEqual(self.post("options", {"automatic":True}).status_code,409)
        pref.OVERRIDES, pref.LOCKS = pref.environment({"SYNC_WINDOWS":"off","AUTO_SYNC":"true"})
        self.assertTrue(lib.options()["automatic"])

    def test_silent_checks_in_memory(self):
        opts = {"host":"192.168.1.50", "pin":str(secrets.randbelow(10000)).zfill(4)}
        self.assertEqual(self.post("options", opts).status_code, 204)
        known = {Path(self.movie.name).with_suffix(ext): tuple(stamp)
                 for ext, stamp in lib.managed_rows()[0]["source"]["files"].items()}
        events = lib.events()
        with patch.object(humax, "connect") as ftp, patch.object(humax, "scan", return_value=known), \
             patch.object(lib, "log") as log, patch.object(lib, "index") as scan, \
             patch.object(lib, "load") as load, patch.object(sc, "locked") as lock, \
             patch.object(humax,"read_credentials") as credentials, patch.object(subprocess,"Popen") as worker:
            for i in range(10):
                with patch.object(server.time, "monotonic", return_value=180*i):
                    server.check_tuner()
                    self.assertTrue(self.get().json["tuner"]["online"])
            ftp.side_effect = TimeoutError
            for _ in range(10):
                server.check_tuner()
                self.assertFalse(self.get().json["tuner"]["online"])
            self.assertEqual(lib.events(), events)
            for call in (log, scan, load, lock, credentials, worker):
                call.assert_not_called()

    def test_growth_companions_and_manual_checks(self):
        files = self.other.copy()
        video, = files
        watch = server.watch
        self.assertFalse(watch.measure(files, 0, 2))
        number, = watch.pending
        self.assertEqual(watch.pending[number]["remote"], "measuring")
        files = {video: (10, "Dec", "30", "20:46")}
        self.assertFalse(watch.measure(files, 180, 2))
        self.assertEqual(watch.pending[number]["remote"], "growing")
        self.assertFalse(watch.measure(files, 269, 2))
        files = files | {video.with_suffix(".nts"): (1, "Dec", "30", "20:46")}
        self.assertFalse(watch.measure(files, 270, 2))
        files = files | {video.with_suffix(".nts"): (1, "Dec", "30", "20:47")}
        self.assertFalse(watch.measure(files, 450, 2))
        self.assertFalse(watch.measure(files, 540, 3))
        files = files | {Path("nieuw.ts"): (2, "Dec", "30", "20:48")}
        queue = watch.measure(files, 720, 3)
        self.assertEqual(list(queue), [str(video)])
        self.assertEqual(queue[str(video)]["description"]["id"], number)
        self.assertEqual(watch.pending[number]["remote"], "queued")
        self.assertEqual(len(queue[str(video)]["files"]), 2)
        self.assertFalse(lib.events())

    def test_only_automatic_checks_follow_growth_when_enabled(self):
        for task, automatic, growing in ((0, True, True), (0, False, True), (1, True, False)):
            lib.put("options", {"automatic":automatic, "growing":growing})
            watch = monitor.Monitor()
            watch.measure(self.other,0,2)
            files = {Path("iets.ts"):(9*1024**2,"Dec","30","20:46"),
                     Path("iets.hmt"):(24000,"Dec","30","20:46")}
            with patch.object(server,"watch",watch), patch.object(server,"activity",server.SYNC_TASKS[task]), \
                    patch.object(humax,"connect"), patch.object(lib,"poll_endpoint"), \
                    patch.object(humax,"scan",return_value=files), patch.object(subprocess,"Popen") as worker:
                server.check_tuner()
                worker.assert_not_called()
                self.assertFalse(watch.tried)
                self.assertEqual(next(iter(watch.pending.values()))["remote"],"growing")

    def test_empty_inventory_is_display_only(self):
        watch = server.watch
        self.assertTrue(lib.options()["cleanup"])
        self.assertFalse(watch.measure(self.other, 0, 2))
        self.assertTrue(watch.pending)
        with patch.object(lib, "observe", side_effect=AssertionError), \
             patch.object(lib, "index", side_effect=AssertionError), \
             patch.object(sc, "read", side_effect=AssertionError), \
             patch.object(sc, "write", side_effect=AssertionError):
            for now, expected in [(10, "checking"), (99, "checking"), (100, "repeated"), (9*86400, "repeated")]:
                self.assertFalse(watch.measure({}, now, 2))
                self.assertFalse(watch.pending)
                state = self.get().json
                self.assertEqual(state["tuner"]["empty"], expected)
                self.assertIsNone(state["items"][0]["missing"])
        self.assertFalse(watch.measure(self.other, 10*86400, 2))
        self.assertIsNone(self.get().json["tuner"]["empty"])
        self.assertTrue(watch.pending)
        self.assertEqual(sc.read(self.movie)["checks"], 0)
        self.assertFalse(lib.events())

    def test_empty_inventory_requires_consecutive_successes(self):
        self.observe(1)
        before = sc.read(self.movie)
        lib.put("options", {"cleanup":True, "stableChecks":3})
        with patch.object(humax, "connect"), patch.object(lib, "poll_endpoint"), \
             patch.object(humax, "scan", side_effect=[{}, {}, TimeoutError, {}, {}, {}, ValueError]):
            for i, expected in enumerate(["checking","checking",None,"checking","checking","repeated",None]):
                with patch.object(server.time, "monotonic", return_value=180*i):
                    server.check_tuner()
                tuner = self.get().json["tuner"]
                self.assertEqual(tuner["empty"], expected)
                self.assertEqual(tuner["online"], expected is not None)
                self.assertEqual(sc.read(self.movie), before)
        self.assertTrue(self.movie.exists())
        self.assertFalse(lib.events())

    def test_failed_inventory_breaks_stability_and_protects_retention(self):
        self.observe(1)
        watch = server.watch
        with patch.object(humax, "connect"), patch.object(lib, "poll_endpoint"), \
             patch.object(humax, "scan", side_effect=[self.other, ConnectionResetError, self.other,
                                                      ValueError, self.other, {}, self.other]), \
             patch.object(subprocess, "Popen") as worker:
            for i in range(7):
                with patch.object(server.time, "monotonic", return_value=180*i):
                    server.check_tuner()
                self.assertEqual(len(watch.pending), int(i%2==0))
                self.assertEqual(sc.read(self.movie)["checks"], 1)
            worker.assert_not_called()
        self.assertFalse(lib.events())

    def test_cancel_during_scan_skips_retention(self):
        self.observe(1)
        def pause(ftp):
            self.assertEqual(self.post("pause").status_code, 202)
            return self.other
        with patch.object(server, "activity", server.SYNC_TASKS[1]), patch.object(lib, "poll_endpoint"), \
             patch.object(humax,"connect"), patch.object(humax,"scan",side_effect=pause), \
             patch.object(lib,"observe") as retention:
            server.check_tuner()
            retention.assert_not_called()
        self.assertFalse(server.watch.pending)

    def test_retention_after_stable_inventory_needs_no_recurring_writes(self):
        watch = server.watch
        # Een reeds gedownloade tweede opname blijft op de tuner staan.
        original = lib.managed_rows()[0]
        self.movie = lib.DATA / "Andere_20261230_2044.ts"
        self.movie.write_bytes(b"0123456789")
        self.movie.with_suffix(".nts").write_bytes(b"abc")
        self.mark_managed()
        lib.index()
        files = {Path(self.movie.name): (10,"Dec","30","20:44")}
        with patch.object(lib.time, "time", return_value=86400):
            for now in (0, 60):
                self.assertFalse(watch.measure(files, now, 2))
                self.assertIsNone(lib.current(original["id"])[1]["missing"])
            for now in (120, 180):
                self.assertFalse(watch.measure(files, now, 2))
            self.assertEqual(lib.current(original["id"])[1]["checks"], 2)
            with patch.object(sc,"locked") as lock:
                watch.measure(files, 360, 2)
                lock.assert_not_called()
        with patch.object(lib.time, "time", return_value=8*86400):
            watch.measure(files, 7*86400, 2)
        self.assertEqual([row["id"] for row in lib.overview()], [self.number])
        self.assertEqual(lib.events()[0]["kind"], "Opschoning")

    def test_ftp_monitor_to_real_worker(self):
        from concurrent.futures import ThreadPoolExecutor
        from test_ftp import peer
        address = "127.0.0.1"
        with socket.socket() as listener, ThreadPoolExecutor(max_workers=1) as pool, \
             patch.dict(os.environ, DATA_DIR=str(lib.DATA), CONFIG_DIR=str(lib.CONFIG)):
            listener.bind((address, 0))
            listener.listen(1)
            listener.settimeout(8)
            lib.put("options", {"host":address, "ftpPort":listener.getsockname()[1]})
            server.save_private("ftp.json", json.dumps(["HumaxFTP",str(secrets.randbelow(10000)).zfill(4)]))
            lib.refresh_pin()
            with patch("test_ftp.LINE", b""):
                for now, expected in [(0, "checking"), (180, "repeated")]:
                    empty = pool.submit(peer, listener)
                    with patch.object(server.time, "monotonic", return_value=now):
                        server.check_tuner()
                    self.assertEqual(len(empty.result(timeout=10)), 1)
                    self.assertEqual(self.get().json["tuner"]["empty"], expected)
                    self.assertIsNone(sc.read(self.movie)["missing"])
            def serve():
                return [peer(listener) for _ in range(4)]
            connections = pool.submit(serve)
            start = server.time.monotonic()
            for i in range(3):
                with patch.object(server.time, "monotonic", return_value=start+180*i):
                    server.check_tuner()
                self.assertIsNone(self.get().json["tuner"]["empty"])
                if i == 0:
                    number, = server.watch.pending
                    self.assertFalse(lib.events())
                else:
                    self.assertFalse(server.watch.pending)
                    self.assertEqual(len(lib.events()), 1)
                    self.assertEqual(lib.current(number)[0].read_bytes(), b"test")
            self.assertEqual(list(map(len,connections.result(timeout=10))), [1,1,2,1])

    def test_environment_locks(self):
        variables = {
            "HUMAX_HOST":"192.168.1.22", "HUMAX_PORT":"2121",
            "HUMAX_PIN":str(secrets.randbelow(10000)).zfill(4),
            "WEB_BIND":"127.0.0.1", "WEB_PORT":"8050", "WEB_ACCESS_CODE":secrets.token_urlsafe(),
            "TZ":"Europe/Brussels", "QUICK_SYNC":"true", "AUTO_DELETE":"false",
            "PROXY_AUDIO":"fast", "PROXY_SPEED":"4", "INTEL_PREFERENCE":"vaapi",
            "AUTO_SYNC":"false", "SYNC_INTERVAL_MINUTES":"12", "STABLE_CHECKS":"3","FTP_CONNECT_TIMEOUT":"8",
            "GROWING_DOWNLOADS":"false",
            "RETENTION_DAYS":"30", "FOLDER_LAYOUT":"YYYY/MM/DD",
        }
        pref.OVERRIDES, pref.LOCKS = pref.environment(variables)
        self.assertEqual(set(pref.LOCKS),set(pref.NAMES))
        data = self.get().json
        self.assertTrue(data["configured"])
        self.assertEqual(data["locked"], pref.NAMES)
        self.assertFalse(data["options"]["automatic"])
        self.assertFalse(data["options"]["growing"])
        self.assertEqual(data["options"]["interval"], 12)
        self.assertFalse(data["options"]["cleanup"])
        self.assertEqual(data["options"]["encoder"],"auto")
        self.assertTrue(pref.SECRETS.isdisjoint(data["options"]))
        for key in pref.NAMES:
            path = "video" if key in pref.VIDEO else "access" if key=="access" else "options"
            self.assertEqual(self.post(path,{key:None}).status_code,409)
        self.assertFalse((lib.CONFIG/"ftp.json").exists())
        self.assertTrue(lib.get("options")["cleanup"])

    def test_precedence_and_removal(self):
        self.assertEqual(self.post("options", {"days":14}).status_code,204)
        pref.OVERRIDES, pref.LOCKS = pref.environment({"RETENTION_DAYS":"45", "SYNC_WINDOWS":"off"})
        self.assertEqual(lib.options()["days"],45)
        self.assertFalse(lib.options()["automatic"])
        self.assertEqual(self.post("options", {"days":5,"interval":30}).status_code,409)
        self.assertEqual(lib.options()["interval"],3)
        self.assertEqual(self.post("options", {"interval":30}).status_code,204)
        pref.OVERRIDES, pref.LOCKS = pref.environment({})
        self.assertEqual(lib.options()["days"],14)
        self.assertEqual(lib.options()["interval"],30)
        self.assertTrue(lib.options()["automatic"])

    def test_environment_secrets_from_file(self):
        path = lib.CONFIG / "input"
        path.write_text(secrets.token_urlsafe(6)+"\n")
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
                            ("WEB_BIND","0.0.0.0"), ("WEB_PORT","80"), ("HUMAX_PIN",""),
                            ("SYNC_INTERVAL_MINUTES","0"), ("RETENTION_DAYS","-2"), ("STABLE_CHECKS","11"),
                             ("QUICK_SYNC","yes"), ("AUTO_DELETE","1"),
                             ("PROXY_SPEED","3"), ("PROXY_AUDIO","copy"), ("INTEL_PREFERENCE","cpu"),
                            ("AUTO_SYNC","yes"), ("GROWING_DOWNLOADS","1"), ("FTP_CONNECT_TIMEOUT","0")]:
            with self.assertRaises(ValueError,msg=name):
                pref.environment({name:value})

    def test_manual_check_and_ftp(self):
        target = {"host":"192.168.1.30", "ftpPort":2121, "connectTimeout":8,
                  "pin":str(secrets.randbelow(10000)).zfill(4)}
        self.assertEqual(self.post("options",target).status_code,204)
        with patch.object(server,"launch") as launch:
            self.assertEqual(self.post("start/sync").status_code,202)
            launch.assert_called_once_with(server.SYNC_TASKS[0])
        with patch.object(humax,"ActiveFTP") as client:
            client.return_value.pwd.return_value=humax.ROOT
            with humax.connect(lib.endpoint()):
                client.assert_called_once_with(timeout=8)
                client.return_value.sock.settimeout.assert_called_once_with(20)
                client.return_value.connect.assert_called_once_with(target["host"],2121)
                self.assertTrue(client.return_value.login.call_args.args[1] == target["pin"])
        self.assertNotIn("pin",lib.get("options"))
        self.assertEqual((lib.CONFIG/"ftp.json").stat().st_mode & 0o777,0o600)

    def test_private_files_enforce_mode_before_writing(self):
        chmod = server.os.fchmod
        checked = []

        def nas_permissions(fd, mode):
            self.assertEqual(server.os.fstat(fd).st_size, 0)
            chmod(fd, 0o755)
            chmod(fd, mode)
            checked.append(mode)

        with patch.object(server.os, "fchmod", side_effect=nas_permissions):
            for name in ("ftp.json", "toegangscode.txt"):
                server.save_private(name, secrets.token_hex(16))
                self.assertEqual((lib.CONFIG / name).stat().st_mode & 0o777, 0o600)
        self.assertEqual(checked, [0o600, 0o600])

    def test_unsafe_storage_preserves_previous_pin(self):
        path = lib.CONFIG / "ftp.json"
        previous = secrets.token_hex(16)
        server.save_private(path.name, previous)
        files = set(lib.CONFIG.iterdir())
        chmod = server.os.fchmod
        with patch.object(server.os, "fchmod", side_effect=lambda fd, mode: chmod(fd, 0o755)):
            result = self.post("options", {"pin":str(secrets.randbelow(10000)).zfill(4)})
        self.assertEqual(result.status_code, 409)
        self.assertIn("0600", result.text)
        self.assertTrue(path.read_text() == previous)
        self.assertEqual(set(lib.CONFIG.iterdir()), files)

    def test_ftp_file_permissions_before_login(self):
        pin = str(secrets.randbelow(10000)).zfill(4)
        self.assertEqual(self.post("options", {"host":"192.168.1.30", "pin":pin}).status_code, 204)
        path = lib.CONFIG / "ftp.json"
        with patch.object(media, "test_video", return_value={}), patch.object(humax, "ActiveFTP") as client:
            path.chmod(0o755)
            media.diagnose()
            client.assert_not_called()
            self.assertEqual(lib.get("diagnose")["FTP"],
                             "Onveilige rechten op ftp.json. Beperk de toegang tot de eigenaar (0600).")
            path.chmod(0o600)
            client.return_value.pwd.return_value = humax.ROOT
            with patch.object(humax, "scan", return_value={}):
                media.diagnose()
            client.return_value.login.assert_called_once()
            self.assertTrue(lib.get("diagnose")["FTP"]["lijst"])

    def test_ftp_file_rejects_symlink(self):
        (lib.CONFIG / "ftp.json").symlink_to(lib.CONFIG / "toegangscode.txt")
        with self.assertRaises(humax.PinFileError):
            humax.read_credentials(lib.CONFIG / "ftp.json")

    def test_diagnose_data_connection(self):
        errors = [(humax.UnexpectedDataPeer("Onverwachte afzender op FTP-datapoort 51000"),
                   "Onverwachte afzender op FTP-datapoort 51000"),
                  (OSError(errno.EADDRINUSE, "Details weglaten"), "Fout bij actieve dataverbinding: EADDRINUSE")]
        for error, expected in errors:
            with self.subTest(expected=expected), patch.object(media, "test_video", return_value={}), \
                    patch.object(humax, "connect"), patch.object(humax, "scan", side_effect=error):
                media.diagnose()
                self.assertEqual(lib.get("diagnose")["FTP"], expected)

    def test_retention_configurable(self):
        self.assertEqual(self.post("options", {"days":0}).status_code,400)
        self.assertEqual(self.post("options", {"days":14}).status_code,204)
        self.observe(1)
        self.observe(14)
        self.assertTrue(self.movie.exists())
        self.observe(15)
        self.assertFalse(self.movie.exists())

    def test_retired_callback_address(self):
        lib.put("options", {"activeIp":"192.168.1.20", "bind":"auto"})
        self.assertNotIn("activeIp", self.get().json["options"])
        self.assertEqual(pref.listener(lib.options()), ("127.0.0.1",8045))
        self.assertEqual(self.post("options",{"activeIp":"192.168.1.20"}).status_code,400)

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

    def test_access_length(self):
        code = secrets.token_urlsafe(96)
        for value in (code[:7],code+"!",code[:7]+" ",code[:7]+"é"):
            with self.assertRaises(ValueError):
                pref.environment({"WEB_ACCESS_CODE":value})
        for length in (8,128):
            values, _ = pref.environment({"WEB_ACCESS_CODE":code[:length]})
            self.assertEqual(len(values["access"]),length)

    def test_change_access(self):
        code = secrets.token_urlsafe(6)
        self.assertEqual(self.post("access",{"access":code}).status_code,400)
        current=(lib.CONFIG/"toegangscode.txt").read_text()
        self.assertGreaterEqual(len(current.strip()), 24)
        self.assertEqual(self.post("access",{"current":current,"access":code[:7]}).status_code,400)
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
    def test_conversion_during_next_download(self):
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import nullcontext
        from threading import Event
        from test_humax import Fake
        import worker

        lib.finish(lib.claim())  # De bestaande testopname staat buiten de wachtrij.
        ftp = Fake()
        ftp.payload = subprocess.check_output(media.FF + media.TEST + [
            "-c:v", "mpeg2video", "-f", "mpegts", "pipe:1"])
        ftp.files = {Path(f"{title}_20261231_{hour}00.ts"): (len(ftp.payload), "Dec", "31", f"{hour}:00")
                     for title, hour in (("Eerste", 21), ("Tweede", 20))}
        downloading, resume = Event(), Event()
        def transfer(cmd, callback, size):
            callback(ftp.payload[:100])
            if "Tweede" in cmd:
                downloading.set()
                if not resume.wait(30):
                    raise TimeoutError()
            callback(ftp.payload[100:])
            return "226 OK"
        ftp.retrbinary = transfer
        server.video_wakeup.clear()
        with patch.object(humax, "connect", return_value=nullcontext(ftp)), \
             patch.object(worker, "print", create=True, side_effect=lambda line, **kw: server.worker_line(line)), \
             ThreadPoolExecutor(max_workers=1) as pool:
            sync = pool.submit(humax.sync, None, lib.DATA, ftp.files, ftp.files, datetime.now(),
                               humax.time.time()+120, on_complete=worker.notify, on_progress=worker.progress)
            try:
                self.assertTrue(downloading.wait(5))
                self.assertTrue(server.video_wakeup.is_set())
                second = self.get().json["download"]
                self.assertEqual(second["title"], "Tweede")
                self.assertEqual(second["total"], len(ftp.payload))
                self.assertEqual(self.get(f"/media/{second['id']}/original").status_code, 404)
                first, existing = self.get().json["items"]
                self.assertEqual((first["title"], first["proxy"]), ("Eerste", "wachtrij"))
                self.assertEqual(existing["id"], self.number)
                with patch.object(lib, "publish_poster", wraps=lib.publish_poster) as preview:
                    self.assertTrue(media.process_next())
                    preview.assert_called_once()
                for kind in ("poster", "play"):
                    with self.get(f"/media/{first['id']}/{kind}") as response:
                        self.assertEqual(response.status_code, 200)
                        self.assertTrue(response.data)
                self.assertFalse(sync.done())
            finally:
                resume.set()
            self.assertEqual(sync.result(), 0)
        self.assertIsNone(self.get("/api/progress").json["download"])
        self.assertEqual(second["id"], lib.overview()[1]["id"])
        self.assertEqual([(i["title"], i["proxy"]) for i in lib.overview()[:2]],
                         [("Eerste", "klaar"), ("Tweede", "wachtrij")])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg ontbreekt")
    def test_real_conversion(self):
        subprocess.run(media.FF + media.TEST + ["-f","lavfi","-i","anullsrc=duration=1",
                       "-c:v","mpeg2video","-c:a","mp2","-f","mpegts",str(self.movie)],check=True)
        self.mark_managed()
        lib.index()
        self.assertTrue(media.process_next())
        item = self.get().json["items"][0]
        self.assertEqual((item["proxy"],item["codec"]),("klaar","CPU"))
        self.assertIn("hls",item)
        self.assertIn(b"moof",self.movie.with_suffix(".mp4").read_bytes())
        with patch.object(media, "inspect_file", side_effect=AssertionError):
            for kind,codec,sound in (("media","mpeg2video","mp2"), ("proxy","h264","aac")):
                details = self.get(f"/api/items/{self.number}/info/{kind}").json["fields"]
                self.assertEqual(details["video"]["codec_name"], codec)
                self.assertEqual(details["video"]["fps"], 25)
                self.assertEqual(details["audio"][0]["codec_name"], sound)
        audio = subprocess.check_output(["ffprobe","-v","error","-select_streams","a",
                     "-show_entries","stream=codec_name","-of","csv=p=0",str(self.movie.with_suffix(".mp4"))])
        self.assertIn(b"aac", audio)
        for kind in ("poster","play","proxy"):
            with self.get(f"/media/{self.number}/"+kind) as response:
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.data)
                if kind=="proxy":
                    self.assertNotIn(b"moof",response.data)
                    self.assertIn(b"moov",response.data)
        self.assertFalse(exports._jobs)
        self.movie.with_suffix(".jpg").unlink()
        lib.index()
        with patch.object(media, "encode") as encode:
            self.assertTrue(media.process_next())
            encode.assert_not_called()
        self.assertTrue(self.movie.with_suffix(".jpg").exists())
        self.assertEqual(self.get().json["items"][0]["hls"],item["hls"])
        self.movie.with_suffix(".mp4").unlink()
        lib.index()
        self.assertTrue(media.process_next())
        self.assertEqual(sc.read(self.movie)["proxy"],"klaar")
        self.observe(1)
        self.observe(9)
        for ext in (".mp4", ".jpg", ".json"):
            self.assertFalse(self.movie.with_suffix(ext).exists())
