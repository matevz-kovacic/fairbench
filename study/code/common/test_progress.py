"""One Rich task, persistent status and failure reporting without terminal floods."""

import io
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from rich.console import Console
from rich.cells import cell_len
from . import files
from .progress import Reporter


class ProgressTests(unittest.TestCase):
    def test_terminal_redraws_stay_on_one_row_and_leave_the_right_edge_unused(self):
        with tempfile.TemporaryDirectory() as temporary:
            stream = io.StringIO()
            console = Console(file=stream, width=120, force_terminal=True, force_interactive=True,
                              legacy_windows=False, color_system=None, _environ={"TERM": "xterm"})
            reporter = Reporter(temporary, console=console)
            reporter.display.live.auto_refresh = False

            with reporter:
                for width in (120, 40, 80):
                    with self.subTest(width=width):
                        console.width = width
                        stream.seek(0)
                        stream.truncate()
                        reporter.update("measurements", stage="patients", snapshot="2406",
                                        patient="PMID_12345678_" + "long_patient_name_" * 8, completed=1, total=4677)
                        reporter.display.refresh()
                        output = stream.getvalue()
                        self.assertTrue(output.startswith("\r\x1b[2K"))
                        self.assertNotIn("\n", output)
                        visible = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", output).removeprefix("\r")
                        self.assertLessEqual(cell_len(visible), width - 2)
                        self.assertIn("0:00:00", visible)

    def test_bursts_update_status_without_forcing_a_redraw_for_every_patient(self):
        with tempfile.TemporaryDirectory() as temporary:
            reporter = Reporter(temporary, console=Console(file=io.StringIO()))
            reporter.display.live.auto_refresh = False

            with reporter:
                with patch.object(reporter.display, "refresh") as refresh:
                    for index in range(100):
                        reporter.update("initialization", stage="publication date verification", completed=index + 1, total=100)

                    refresh.assert_not_called()
                    self.assertEqual(files.read_json(reporter.path)["completed"], 100)
                    reporter.update("complete")
                    refresh.assert_called_once()

    def test_multiline_metadata_cannot_add_terminal_rows(self):
        with tempfile.TemporaryDirectory() as temporary:
            with Reporter(temporary, console=Console(file=io.StringIO())) as reporter:
                reporter.update("measurements", patient="patient\nsecond line\r\nthird\tpart")
                self.assertEqual(reporter.display.tasks[0].description, "Measurements | patient second line third part")
                self.assertEqual(files.read_json(reporter.path)["patient"], "patient\nsecond line\r\nthird\tpart")

    def test_each_patient_updates_the_same_task_and_durable_status(self):
        with tempfile.TemporaryDirectory() as temporary:
            stream = io.StringIO()

            with Reporter(temporary, console=Console(file=stream, width=160)) as reporter:
                for index in range(100):
                    reporter.update("measurements", snapshot="2406", patient=str(index), completed=index + 1, total=100)

                self.assertEqual(len(reporter.display.tasks), 1)

            status = files.read_json(Path(temporary) / "status.json")
            self.assertEqual((status["snapshot"], status["patient"], status["completed"]), ("2406", "99", 100))
            self.assertLessEqual(len(stream.getvalue().splitlines()), 2)

    def test_failure_before_first_update_is_persisted(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaisesRegex(RuntimeError, "first operation"):
                with Reporter(temporary, console=Console(file=io.StringIO())):
                    raise RuntimeError("first operation")

            self.assertEqual(files.read_json(Path(temporary) / "status.json")["status"], "failed")

    def test_download_updates_keep_snapshot_context_and_one_terminal_task(self):
        with tempfile.TemporaryDirectory() as temporary:
            stream = io.StringIO()

            with Reporter(temporary, console=Console(file=stream, width=220)) as reporter:
                reporter.update("measurements", stage="acquisition", snapshot="hg38_2017-12-12")
                reporter.transfer({"file": "1711_hg38.zip", "status": "retrying", "received_bytes": 2**30,
                                   "total_bytes": 10 * 2**30, "bytes_per_second": 0, "attempt": 2})
                status = files.read_json(Path(temporary) / "status.json")
                self.assertEqual(status["snapshot"], "hg38_2017-12-12")
                self.assertEqual(status["transfer"]["attempt"], 2)
                self.assertIn("1.00/10.00 GiB", reporter.display.tasks[0].description)
                self.assertEqual(len(reporter.display.tasks), 1)
                reporter.transfer({"status": "complete"})
                self.assertNotIn("transfer", reporter.state)

            self.assertLessEqual(len(stream.getvalue().splitlines()), 2)

    def test_denied_status_replace_keeps_reporting_and_recovers_without_waiting(self):
        with tempfile.TemporaryDirectory() as temporary:
            stream = io.StringIO()

            with Reporter(temporary, console=Console(file=stream, width=160)) as reporter:
                reporter.update("measurements", patient="first")

                with patch("common.progress.monotonic", return_value=10) as clock:
                    with patch.object(Path, "replace", side_effect=PermissionError("locked")) as replace:
                        reporter.update("measurements", patient="second")

                        for index in range(100):
                            reporter.update("measurements", patient=str(index))

                        replace.assert_called_once()

                    self.assertEqual(files.read_json(reporter.path)["patient"], "first")
                    self.assertFalse(reporter.path.with_suffix(".json.tmp").exists())
                    self.assertIn("99", reporter.display.tasks[0].description)
                    self.assertIn("STATUS FILE UNAVAILABLE", reporter.display.tasks[0].description)
                    clock.return_value = 16
                    reporter.update("measurements", patient="recovered")

                self.assertEqual(files.read_json(reporter.path)["patient"], "recovered")
                self.assertNotIn("STATUS FILE UNAVAILABLE", reporter.display.tasks[0].description)

            self.assertLessEqual(len(stream.getvalue().splitlines()), 2)

    def test_completion_retries_status_during_cooldown(self):
        with tempfile.TemporaryDirectory() as temporary:
            with Reporter(temporary, console=Console(file=io.StringIO())) as reporter:
                with patch("common.progress.monotonic", return_value=10):
                    with patch.object(Path, "replace", side_effect=PermissionError("locked")):
                        reporter.update("measurements")

                    reporter.update("complete")

                self.assertEqual(files.read_json(reporter.path)["status"], "complete")

    def test_exit_retries_status_during_cooldown(self):
        with tempfile.TemporaryDirectory() as temporary:
            with patch("common.progress.monotonic", return_value=10):
                with Reporter(temporary, console=Console(file=io.StringIO())) as reporter:
                    with patch.object(Path, "replace", side_effect=PermissionError("locked")):
                        reporter.update("measurements", patient="last")

                self.assertEqual(files.read_json(reporter.path)["patient"], "last")

    def test_status_io_errors_do_not_mask_measurement_errors_or_interrupts(self):
        for failure in (RuntimeError("measurement failed"), KeyboardInterrupt()):
            with self.subTest(failure=type(failure).__name__), tempfile.TemporaryDirectory() as temporary:
                with patch.object(Path, "replace", side_effect=PermissionError("locked")):
                    with self.assertRaises(type(failure)) as raised:
                        with Reporter(temporary, console=Console(file=io.StringIO())) as reporter:
                            reporter.update("measurements")
                            raise failure

                self.assertIs(raised.exception, failure)
                self.assertIn("Could not record progress failure", failure.__notes__[0])
                self.assertFalse(reporter.path.with_suffix(".json.tmp").exists())

    def test_failure_retries_status_during_cooldown(self):
        with tempfile.TemporaryDirectory() as temporary:
            with patch("common.progress.monotonic", return_value=10):
                with self.assertRaisesRegex(RuntimeError, "measurement failed"):
                    with Reporter(temporary, console=Console(file=io.StringIO())) as reporter:
                        with patch.object(Path, "replace", side_effect=PermissionError("locked")):
                            reporter.update("measurements")

                        raise RuntimeError("measurement failed")

                self.assertEqual(files.read_json(reporter.path)["status"], "failed")

    def test_transfer_status_io_failure_does_not_abort_download(self):
        with tempfile.TemporaryDirectory() as temporary:
            with Reporter(temporary, console=Console(file=io.StringIO())) as reporter:
                reporter.update("measurements", stage="acquisition")

                with patch.object(Path, "replace", side_effect=PermissionError("locked")):
                    reporter.transfer({"file": "data.zip", "status": "downloading", "received_bytes": 1,
                                       "total_bytes": 2, "bytes_per_second": 1, "attempt": 1})
                    reporter.transfer({"status": "complete"})

                self.assertNotIn("transfer", reporter.state)

            self.assertNotIn("transfer", files.read_json(reporter.path))

    @unittest.skipUnless(os.name == "nt", "Requires Windows file sharing semantics")
    def test_real_windows_read_handle_cannot_abort_progress(self):
        with tempfile.TemporaryDirectory() as temporary:
            with Reporter(temporary, console=Console(file=io.StringIO())) as reporter:
                reporter.update("measurements", patient="first")

                with reporter.path.open("r"):
                    reporter.update("measurements", patient="second")
                    self.assertIsInstance(reporter.status_error, PermissionError)
                    self.assertEqual(files.read_json(reporter.path)["patient"], "first")
                    self.assertFalse(reporter.path.with_suffix(".json.tmp").exists())

                reporter.update("complete")
                self.assertEqual(files.read_json(reporter.path)["status"], "complete")

    def test_result_write_errors_still_propagate_and_clean_temporaries(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "manifest.json"
            files.write_json(path, {"status": "incomplete"})

            with patch.object(Path, "replace", side_effect=PermissionError("locked")):
                with self.assertRaises(PermissionError):
                    files.write_json(path, {"status": "complete"})

            self.assertEqual(files.read_json(path)["status"], "incomplete")
            self.assertFalse(path.with_suffix(".json.tmp").exists())
