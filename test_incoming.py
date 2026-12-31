"""Echte downloadworker en encoder, uitsluitend met synthetische video op loopback."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
from threading import Event
import unittest
from unittest.mock import patch

import incoming
import library as lib
import media
import preview
import server
import sidecar as sc
import test_container
import test_ftp


def example():
    return subprocess.check_output(media.FF + [
        "-f","lavfi","-i","testsrc2=size=640x360:rate=25:duration=20",
        "-f","lavfi","-i","anullsrc=duration=20:sample_rate=48000",
        "-c:v","mpeg2video","-q:v","3","-c:a","aac","-f","mpegts","pipe:1"])


@contextmanager
def staged(payload, *, failure=None, start_video=True):
    """Laat de echte FTP-worker wachten terwijl de speler de eerste fragmenten bekijkt."""
    address = "127.0.0.1"
    resume = Event()
    desc = sc.describe(Path("Test.ts"),datetime(2026,12,31,10))
    queue = {"Test.ts":{"files":{"Test.ts":[len(payload),"Jan","01","10:00"]},"description":desc}}
    line = test_ftp.LINE.replace(b" 4 Jan",f" {len(payload)} Jan".encode())

    def send(data):
        split = len(payload)*2//3
        data.sendall(payload[:split])
        if not resume.wait(18):
            raise TimeoutError("Testdownload niet hervat")
        if failure == "change":
            test_ftp.LINE = line.replace(b"10:00",b"10:01")
        if failure not in ("short","stop"):
            data.sendall(payload[split:])

    def ftp():
        try:
            test_ftp.peer(listener,send)
        except (BrokenPipeError, ConnectionResetError):
            if failure != "stop":
                raise

    with socket.socket() as listener, patch.object(test_ftp,"LINE",line), \
            patch.dict(os.environ, DATA_DIR=str(lib.DATA), CONFIG_DIR=str(lib.CONFIG)), \
            patch.object(server.watch,"check",return_value=queue), \
            patch.object(server,"activity",server.SYNC_TASKS[0]), ThreadPoolExecutor(3) as pool:
        listener.bind((address,0))
        listener.listen(1)
        listener.settimeout(10)
        lib.put("options",{"host":address,"ftpPort":listener.getsockname()[1],"automatic":False})
        server.save_private("ftp.json",json.dumps(["HumaxFTP",str(secrets.randbelow(10000)).zfill(4)]))
        lib.refresh_pin()
        server.video_wakeup.clear()
        connection = pool.submit(ftp)
        sync = pool.submit(server.check_tuner)
        try:
            if not server.video_wakeup.wait(8) or not server.transfer:
                raise AssertionError("Geen vroege conversie")
            conversion = pool.submit(server.video_step) if start_video else None
            yield desc["id"],resume,sync,conversion
        finally:
            resume.set()
            sync.result(timeout=25)
            connection.result(timeout=10)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg ontbreekt")
class IncomingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.payload = example()

    def setUp(self):
        self.web = test_container.ContainerTests()
        self.web.setUp()
        self.addCleanup(self.web.doCleanups)
        lib.finish(lib.claim())
        self.ready = Event()
        update = preview.Preview.update

        def watch(stream, *args, **kwargs):
            update(stream,*args,**kwargs)
            if stream.playlist:
                self.ready.set()

        patcher = patch.object(preview.Preview,"update",watch)
        patcher.start()
        self.addCleanup(patcher.stop)

    def check_live(self, number):
        self.assertTrue(self.ready.wait(10),lib.events())
        status = self.web.get("/api/progress").json
        job = status["conversion"]
        self.assertTrue(job["incoming"])
        self.assertEqual(job["id"],number)
        self.assertEqual(status["download"]["id"],number)
        self.assertLess(status["download"]["received"],status["download"]["size"])
        self.assertGreaterEqual(job["available"],4)
        self.assertTrue(job["byBytes"])
        prefix = f"/media/{number}/"
        for kind in ("original","proxy","play"):
            self.assertEqual(self.web.get(prefix+kind).status_code,404)
        with self.web.get(prefix+"poster") as response:
            self.assertTrue(response.data.startswith(b"\xff\xd8"))
        url = prefix+f"preview/{job['preview']}/"
        with self.web.get(url+"index.m3u8") as response:
            self.assertIn(b"1.m4s", response.data)
            self.assertNotIn(b"ENDLIST", response.data)
        return url

    def test_play_while_downloading(self):
        with staged(self.payload) as (number,resume,sync,conversion):
            url = self.check_live(number)
            self.assertFalse(sync.done())
            self.assertFalse(conversion.done())
            self.assertFalse(list(lib.DATA.rglob("Test.ts")))
            with self.web.get(url+"0.m4s") as part:
                first = part.data
            resume.set()
            sync.result(timeout=10)
            self.assertTrue(conversion.result(timeout=20))
            source, meta = lib.current(number)
            self.assertEqual(source.read_bytes(),self.payload)
            self.assertEqual(meta["proxy"],"klaar",lib.events())
            self.assertAlmostEqual(meta["duration"],20,delta=.2)
            self.assertEqual(meta["mediaInfo"]["fields"]["audio"][0]["codec_name"],"aac")
            video = meta["proxyInfo"]["fields"]["video"]
            self.assertEqual((video["width"],video["height"]),(960,540))
            with self.web.get(url+"index.m3u8") as response:
                self.assertIn(b"#EXT-X-ENDLIST",response.data)
            with self.web.get(url+"0.m4s") as response:
                self.assertEqual(response.data,first)
            self.assertFalse(server.video_step())
        self.assertFalse(list(lib.DATA.rglob(".recorder-*")))

    def test_start_between_h264_keyframes(self):
        # 192-byte transportpakketten. Knip na de eerste IDR en de bijbehorende
        # SPS/PPS, zodat de eerste analyse nog geen afmetingen kan bepalen.
        data = subprocess.check_output(media.FF + [
            "-f","lavfi","-i","testsrc2=size=960x540:rate=25:duration=21",
            "-f","lavfi","-i","anullsrc=duration=21:sample_rate=48000",
            "-c:v","libx264","-preset","ultrafast","-threads","2","-g","75","-sc_threshold","0",
            "-crf","14","-c:a","mp2","-mpegts_m2ts_mode","1","-f","mpegts","pipe:1"])
        packets = json.loads(subprocess.check_output([
            "ffprobe","-v","quiet","-select_streams","v","-show_packets","-show_entries",
            "packet=pos,flags","-of","json","pipe:0"],input=data))["packets"]
        self.assertNotIn("K",packets[2]["flags"])
        payload = data[int(packets[2]["pos"]):]
        self.assertFalse(media.probe(payload[:2*1024**2]))
        with staged(payload) as (number,resume,sync,conversion):
            url = self.check_live(number)
            with self.web.get(url+"init.mp4") as init, self.web.get(url+"0.m4s") as part:
                subprocess.run(media.FF + ["-xerror","-i","pipe:0","-map","0:v","-map","0:a",
                               "-f","null","-"],input=init.data+part.data,check=True,timeout=10)
            resume.set()
            sync.result(timeout=10)
            self.assertTrue(conversion.result(timeout=20))
            source, meta = lib.current(number)
            self.assertEqual(source.read_bytes(),payload)
            self.assertEqual(meta["proxy"],"klaar")
            self.assertAlmostEqual(meta["duration"],21,delta=.3)

    def test_stop_while_waiting_for_more_video(self):
        started = Event()

        def undecodable(sample):
            started.set()
            return {}

        with patch.object(media,"probe",undecodable), staged(self.payload,failure="stop") as (_,resume,sync,conversion):
            self.assertTrue(started.wait(5))
            self.assertEqual(self.web.post("stop").status_code,202)
            sync.result(timeout=6)
            self.assertTrue(conversion.result(timeout=5))
            resume.set()
            self.assertFalse(list(lib.DATA.rglob(".recorder-*")))

    def test_reject_incomplete_or_changed(self):
        for failure in ("short","change","stop"):
            self.ready.clear()
            with self.subTest(failure=failure), staged(self.payload,failure=failure) as (number,resume,sync,conversion):
                url = self.check_live(number)
                if failure=="stop":
                    self.assertEqual(self.web.post("stop").status_code,202)
                    sync.result(timeout=6)
                resume.set()
                sync.result(timeout=10)
                self.assertTrue(conversion.result(timeout=6))
                self.assertIsNone(media.progress())
                self.assertEqual(self.web.get(url+"0.m4s").status_code,404)
                self.assertFalse(list(lib.DATA.rglob("Test.*")))
                self.assertFalse(list(lib.DATA.rglob(".recorder-*")))

    def test_encoder_failure_keeps_download(self):
        with patch.object(media,"encode",side_effect=ValueError), staged(self.payload) as (number,resume,sync,conversion):
            self.assertTrue(conversion.result(timeout=8))
            self.assertFalse(sync.done())
            resume.set()
            sync.result(timeout=10)
            source, meta = lib.current(number)
            self.assertEqual(source.read_bytes(),self.payload)
            self.assertEqual(meta["proxy"],"wachtrij")
        self.assertTrue(server.video_step())
        self.assertEqual(lib.current(number)[1]["proxy"],"klaar")

    def test_busy_encoder_leaves_download_queued(self):
        with staged(self.payload,start_video=False) as (number,resume,sync,_):
            pending = server.transfer
            resume.set()
            sync.result(timeout=8)
            self.assertIsNone(pending.fd)
            self.assertFalse(pending.begin())
            source, meta = lib.current(number)
            self.assertEqual(source.read_bytes(), self.payload)
            self.assertEqual(meta["proxy"],"wachtrij")
        self.assertTrue(server.video_step())
        self.assertEqual(lib.current(number)[1]["proxy"],"klaar")

    def test_retry_rewinds_growing_file(self):
        import sys
        import transcode
        run = transcode.run_video
        attempts = []

        def fail_first(args, job):
            attempts.append(job.preview.key)
            if len(attempts)==1:
                # De eerste encoder stopt nadat hij al een deel heeft gelezen.
                args = [sys.executable,"-c","import sys; sys.stdin.buffer.read(900000); sys.exit(1)"]
            return run(args,job)

        with patch.object(transcode,"run_video",fail_first), staged(self.payload) as (number,resume,sync,conversion):
            self.check_live(number)
            self.assertEqual(len(set(attempts)),2)
            resume.set()
            sync.result(timeout=10)
            self.assertTrue(conversion.result(timeout=15))
            meta = lib.current(number)[1]
            self.assertEqual(meta["hls"]["key"],attempts[1])
            self.assertAlmostEqual(meta["duration"],20,delta=.2)

    def test_download_finishes_during_failed_probe(self):
        started, release = Event(), Event()

        def delayed_probe(sample):
            started.set()
            release.wait(10)
            return {}

        with patch.object(media,"probe",delayed_probe), staged(self.payload) as (number,resume,sync,conversion):
            try:
                self.assertTrue(started.wait(5))
                resume.set()
                sync.result(timeout=8)
                self.assertEqual(lib.current(number)[1]["proxy"],"bezig")
            finally:
                release.set()
            self.assertTrue(conversion.result(timeout=5))
            self.assertEqual(lib.current(number)[1]["proxy"],"wachtrij")
            self.assertIsNone(lib._converting)

    def test_reserve_space_for_original(self):
        with patch.object(os,"fstatvfs") as usage, patch.object(media,"encode") as encode:
            usage.return_value.f_bavail = 0
            usage.return_value.f_frsize = 4096
            with staged(self.payload) as (number,resume,sync,conversion):
                self.assertTrue(conversion.result(timeout=5))
                encode.assert_not_called()
                resume.set()
                sync.result(timeout=8)
                source, meta = lib.current(number)
                self.assertEqual(source.read_bytes(), self.payload)
                self.assertEqual(meta["proxy"],"wachtrij")

    def test_invalid_worker_input(self):
        path = lib.DATA/".recorder-12345678.humax-part"
        path.symlink_to(self.web.movie)
        job = {"id":"a"*32,"title":"Test","total":10,"size":10}
        info = path.stat()
        for name in (path.name,"../"+path.name,"film.ts",str(path)):
            with self.assertRaises((ValueError,OSError)):
                incoming.Transfer(job,[name,5,info.st_dev,info.st_ino])
