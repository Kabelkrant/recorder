from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import start


class StartupTests(unittest.TestCase):
    def test_storage_and_device_groups(self):
        config = Path("/config")
        gids = {config: 12345, Path("/dev/dri/renderD128"): 107, Path("/dev/dri/card0"): 44}
        with patch.object(start, "os") as system, patch.object(Path, "exists", return_value=True), \
             patch.object(Path, "stat", autospec=True) as stat:
            system.getuid.return_value = 0
            system.getgroups.return_value = [0, 23456, 44]
            stat.side_effect = lambda path: SimpleNamespace(st_uid=12345, st_gid=gids[path])
            start.use_config_owner(config)
            system.setgroups.assert_called_once_with([44, 107, 23456])
            system.setgid.assert_called_once_with(12345)
            system.setuid.assert_called_once_with(12345)

    def test_explicit_user_keeps_groups(self):
        with patch.object(start, "os") as system:
            system.getuid.return_value = 12345
            start.use_config_owner(Path("/config"))
            system.setgroups.assert_not_called()
            system.setgid.assert_not_called()
            system.setuid.assert_not_called()

    def test_refuse_root_owner(self):
        with patch.object(start, "os") as system, patch.object(Path, "stat") as stat:
            system.getuid.return_value = 0
            stat.return_value.st_uid = 0
            with self.assertRaisesRegex(SystemExit, "gewone gebruiker"):
                start.use_config_owner(Path("/config"))
            system.setgroups.assert_not_called()

    def test_access_error_identifies_missing_rights(self):
        with patch.object(start.os, "access", side_effect=[True, False, False]):
            with self.assertRaisesRegex(SystemExit, "/data: schrijven, betreden niet toegestaan .*UID="):
                start.check_access(Path("/data"))
