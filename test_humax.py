import contextlib
from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import humax as h
import sidecar as sc


class Fake:
    def __init__(self):
        self.payload = b"abc"
        self.files = {Path("Serie/Film.ts"): (3, "Dec", "30", "19:44")}
        self.directory = None
        self.calls = 0

    def cwd(self, path):
        self.directory = Path() if path == h.ROOT else self.directory / path

    def retrlines(self, cmd, callback):
        for path, (size, m, d, t) in self.files.items():
            if self.directory is not None and path.parent != self.directory:
                continue
            callback(f"-rw-r--r-- 1 root root {size} {m} {d} {t} {path.name}")
        return "226 OK"

    def retrbinary(self, cmd, callback, size):
        self.calls += 1
        callback(self.payload)
        return "226 OK"


class Tests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ftp = Fake()
        self.source = next(iter(self.ftp.files))
        self.target = self.root / "2026-12-30/Film.ts"
        self.now = datetime(2026, 12, 31, 1, 1)

    def run_sync(self, first=None, layout="YYYY-MM-DD", on_complete=None, on_progress=None):
        files = self.ftp.files
        with patch.object(h, "connect", return_value=contextlib.nullcontext(self.ftp)):
            return h.sync(None, self.root, files if first is None else first,
                          files, self.now, h.time.time() + 3600, layout, on_complete=on_complete,
                          on_progress=on_progress)

    def test_progress_per_set_and_existing_recording(self):
        events = []
        self.ftp.files[self.source.with_suffix(".nts")] = (3, "Dec", "30", "19:44")
        self.run_sync(on_progress=events.append)
        first, final, clear = events
        self.assertEqual((first["received"],first["size"],first["total"]), (0,3,6))
        self.assertEqual(first["title"], "Film")
        self.assertEqual(final["received"], 6)
        self.assertEqual(first["id"], sc.read(self.target)["id"])
        self.assertIsNone(clear)
        events.clear()
        self.run_sync(on_progress=events.append)
        self.assertEqual(events, [])
        self.target.with_suffix(".nts").unlink()
        self.run_sync(on_progress=events.append)
        self.assertEqual(events[0]["id"], first["id"])
        self.assertEqual(events[0]["total"], 3)

    def test_progress_throttled(self):
        events = []
        description = sc.describe(self.source, self.now)
        with patch.object(h.time, "monotonic", side_effect=[10,10.2,11,11.1,11.25]):
            progress = h.DownloadProgress(description, 100, 100, events.append)
            for _ in range(4):
                progress.add(25)
        self.assertEqual([(e["ms"],e["received"]) for e in events], [(0,0),(1000,50),(1250,100)])

    def test_notify_only_after_complete_set(self):
        self.ftp.files[self.source.with_suffix(".nts")] = (3, "Dec", "30", "19:44")
        completed = []
        def ready(path, number):
            self.assertEqual(self.ftp.calls, 2)
            self.assertTrue(self.target.with_suffix(".nts").exists())
            completed.append((path, number))
        self.run_sync(on_complete=ready)
        self.run_sync(on_complete=ready)
        self.assertEqual(completed, [(self.target.relative_to(self.root), sc.read(self.target)["id"])])

    def test_no_notification_after_incomplete_download(self):
        self.ftp.payload = b"ab"
        events = []
        self.run_sync(on_complete=lambda *_: self.fail("Onvolledige opname gemeld"), on_progress=events.append)
        self.assertEqual(events[0]["received"], 0)
        self.assertIsNone(events[-1])
        self.assertFalse(self.target.with_suffix(".json").exists())

    def test_date(self):
        date = h.recorded(Path("Voorbeeld_20261230_2044.ts"))
        self.assertEqual(str(h.folder(date)), "2026-12-30")
        self.assertEqual(str(h.folder(date, "legacy")), "2026-12/30 Woensdag")
        self.assertIsNone(h.recorded(Path("Film_20260229_2044.ts")))

    def test_repeat_and_later_growth(self):
        self.assertEqual(self.run_sync(), 0)
        self.now = datetime(2027, 1, 1, 1, 2)
        self.assertEqual(self.run_sync(), 0)
        self.assertEqual(self.ftp.calls, 1)
        self.ftp.files[self.source] = (5, "Jan", "01", "00:00")
        self.ftp.payload = b"abcde"
        self.assertEqual(self.run_sync(), 0)
        self.assertEqual(self.target.read_bytes(), b"abcde")
        self.assertEqual(len(list(self.root.rglob("*.ts"))), 1)

    def test_recorded_day_and_layouts(self):
        source = Path("Map/Seizoen/Serie.1_20261222_2044.ts")
        self.ftp.files = {source: (3, "Dec", "22", "20:44")}
        for layout, directory in [("YYYY-MM-DD", "2026-12-22"), ("YYYY/MM/DD", "2026/12/22"),
                                  ("YYYY-MM", "2026-12"), ("flat", ""),
                                  ("legacy", "2026-12/22 Dinsdag/Map/Seizoen")]:
            with self.subTest(layout=layout):
                self.assertEqual(self.run_sync(layout=layout), 0)
                target = self.root / directory / source.name
                self.assertEqual(target.read_bytes(), self.ftp.payload)
                self.assertEqual(sc.read(target)["source"]["path"], str(source))
                self.assertFalse((self.root / ".humax.json").exists())
                target.unlink()
                target.with_suffix(".json").unlink()
        self.assertEqual(self.ftp.calls, 5)

    def test_move_then_delete_and_redownload(self):
        self.ftp.files[self.source.with_suffix(".nts")] = (3, "Dec", "30", "19:44")
        self.run_sync()
        relocated = self.root / "Archief" / "Andere.naam.ts"
        relocated.parent.mkdir()
        for ext in (".ts", ".nts", ".json"):
            self.target.with_suffix(ext).rename(relocated.with_suffix(ext))
        self.assertEqual(self.run_sync(layout="YYYY/MM/DD"), 0)
        self.assertEqual(self.ftp.calls, 2)
        relocated.with_suffix(".nts").unlink()
        self.run_sync()
        self.assertEqual(relocated.with_suffix(".nts").read_bytes(), self.ftp.payload)
        self.assertEqual(self.ftp.calls, 3)
        for ext in (".ts", ".nts", ".json"):
            relocated.with_suffix(ext).unlink()
        self.run_sync()
        self.assertTrue(self.target.exists())
        self.assertEqual(self.ftp.calls, 5)

    def test_colliding_filenames(self):
        self.ftp.files[Path("Andere/Film.ts")] = self.ftp.files[self.source]
        self.run_sync()
        self.run_sync()
        self.assertEqual(self.ftp.calls, 2)
        self.assertEqual(set(sc.managed(self.root)), {"Serie/Film.ts","Andere/Film.ts"})
        self.assertEqual({p.name for p in self.root.rglob("*.ts")}, {"Film.ts", "Film_2.ts"})

    def test_unrelated_json(self):
        self.target.parent.mkdir()
        metadata = self.target.with_suffix(".json")
        metadata.write_text('{"title":"Eigen gegevens"}')
        self.assertEqual(self.run_sync(), 1)
        self.assertEqual(self.ftp.calls, 0)
        self.assertEqual(metadata.read_text(), '{"title":"Eigen gegevens"}')

    def test_unstable(self):
        self.run_sync({})
        self.run_sync({self.source: (2, "Dec", "30", "19:44")})
        self.assertEqual(self.ftp.calls, 0)

    def test_year_in_list(self):
        self.run_sync()
        self.ftp.files[self.source] = (3, "Dec", "30", "2026")
        self.run_sync()
        self.assertEqual(self.ftp.calls, 1)

    def test_smaller_source(self):
        self.run_sync()
        self.ftp.files[self.source] = (2, "Dec", "30", "19:45")
        self.assertEqual(self.run_sync(), 1)
        self.assertEqual(self.target.read_bytes(), b"abc")

    def test_changed_sidecar(self):
        first = self.ftp.files.copy()
        self.ftp.files[self.source.with_suffix(".nts")] = (3, "Dec", "30", "19:44")
        self.run_sync(first)
        self.assertEqual(self.ftp.calls, 0)

    def test_same_size_change(self):
        self.run_sync()
        self.ftp.files[self.source] = (3, "Dec", "30", "19:45")
        self.ftp.payload = b"def"
        self.run_sync()
        self.assertEqual(self.target.read_bytes(), b"def")

    def test_invalid_reply(self):
        with patch.object(self.ftp, "retrbinary", return_value="200 OK"):
            self.run_sync()
        self.assertFalse(self.target.exists())

    def test_very_large_list(self):
        self.ftp.files[self.source] = (18652459008, "Aug", "31", "22:29")
        self.assertEqual(h.listing(self.ftp)[0]["Film.ts"][0], 18652459008)

    def test_short_or_growing(self):
        for self.ftp.payload in (b"ab", b"abcd"):
            self.run_sync()
            self.assertFalse(self.target.exists())
            self.assertFalse(list(self.root.rglob("*.humax-part")))

    def test_after_transfer(self):
        expected = self.ftp.files.copy()
        self.ftp.files[self.source] = (4, "Dec", "30", "19:45")
        with self.assertRaises(h.Changed):
            h.download(self.ftp, self.source, expected, self.target)
        self.assertFalse(self.target.exists())

    def test_deadline(self):
        with patch.object(self.ftp, "retrbinary", side_effect=h.Deadline):
            with self.assertRaises(h.Deadline):
                self.run_sync()
        self.assertFalse(list(self.root.rglob("*.humax-part")))

    def test_disconnect_keeps_previous(self):
        self.run_sync()
        self.ftp.files[self.source] = (6, "Dec", "30", "19:50")

        def disconnected(cmd, callback, size):
            callback(b"123")
            raise ConnectionResetError()

        with patch.object(self.ftp, "retrbinary", side_effect=disconnected):
            with self.assertRaises(ConnectionResetError):
                self.run_sync()
        self.assertEqual(self.target.read_bytes(), b"abc")
        self.assertFalse(list(self.root.rglob("*.humax-part")))
        self.ftp.payload = b"123456"
        self.run_sync()
        self.assertEqual(self.target.read_bytes(), b"123456")

    def test_low_disk_space(self):
        with patch.object(h.shutil, "disk_usage") as disk:
            disk.return_value.free = 1
            with self.assertRaisesRegex(OSError, "Onvoldoende"):
                self.run_sync()
        self.assertEqual(self.ftp.calls, 0)

    def test_outside_window(self):
        with patch.object(h, "datetime") as clock, patch.object(h, "connect") as connect:
            for hour in (0, 2, 12, 23):
                clock.now.return_value = self.now.replace(hour=hour)
                with patch.object(h.sys, "argv", ["humax.py", "--sync"]):
                    with self.assertRaisesRegex(RuntimeError, "Buiten"):
                        h.main()
            connect.assert_not_called()

    def test_symlink_escape(self):
        with tempfile.TemporaryDirectory() as external:
            (self.root / "2026-12-30").symlink_to(external)
            with self.assertRaises(ValueError):
                self.run_sync()
            self.assertEqual(list(Path(external).iterdir()), [])

    def test_conflict(self):
        self.target.parent.mkdir(parents=True)
        self.target.write_bytes(b"eigen")
        self.assertEqual(self.run_sync(), 1)
        self.assertEqual(self.target.read_bytes(), b"eigen")

    def test_no_deletion(self):
        self.run_sync()
        self.ftp.files.clear()
        self.run_sync()
        self.assertEqual(self.target.read_bytes(), b"abc")

    def test_unsafe(self):
        def malformed(cmd, callback):
            callback("-rw-r--r-- 1 root root 1 Dec 30 19:44 ../bad.ts")
            return "226 OK"
        with patch.object(self.ftp, "retrlines", side_effect=malformed):
            with self.assertRaises(ValueError):
                h.listing(self.ftp)

    def test_incomplete_listing(self):
        with patch.object(self.ftp, "retrlines", return_value="200 OK"):
            with self.assertRaises(ValueError):
                h.listing(self.ftp)

    def test_interval_expires_during_download(self):
        self.ftp.files[Path("Serie/Tweede.ts")] = (3, "Dec", "30", "19:45")
        with patch.object(h, "connect", return_value=contextlib.nullcontext(self.ftp)), \
             patch.object(h.time, "monotonic", side_effect=[0, 1, 200, 201]):
            h.sync(None, self.root, self.ftp.files, self.ftp.files, self.now, None, next_check=180)
        self.assertEqual(self.target.read_bytes(), self.ftp.payload)
        self.assertEqual(self.ftp.calls, 1)
