import contextlib
from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import humax as h


class Fake:
    def __init__(self):
        self.payload = b"abc"
        self.files = {Path("Serie/Film.ts"): (3, "Dec", "30", "19:44")}
        self.calls = 0

    def cwd(self, path):
        pass

    def retrlines(self, cmd, callback):
        for path, (size, m, d, t) in self.files.items():
            callback(f"-rw-r--r-- 1 root root {size} {m} {d} {t} {path.name}")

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
        self.target = self.root / "2026-12/30 Woensdag/Serie/Film.ts"
        self.now = datetime(2026, 12, 31, 1, 1)

    def run_sync(self, first=None):
        files = self.ftp.files
        with patch.object(h, "connect", return_value=contextlib.nullcontext(self.ftp)):
            return h.sync(None, self.root, files if first is None else first,
                          files, self.now, h.time.time() + 3600)

    def test_date(self):
        date = h.recorded(Path("Voorbeeld_20261230_2044.ts"))
        self.assertEqual(str(h.folder(date)), "2026-12/30 Woensdag")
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
            (self.root / "2026-12").symlink_to(external)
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
        self.ftp.files = {Path("x"): (1, "Dec", "30", "19:44")}
        with patch.object(self.ftp, "retrlines", side_effect=lambda c, cb:
                          cb("-rw-r--r-- 1 root root 1 Dec 30 19:44 ../bad.ts")):
            with self.assertRaises(ValueError):
                h.listing(self.ftp)
