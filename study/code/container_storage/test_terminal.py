"""Exercise input echo, terminal resizing and Ctrl+C with real Linux PTYs."""

import errno
import io
import os
import re
import select
import subprocess
import sys
import unittest
from time import monotonic

from rich.cells import cell_len

from . import terminal


@unittest.skipUnless(os.name == "posix", "Docker terminal semantics")
class TerminalTests(unittest.TestCase):
    def setUp(self):
        import pty

        self.master, slave = pty.openpty()
        self.addCleanup(os.close, self.master)
        self.stream = os.fdopen(slave, "r")
        self.addCleanup(self.stream.close)

    def test_echo_is_disabled_signals_remain_enabled_and_attributes_are_restored(self):
        import termios

        descriptor = self.stream.fileno()
        original = termios.tcgetattr(descriptor)
        original[3] |= termios.ECHO | termios.ECHONL | termios.ISIG
        termios.tcsetattr(descriptor, termios.TCSANOW, original)

        with self.assertRaisesRegex(RuntimeError, "worker failed"):
            with terminal.quiet_input(self.stream):
                current = termios.tcgetattr(descriptor)
                self.assertFalse(current[3] & (termios.ECHO | termios.ECHONL))
                self.assertTrue(current[3] & termios.ISIG)
                raise RuntimeError("worker failed")

        self.assertEqual(termios.tcgetattr(descriptor), original)

    def test_redirected_input_is_unchanged(self):
        stream = io.StringIO("batch input")

        with terminal.quiet_input(stream):
            self.assertEqual(stream.read(), "batch input")

    def test_rich_progress_ignores_echo_resizes_and_exits_on_control_c(self):
        import fcntl
        import termios

        descriptor = self.stream.fileno()
        termios.tcsetwinsize(descriptor, (25, 120))

        def controlling_terminal():
            os.setsid()
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)

        script = """import tempfile, time
from common.progress import Reporter
from container_storage.terminal import quiet_input
try:
    with quiet_input(), tempfile.TemporaryDirectory() as directory:
        with Reporter(directory) as reporter:
            reporter.update('initialization', stage='extract original database: 2406_hg19/2406_hg19_variants.mv.db')
            while True:
                time.sleep(0.05)
except KeyboardInterrupt:
    raise SystemExit(130)
"""
        child = subprocess.Popen([sys.executable, "-B", "-c", script], stdin=descriptor, stdout=descriptor,
                                 stderr=descriptor, preexec_fn=controlling_terminal,
                                 env={**os.environ, "TERM": "xterm"})
        output = bytearray()

        try:
            initial = self.read_until(child, output, lambda: b"Initialization" in output)
            self.assertTrue(initial, output.decode(errors="replace"))
            typed = b"unrequested_terminal_input_" * 8
            os.write(self.master, typed + b"\r")
            termios.tcsetwinsize(descriptor, (25, 80))
            output.clear()
            resized = self.read_until(child, output, lambda: output.count(b"\r\x1b[2K") >= 3)
            self.assertTrue(resized, output.decode(errors="replace"))
            self.assertNotIn(b"unrequested_terminal_input", output)
            self.assertNotIn(b"\n", output)
            frames = output.decode().split("\r\x1b[2K")[1:-1]

            for frame in frames:
                visible = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", frame)
                self.assertLessEqual(cell_len(visible), 78)

            os.write(self.master, b"\x03")
            self.assertEqual(child.wait(timeout=5), 130)

        finally:
            if child.poll() is None:
                child.kill()
                child.wait()

    def read_until(self, child, output, condition):
        deadline = monotonic() + 5

        while monotonic() < deadline and child.poll() is None:
            if not select.select([self.master], [], [], 0.05)[0]:
                continue

            try:
                output.extend(os.read(self.master, 65536))

            except OSError as error:
                if error.errno != errno.EIO:
                    raise

                break

            if condition():
                return True

        return False


if __name__ == "__main__":
    unittest.main()
