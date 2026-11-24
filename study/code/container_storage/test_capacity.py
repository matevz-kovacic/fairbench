"""Physical host limits and cancellation before exporting a stopped writer."""

import os
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from . import capacity, process
from .layout import Layout


class CapacityTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.layout = Layout(data=self.root / "data", results=self.root / "results", project=self.root / "host")

        for path in (self.layout.project, self.layout.data, self.layout.results):
            path.mkdir()

    def test_physical_host_shortage_stops_even_with_a_large_virtual_disk(self):
        def usage(path):
            return SimpleNamespace(free=2**30 if path == self.layout.project else 800 * 2**30)

        with patch.object(capacity.shutil, "disk_usage", side_effect=usage):
            with self.assertRaisesRegex(RuntimeError, "Storage reserve reached.*host"):
                capacity.check("exomiser", self.layout)

    def test_full_linux_volume_stops_even_when_host_has_space(self):
        def usage(path):
            return SimpleNamespace(free=800 * 2**30 if path == self.layout.project else 2**30)

        with patch.object(capacity.shutil, "disk_usage", side_effect=usage):
            with self.assertRaisesRegex(RuntimeError, "Storage reserve reached.*data"):
                capacity.check("exomiser", self.layout)

    def test_missing_host_mount_does_not_fall_back_to_virtual_disk(self):
        self.layout.project.rmdir()

        with self.assertRaisesRegex(RuntimeError, "host project mount"):
            capacity.check("exomiser", self.layout)

    def test_startup_shortage_never_launches_a_worker(self):
        def check():
            raise RuntimeError("low storage")

        with patch.object(process.subprocess, "Popen") as start:
            with self.assertRaisesRegex(RuntimeError, "low storage"):
                process.execute("exomiser", [], check=check)

        start.assert_not_called()

    @unittest.skipUnless(os.name == "posix", "Docker process groups")
    def test_runtime_shortage_stops_worker_and_allows_its_finally_to_finish(self):
        ready, closed = self.root / "ready", self.root / "closed"
        script = (
            "import sys, time\nfrom pathlib import Path\n"
            "try:\n"
            "    Path(sys.argv[1]).touch()\n"
            "    while True: time.sleep(0.05)\n"
            "finally:\n"
            "    Path(sys.argv[2]).write_text('saved')\n"
        )
        launched = []
        real_start = subprocess.Popen

        def start(command, **options):
            child = real_start([sys.executable, "-c", script, str(ready), str(closed)],
                               start_new_session=True, stderr=subprocess.DEVNULL)
            launched.append(child)

            return child

        def check():
            if ready.exists():
                raise RuntimeError("low storage")

        with patch.object(process.subprocess, "Popen", side_effect=start), patch.object(process, "CHECK_INTERVAL", 0.05):
            with self.assertRaisesRegex(RuntimeError, "low storage"):
                process.execute("exomiser", [], check=check)

        self.assertEqual(closed.read_text(), "saved")
        self.assertEqual(launched[0].returncode, -signal.SIGINT)


if __name__ == "__main__":
    unittest.main()
