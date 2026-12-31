"""Groeiende synthetische Humax-opnames, uitsluitend via loopback."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import struct
import subprocess
import tempfile
from threading import Event
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import growing
import humax
import library as lib
import media
import monitor
import server
import sidecar as sc
import test_container
import test_ftp
import test_hmt


MB = 1024**2


class GrowthTests(unittest.TestCase):
    def test_priority_and_single_attempt(self):
        watch = monitor.Monitor()
        def listing(n):
            return {Path(f"{name}_20261230_1000.{ext}"):(n*MB,"Dec","30","10:00")
                    for name in ("A","B") for ext in ("ts","hmt")}
        with patch.object(lib,"managed_rows",return_value=[]), patch.object(lib,"observe"):
            self.assertFalse(watch.measure(listing(8),0,2,early=True))
            stable = {Path("Klaar.ts"):(15,"Dec","30","10:00")}
            self.assertFalse(watch.measure(listing(9)|stable,180,2,early=False))
            self.assertEqual(list(watch.measure(listing(10)|stable,360,2,early=True)),["Klaar.ts"])
            a, = watch.measure(listing(11),540,2,early=True).values()
            self.assertTrue(a["growing"])
            watch.reset_samples()
            self.assertFalse(watch.measure(listing(12),720,2,early=True))
            b, = watch.measure(listing(13),900,2,early=True).values()
            self.assertNotEqual(a["description"]["title"],b["description"]["title"])
            self.assertFalse(watch.measure(listing(14),1080,2,early=True))
            self.assertFalse(watch.measure(listing(14),1169,2,early=True))
            ready = watch.measure(listing(14),1170,2,early=True)
            self.assertEqual(len(ready),2)
            self.assertFalse(any("growing" in row for row in ready.values()))

    def test_transport_clock_and_wrap(self):
        def packet(t):
            pcr = ((t % (1<<33))<<7).to_bytes(5,"big")
            return (b"\x47\x01\x00\x30\x07\x10"+pcr+b"\0").ljust(188,b"\xff")
        for prefix in (b"",b"\x00"*4):
            # Veel variatie in het aantal bytes tussen twee klokwaarden.
            filler = prefix+b"\x47"+b"\xff"*187
            data = b"".join(prefix+packet((i-60)*9000)+filler*(1+i%7) for i in range(201))
            current = [0.]
            def wait(delay):
                current[0]+=delay
            with patch.object(growing.time,"monotonic",side_effect=lambda:current[0]), \
                    patch.object(growing.time,"sleep",side_effect=wait):
                pace = growing.Pacer(60,len(data)*2)
                for i in range(0,len(data),791):
                    pace.feed(data[i:i+791])
                self.assertEqual(pace.pid,256)
                self.assertAlmostEqual(current[0],5,delta=.2)

    def test_missing_clock_estimates_from_bytes(self):
        with patch.object(growing.time,"monotonic",return_value=0), patch.object(growing.time,"sleep") as wait:
            pace = growing.Pacer(180,180000)
            pace.feed(bytes(59384))
            wait.assert_not_called()
            pace.feed(bytes(3000))
            wait.assert_called_once_with(2)
            with self.assertRaises(humax.Changed):
                pace.feed(bytes(20000))

    def test_reserve_during_growth(self):
        class FTP:
            def retrbinary(self, command, receive, blocksize):
                for _ in range(50):
                    receive(bytes(blocksize))
                return "226 OK"

        free = [SimpleNamespace(free=n*MB) for n in (600,257)]
        with tempfile.TemporaryDirectory() as work, patch.object(shutil,"disk_usage",side_effect=free):
            desc = {"id":"a"*32,"title":"Test","recorded":"2026-12-30T10:00"}
            job = humax.DownloadProgress(desc,2*MB,2*MB,lambda _:None,growing=True)
            with self.assertRaisesRegex(OSError,"vrije ruimte"), growing.temporary(work) as f:
                growing.follow(FTP(),Path("Test.ts"),f,2*MB,Mock(spec=growing.Pacer),job,None)
            self.assertEqual(job.received,2*MB)
            self.assertFalse(list(Path(work).iterdir()))

    def test_publication_conflict_and_rollback(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            video = Path("Test.ts")
            movie = root/video
            desc = sc.describe(video,datetime.now())
            files = {video.with_suffix(ext):(3,"Jan","01","10:00") for ext in (".ts",".nts",".hmt")}
            staged = {path:root/("temporary"+path.suffix) for path in files}
            for path in staged.values():
                path.write_bytes(b"abc")
            original = staged[video].stat()
            with patch.object(sc,"write",side_effect=OSError), self.assertRaises(OSError):
                growing.publish(root,movie,video,files,staged,desc,original)
            self.assertEqual(set(root.iterdir()),set(staged.values()))
            proxy = movie.with_suffix(".mp4")
            proxy.write_bytes(b"existing")
            with self.assertRaises(humax.Changed):
                growing.publish(root,movie,video,files,staged,desc,original)
            self.assertEqual(proxy.read_bytes(),b"existing")
            self.assertFalse(movie.exists())


def example():
    return subprocess.check_output(media.FF + [
        "-f","lavfi","-i","testsrc2=size=960x540:rate=25:duration=24",
        "-f","lavfi","-i","anullsrc=duration=24:sample_rate=48000",
        "-c:v","mpeg2video","-q:v","3","-c:a","aac","-f","mpegts","pipe:1"])


@contextmanager
def staged(payload, *, failure=None, stable_seconds=1, age=180):
    address = "127.0.0.1"
    resume, checking = Event(), Event()
    initial = 8*MB
    assert len(payload)>initial+3*MB
    start = int(time.time())-age
    meta = test_hmt.example()
    struct.pack_into("<III",meta,0x280,start,start+1200,age)
    sizes = {"ts":initial,"hmt":len(meta),"nts":1}

    def listing():
        return b"".join(test_ftp.LINE.replace(b" 4 Jan",f" {n} Jan".encode()).replace(b".ts",b"."+ext.encode())
                        for ext,n in sizes.items())

    def send(data):
        data.settimeout(30)
        data.sendall(payload[:-MB])
        if not resume.wait(20):
            raise TimeoutError
        if failure=="disconnect":
            raise ConnectionAbortedError
        sizes.update(ts=len(payload),nts=3)
        struct.pack_into("<III",meta,0x280,start+int(failure=="identity"),int(time.time()),age)
        data.sendall(payload[-MB:])

    def tuner():
        extra = {"LIST":listing,"RETR Test.hmt":lambda:bytes(meta),"RETR Test.nts":lambda:b"abc"}
        test_ftp.peer(listener,extra=extra)  # inventaris
        try:
            test_ftp.peer(listener,send,extra=extra)
        except ConnectionAbortedError:
            if failure=="disconnect":
                return
            raise
        if failure=="growth":
            sizes["ts"]+=188
        if failure not in ("cancel","kill"):
            test_ftp.peer(listener,extra=extra)

    line = server.worker_line
    def observe(text):
        line(text)
        if server.download and server.download[0].get("phase")=="checking":
            checking.set()

    # Gebruik voor de korte regressietest alleen in het kindproces een korter meetinterval.
    popen = subprocess.Popen
    def launch(args,*rest,**kwargs):
        if args[-1].endswith("worker.py") and stable_seconds!=monitor.MIN_STABLE:
            args = [*args[:-1],"-c",f"import monitor,runpy;monitor.MIN_STABLE={stable_seconds!r};"
                    "runpy.run_module('worker',run_name='__main__')"]
        return popen(args,*rest,**kwargs)

    with socket.socket() as listener, patch.dict(os.environ, DATA_DIR=str(lib.DATA),CONFIG_DIR=str(lib.CONFIG)), \
            patch.object(server,"activity",server.SYNC_TASKS[1]), patch.object(server,"worker_line",observe), \
            patch.object(subprocess,"Popen",launch), ThreadPoolExecutor(3) as pool:
        listener.bind((address,0))
        listener.listen(1)
        listener.settimeout(stable_seconds+15)
        lib.put("options",{"host":address,"ftpPort":listener.getsockname()[1],"automatic":True})
        server.save_private("ftp.json",json.dumps(["HumaxFTP",str(secrets.randbelow(10000)).zfill(4)]))
        lib.refresh_pin()
        server.watch.measure({Path("Test.ts"):(MB,"Jan","01","10:00")},time.monotonic()-180,2)
        server.video_wakeup.clear()
        connection = pool.submit(tuner)
        sync = pool.submit(server.check_tuner)
        try:
            assert server.video_wakeup.wait(10) and server.transfer
            number = server.transfer.number
            conversion = pool.submit(server.video_step)
            yield number,resume,checking,sync,conversion
        finally:
            resume.set()
            sync.result(timeout=stable_seconds+40)
            connection.result(timeout=15)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg ontbreekt")
class GrowingIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.payload = example()

    def setUp(self):
        self.web = test_container.ContainerTests()
        self.web.setUp()
        self.addCleanup(self.web.doCleanups)
        lib.finish(lib.claim())

    def test_follow_and_confirm(self):
        with staged(self.payload) as (number,resume,checking,sync,conversion):
            self.assertEqual(self.web.get().json["download"]["phase"],"recording")
            resume.set()
            self.assertTrue(checking.wait(12))
            self.assertEqual(self.web.get().json["download"]["phase"],"checking")
            self.assertFalse(list(lib.DATA.rglob("Test.*")))
            sync.result(timeout=10)
            self.assertTrue(conversion.result(timeout=20))
            source,meta = lib.current(number)
            self.assertEqual(source.read_bytes(),self.payload)
            self.assertEqual(source.with_suffix(".nts").read_bytes(),b"abc")
            self.assertEqual(meta["proxy"],"klaar",lib.events())
            self.assertEqual(meta["proxyInfo"]["fields"]["video"]["height"],540)
            self.assertAlmostEqual(meta["duration"],24,delta=.2)
            self.assertEqual(meta["program"]["fields"]["title"],"Café <test>")
            self.assertEqual(meta["source"]["files"][".ts"][0],len(self.payload))
        self.assertFalse(list(lib.DATA.rglob(".recorder-*")))

    def test_incomplete_growth_replaced_source_and_pause(self):
        for failure in ("growth","identity","local","kill","cancel"):
            server.watch = monitor.Monitor()
            with self.subTest(failure=failure), staged(self.payload,failure=failure) as (_,resume,checking,sync,conversion):
                resume.set()
                self.assertTrue(checking.wait(12))
                if failure=="cancel":
                    self.assertEqual(self.web.post("pause").status_code,202)
                elif failure=="kill":
                    server.sync_process.kill()
                elif failure=="local":
                    part, = lib.DATA.rglob("*.humax-part")
                    with part.open("r+b") as f:
                        f.write(b"changed")
                        os.utime(f.fileno(), (1,1))
                sync.result(timeout=10)
                self.assertTrue(conversion.result(timeout=10))
                self.assertFalse(list(lib.DATA.rglob("Test.*")))
                self.assertFalse(list(lib.DATA.rglob(".recorder-*")))
                self.assertIsNone(media.progress())
                if failure!="cancel":
                    self.assertIn("stabiel",server.watch.message)
                    self.assertIn(Path("Test.ts"),server.watch.tried)

    def test_disconnect_then_full_sync(self):
        with staged(self.payload,failure="disconnect") as (_,resume,checking,sync,conversion):
            resume.set()
            sync.result(timeout=10)
            self.assertTrue(conversion.result(timeout=10))
            self.assertFalse(checking.is_set())
            self.assertFalse(list(lib.DATA.rglob("Test.*")))
            self.assertFalse(list(lib.DATA.rglob(".recorder-*")))
            self.assertIn(Path("Test.ts"),server.watch.tried)

        # Na twee stabiele metingen moet de gewone worker het hele bestand ophalen.
        copied = []
        def copy():
            copied.append(True)
            return self.payload
        extra = {"LIST":lambda:test_ftp.LINE.replace(b" 4 Jan",f" {len(self.payload)} Jan".encode()),
                 "RETR Test.ts":copy}
        with socket.socket() as listener, patch.dict(os.environ,DATA_DIR=str(lib.DATA),CONFIG_DIR=str(lib.CONFIG)), \
                patch.object(monitor,"MIN_STABLE",0), patch.object(server,"activity",server.SYNC_TASKS[1]), \
                ThreadPoolExecutor(1) as pool:
            listener.bind(("127.0.0.1",0))
            listener.listen(1)
            listener.settimeout(8)
            lib.put("options",{**lib.local_options(),"ftpPort":listener.getsockname()[1]})
            tuner = pool.submit(lambda:[test_ftp.peer(listener,extra=extra) for _ in range(3)])
            server.check_tuner()
            self.assertFalse(copied)
            server.check_tuner()
            tuner.result(timeout=10)
            self.assertEqual(copied,[True])
            movie, = lib.DATA.rglob("Test.ts")
            self.assertEqual(movie.read_bytes(),self.payload)
            self.assertEqual(sc.read(movie)["proxy"],"wachtrij")
