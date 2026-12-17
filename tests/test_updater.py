"""The host bridge should launch only the fixed script and never overlap work."""

import unittest
from unittest.mock import patch

from scripts.updater import Updater


class UpdaterTest(unittest.TestCase):
    @patch("scripts.updater.revision", side_effect=["abc1234", "abc1234", "def5678"])
    @patch("scripts.updater.subprocess.Popen")
    def test_single_flight_and_revision(self, launch, revision):
        updater = Updater()
        self.assertEqual(updater.request(b"status\n")["state"], "ready")
        updater.request(b"upgrade other\n")
        launch.assert_not_called()
        launch.return_value.poll.return_value = None
        for _ in range(2):
            self.assertEqual(updater.request(b"upgrade\n")["state"], "running")
        launch.assert_called_once()
        self.assertEqual(launch.call_args.args, (["./upgrade.sh"],))
        launch.return_value.poll.return_value = launch.return_value.returncode = 0
        self.assertEqual(updater.request(b"status\n"), {"state": "updated", "revision": "def5678"})

    @patch("scripts.updater.revision", return_value="abc1234")
    @patch("scripts.updater.subprocess.Popen")
    def test_failure_requires_host_review(self, launch, revision):
        updater = Updater()
        updater.request(b"upgrade\n")
        launch.return_value.poll.return_value = launch.return_value.returncode = 1
        self.assertEqual(updater.request(b"upgrade\n")["state"], "failed")
        launch.assert_called_once()
