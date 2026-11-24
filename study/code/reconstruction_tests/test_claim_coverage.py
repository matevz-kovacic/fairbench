"""Coverage must fail on stale prose, unmapped displays and missing dispatch."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

HERE = Path(__file__).resolve().parents[1]
MODULE = HERE.parent / "release_tools/claim_coverage.py"
if not MODULE.is_file():
    MODULE = HERE / "release_tools/claim_coverage.py"
spec = importlib.util.spec_from_file_location("claim_coverage", MODULE)
coverage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(coverage)


class CoverageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.paper = self.root/"paper.tex"
        self.paper.write_text(r"\section{Results}\label{tab:result}\input{table.tex}" + "\n", encoding="utf-8")
        (self.root/"runner.py").write_text("pass\n", encoding="utf-8")
        self.spec = dict(documents=dict(main=dict(path="paper.tex", inventory=coverage.document_inventory(self.paper))),
            commands=dict(main=dict(shell="run main", implementation=["runner.py"], fresh_dispatch="tested")),
            claims=[dict(id="C01", summary="Accuracy", kind="empirical", commands=["main"], verification="Recalculate ranks",
                         labels=["main:tab:result"], assets=["main:table.tex"])])

    def tearDown(self):
        self.temp.cleanup()

    def inspect(self):
        path = self.root/"spec.json"
        path.write_text(json.dumps(self.spec), encoding="utf-8")
        return coverage.inspect(self.root,path)

    def test_complete_mapping(self):
        self.assertEqual(self.inspect()["status"],"passed")

    def test_changed_prose_invalidates_review(self):
        with self.paper.open("a", encoding="utf-8") as stream:
            stream.write("New strong claim.\n")
        self.assertIn("Manuscript changed", self.inspect()["manuscript_problems"][0])

    def test_unmapped_display_is_reported(self):
        self.spec["claims"][0]["assets"] = []
        self.assertIn("Unmapped display", self.inspect()["manuscript_problems"][0])

    def test_old_reader_is_not_a_fresh_producer(self):
        self.spec["commands"]["main"]["fresh_dispatch"] = "saved_evidence_only"
        self.assertEqual(self.inspect()["groups_with_command_gaps"],1)

    def test_absent_implementation_fails(self):
        self.spec["commands"]["main"]["implementation"] = ["not_exported.py"]
        self.assertEqual(self.inspect()["status"],"incomplete")

    def test_claim_without_validator_fails(self):
        self.spec["claims"][0]["verification"] = ""
        self.assertEqual(self.inspect()["status"],"incomplete")

    def test_macro_argument_not_a_missing_input(self):
        self.paper.write_text(r"\newcommand{\display}[1]{\input{#1}}" + "\n% \\label{not-real}\n", encoding="utf-8")
        inventory = coverage.document_inventory(self.paper)
        self.assertEqual(inventory["inputs"],[])
        self.assertEqual(inventory["labels"],[])


if __name__ == "__main__":
    unittest.main()
