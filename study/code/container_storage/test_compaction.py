"""Keep optional host maintenance separate from running experiments."""

from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from . import compaction


class CompactionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.disk = Path(temporary.name) / "docker_data.vhdx"
        self.disk.write_bytes(b"fixture")

    def test_active_container_prevents_docker_shutdown_and_compaction(self):
        replies = ["npipe:////./pipe/dockerDesktopLinuxEngine", "Docker Desktop", "running-container"]

        with patch.object(compaction, "_disk", return_value=self.disk), \
                patch.object(compaction, "_command", side_effect=replies) as command, \
                patch.object(compaction.virtual_disk, "compact") as compact:
            with self.assertRaisesRegex(ValueError, "Containers are running"):
                compaction.run()

        self.assertEqual(command.call_count, 3)
        compact.assert_not_called()

    def test_remote_engine_is_rejected_before_checking_or_stopping_it(self):
        with patch.dict(compaction.os.environ, {"DOCKER_HOST": "tcp://example.org:2376"}), \
                patch.object(compaction, "_command") as command:
            with self.assertRaisesRegex(ValueError, "local Docker Desktop"):
                compaction._idle()

        command.assert_not_called()

    def test_non_windows_host_is_rejected_without_running_commands(self):
        with patch.object(compaction.sys, "platform", "linux"), patch.object(compaction, "_command") as command:
            with self.assertRaisesRegex(ValueError, "Windows"):
                compaction.run(self.disk)

        command.assert_not_called()

    def test_missing_disk_is_rejected_before_docker_shutdown(self):
        self.disk.unlink()

        with patch.object(compaction.sys, "platform", "win32"), patch.object(compaction, "_command") as command:
            with self.assertRaisesRegex(ValueError, "disk not found"):
                compaction.run(self.disk)

        command.assert_not_called()

    def test_success_stops_releases_compacts_and_restarts_in_order(self):
        events = []

        with patch.object(compaction, "_command", side_effect=lambda arguments, **options: events.append(arguments)), \
                patch.object(compaction.virtual_disk, "compact", side_effect=lambda path: events.append(["compact", path])), \
                redirect_stdout(io.StringIO()):
            compaction._compact(self.disk)

        self.assertEqual(events, [["docker", "desktop", "stop", "--timeout", "120"],
                                  ["wsl", "--terminate", "docker-desktop"], ["compact", self.disk],
                                  ["docker", "desktop", "start", "--timeout", "120"]])

    def test_failed_disk_release_never_compacts_and_still_restarts_docker(self):
        with patch.object(compaction, "_command", side_effect=["", RuntimeError("release failed"), ""]) as command, \
                patch.object(compaction.virtual_disk, "compact") as compact:
            with self.assertRaisesRegex(RuntimeError, "release failed"):
                compaction._compact(self.disk)

        compact.assert_not_called()
        self.assertEqual(command.call_args.args[0][:3], ["docker", "desktop", "start"])

    def test_compaction_failure_restarts_docker_and_preserves_primary_error(self):
        failure = OSError("compaction failed")

        with patch.object(compaction, "_command", return_value="") as command, \
                patch.object(compaction.virtual_disk, "compact", side_effect=failure), redirect_stdout(io.StringIO()):
            with self.assertRaises(OSError) as caught:
                compaction._compact(self.disk)

        self.assertIs(caught.exception, failure)
        self.assertEqual(command.call_args.args[0][:3], ["docker", "desktop", "start"])

    def test_restart_failure_does_not_hide_compaction_failure(self):
        failure = OSError("compaction failed")

        with patch.object(compaction, "_command", side_effect=["", "", RuntimeError("restart failed")]), \
                patch.object(compaction.virtual_disk, "compact", side_effect=failure), redirect_stdout(io.StringIO()):
            with self.assertRaises(OSError) as caught:
                compaction._compact(self.disk)

        self.assertIs(caught.exception, failure)
        self.assertIn("restart failed", caught.exception.__notes__[0])


if __name__ == "__main__":
    unittest.main()
