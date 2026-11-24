"""Check local ownership of transcript conversion and inspection intermediates."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from . import transcripts
from ..adapters import java, staging
from ..dataset_inspection import semantic_checks


class TranscriptCleanupTests(unittest.TestCase):
    def test_conversion_removes_partial_files_on_each_worker_failure(self):
        for failing_worker in ("DumpTranscripts", "BuildTranscriptDatabase"):
            with self.subTest(worker=failing_worker), tempfile.TemporaryDirectory() as directory:
                work = Path(directory)
                source = work / "source.ser"
                source.write_bytes(b"source")
                artifact = {"id": "transcripts", "role": "transcripts", "component": "hg38", "release": "test",
                            "writing_version": "0.24", "files": [staging.file_record(source)]}
                error = KeyboardInterrupt("worker interrupted")

                def run(engine, reader, worker, arguments, workspace, label):
                    Path(arguments[1]).write_bytes(b"partial")
                    if worker == failing_worker:
                        raise error

                with patch.object(java, "run", side_effect=run), self.assertRaises(KeyboardInterrupt) as caught:
                    transcripts.rebuild(artifact, {}, {"work": work})
                self.assertIs(caught.exception, error)
                self.assertFalse((work / "transcripts.dump").exists())
                self.assertFalse((work / "native/test_hg38/source.ser.tmp").exists())
                self.assertEqual(source.read_bytes(), b"source")

    def test_inspector_removes_both_readings_after_mismatch(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            artifact = {"id": "transcripts", "operation": "transcript_rebuild", "files": [{"path": "normalized.ser"}],
                        "source": {"writing_version": "0.24", "files": [{"path": "original.ser"}]}, "declared_defaults": []}

            def run(engine, reader, worker, arguments, workspace, label):
                Path(arguments[1]).write_text("T\t" + reader + "\n# end\t1\tcomplete\n", encoding="utf-8")

            with patch.object(java, "run", side_effect=run), self.assertRaisesRegex(ValueError, "contents changed"):
                semantic_checks._transcripts(artifact, {}, {"work": work})
            self.assertEqual(list(work.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
