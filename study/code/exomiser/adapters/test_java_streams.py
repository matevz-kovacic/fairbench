"""Exercise streamed worker output, including failures on each side of the pipe."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

from . import java


class WorkerStreamTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.workspace = {"work": root / "work", "reports": root / "reports"}
        for path in self.workspace.values():
            path.mkdir()

    def test_binary_stdout_is_consumed_and_stderr_is_kept_separate(self):
        command = [sys.executable, "-c", "import sys; sys.stderr.write('diagnostic'); sys.stdout.buffer.write(bytes(range(256)))"]
        value = java.consume_output(command, self.workspace, "worker", lambda stream: stream.read())
        self.assertEqual(value, bytes(range(256)))
        self.assertEqual((self.workspace["reports"] / "worker.log").read_text(), "diagnostic")
        self.assertEqual(list(self.workspace["work"].iterdir()), [])

    def test_reader_failure_stops_a_writer_before_it_can_block(self):
        error = ValueError("comparison found a difference")

        def refuse(stream):
            raise error

        command = [sys.executable, "-c", "import sys; data=b'x'*65536\nwhile True: sys.stdout.buffer.write(data); sys.stdout.buffer.flush()"]
        with self.assertRaises(ValueError) as caught:
            java.consume_output(command, self.workspace, "worker", refuse)
        self.assertIs(caught.exception, error)
        record = json.loads((self.workspace["reports"] / "worker.command.json").read_text())
        self.assertIsNotNone(record["exit"])
        self.assertNotEqual(record["exit"], 0)

    def test_worker_failure_is_not_hidden_by_readable_stdout(self):
        command = [sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'partial'); sys.exit(7)"]
        with self.assertRaisesRegex(ValueError, "native_process_failed"):
            java.consume_output(command, self.workspace, "worker", lambda stream: stream.read())

    def test_pipe_writer_failure_preserves_its_diagnostic_and_stops_reader(self):
        left = [sys.executable, "-c", "import time; time.sleep(60)"]
        right = [sys.executable, "-c", "import sys; sys.stderr.write('invalid allele payload'); sys.exit(3)"]

        with self.assertRaises(ValueError) as caught:
            java.pipe(left, right, self.workspace, "migration")

        context = caught.exception.args[0]["context"]
        self.assertEqual(context["exit_codes"][1], 3)
        self.assertNotEqual(context["exit_codes"][0], 0)
        self.assertIn("invalid allele payload", context["writer_detail"])
        self.assertTrue(Path(context["writer_log"]).is_file())
        self.assertTrue(Path(context["reader_log"]).is_file())

    def test_pipe_reader_failure_preserves_its_diagnostic_and_stops_writer(self):
        left = [sys.executable, "-c", "import sys; sys.stderr.write('cannot read source'); sys.exit(7)"]
        right = [sys.executable, "-c", "import time; time.sleep(60)"]

        with self.assertRaises(ValueError) as caught:
            java.pipe(left, right, self.workspace, "migration")

        context = caught.exception.args[0]["context"]
        self.assertEqual(context["exit_codes"][0], 7)
        self.assertIsNotNone(context["exit_codes"][1])
        self.assertIn("cannot read source", context["reader_detail"])


if __name__ == "__main__":
    unittest.main()
