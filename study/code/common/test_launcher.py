"""Working-tree changes cannot alter a frozen experiment or its resume."""

import tempfile
import json
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch

from scripts import run_exomiser_study as launcher


class LauncherTests(unittest.TestCase):
    def test_old_frozen_contract_is_rejected_before_execution(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / "freeze.json").write_text(json.dumps({"schema": 1, "files": {}}))

            with patch.object(launcher, "execute") as execute:
                with self.assertRaisesRegex(ValueError, "predates signed phenotype inputs"):
                    launcher.verify(directory)
                execute.assert_not_called()

    def test_default_command_uses_profile_data_and_dated_results(self):
        settings = {"data_root": launcher.ROOT / "data", "study_date": date(2026, 10, 23)}
        frozen = launcher.ROOT / "results" / "exomiser" / "2026-10-23" / "implementation"

        with (patch.object(launcher.configuration, "read_settings", return_value=settings),
              patch.object(launcher, "freeze", return_value=frozen) as freeze,
              patch.object(launcher, "execute", return_value=0) as execute):
            self.assertEqual(launcher.main([]), 0)

        freeze.assert_called_once_with(launcher.ROOT, frozen.parent)
        command, directory = execute.call_args.args
        self.assertEqual(directory, frozen)
        self.assertEqual(command[command.index("--data-root") + 1], str(settings["data_root"]))
        self.assertEqual(command[command.index("--results") + 1], str(frozen.parent))

    def test_container_interrupt_is_forwarded_to_the_child_process_group(self):
        process = Mock(pid=123)
        process.poll.return_value = None
        process.wait.side_effect = [KeyboardInterrupt, 130]
        operating_system = Mock(name="posix")
        operating_system.name = "posix"

        with (patch.object(launcher.subprocess, "Popen", return_value=process) as start,
              patch.object(launcher, "os", operating_system)):
            self.assertEqual(launcher.execute(["python", "-m", "exomiser"], Path("frozen")), 130)

        self.assertTrue(start.call_args.kwargs["start_new_session"])
        operating_system.killpg.assert_called_once_with(123, launcher.signal.SIGINT)
        process.kill.assert_not_called()

    def test_console_interrupt_allows_child_cleanup_to_finish(self):
        process = Mock()
        process.wait.side_effect = [KeyboardInterrupt, 130]

        with patch.object(launcher.subprocess, "Popen", return_value=process):
            self.assertEqual(launcher.execute(["python", "-m", "exomiser"], Path("frozen")), 130)

        self.assertEqual(process.wait.call_count, 2)
        process.kill.assert_not_called()
        process.terminate.assert_not_called()

    def test_resume_reuses_verified_code_despite_changes_in_the_working_tree(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "source"

            for name in launcher.PACKAGES:
                (source / name).mkdir(parents=True)
                (source / name / "__init__.py").write_text("VALUE = 1\n")
                (source / name / "test_unused.py").write_text("not copied")

            results = Path(temporary) / "results"
            frozen = launcher.freeze(source, results)
            (source / "common" / "__init__.py").write_text("VALUE = 2\n")
            self.assertEqual(launcher.freeze(source, results), frozen)
            self.assertEqual((frozen / "common" / "__init__.py").read_text(), "VALUE = 1\n")
            self.assertFalse((frozen / "common" / "test_unused.py").exists())
            (frozen / "common" / "__init__.py").write_text("tampered")

            with self.assertRaisesRegex(ValueError, "changed"):
                launcher.freeze(source, results)
