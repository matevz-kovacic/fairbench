"""Offline report refresh, paired scoring rules and failure recovery."""

import importlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from common import files
from original_benchmarks import metrics, reports
from original_benchmarks.exomiser import test_measurement as exomiser_fixture
from original_benchmarks.exomiser.measurement import ranking as exomiser_ranking
from original_benchmarks.phen2gene.measurement import scoring, summary
from original_benchmarks.phen2gene.reporting.test_reporting import fixture as phen2gene_fixture


SYSTEMS = ("exomiser", "phen2gene", "lirical", "phen2disease")


class RankingTests(unittest.TestCase):
    def test_ten_highest_ties_and_tie_crossing_cutoff(self):
        for system in ("lirical", "phen2disease"):
            ranking = importlib.import_module("original_benchmarks." + system + ".measurement.ranking")
            tied = ranking.rank({str(i): 1.0 for i in range(10)}, "9")
            metrics.validate_rank(tied)
            self.assertEqual([metrics.success(tied, k) for k in (1, 3, 10)], [0.1, 0.3, 1.0])
            self.assertEqual(metrics.success(tied, 1, "worst"), 0.0)
            self.assertEqual(metrics.success(tied, 1, "best"), 1.0)
            boundary = ranking.rank({"a": 3, "b": 2, "c": 1, "d": 1, "e": 1, "f": 1}, "f")
            self.assertEqual(metrics.success(boundary, 3), 0.25)
            self.assertEqual(metrics.success(boundary, 1), 0.0)
            self.assertEqual(metrics.success(ranking.rank({}, "missing"), 10), 0.0)

    def test_exomiser_preserves_author_rounding_and_worst_tie_rank(self):
        document = [{"geneIdentifier": {"geneId": str(i)}, "geneSymbol": str(i), "combinedScore": .5 + i * 1e-8}
                    for i in range(10)]
        rows = exomiser_ranking.native(document)
        self.assertEqual({row["rank"] for row in rows}, {10})
        self.assertEqual({row["score"] for row in rows}, {.5})

    def test_phen2gene_retains_author_order_and_median_endpoint(self):
        scores = {i: (str(i), 1.0, "fixture") for i in range(10)}
        result = scoring.ranks(scores, "9", [set(map(str, range(10)))] * 10)
        self.assertEqual(result["paper_rank"], 10)
        self.assertEqual((result["paper_tie_best"], result["paper_tie_worst"]), (1, 10))

    def test_invalid_tie_evidence_is_rejected_before_reporting(self):
        ranking = importlib.import_module("original_benchmarks.lirical.measurement.ranking")
        result = ranking.rank({"a": 1, "b": 1}, "a")
        result["tie_count"] = 1

        with self.assertRaisesRegex(ValueError, "Inconsistent"):
            metrics.validate_rank(result)

    def test_unknown_policy_and_invalid_threshold_do_not_become_missing_target_failures(self):
        result = {"present": False}

        with self.assertRaises(ValueError):
            metrics.success(result, 1, "unknown")

        with self.assertRaises(ValueError):
            metrics.success(result, 0)


class ReportTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def prepare(self, system):
        module = importlib.import_module("original_benchmarks." + system + ".reporting")

        if system == "exomiser":
            fixture = exomiser_fixture.MeasurementTests()
            fixture.setUp()
            self.addCleanup(fixture.doCleanups)
            result = fixture.run_measurement()
            module.run(fixture.resources, result, fixture.settings, fixture.study)
            directory = result.directory
            files.remove_tree(fixture.settings.directories.system, root=fixture.settings.directories.data)

        else:
            directory = self.root / system
            directory.mkdir()

            if system == "phen2gene":
                records, plan, inputs, invocation = phen2gene_fixture()
                values = {"summary": summary.create(records, inputs, plan), "plan": plan,
                          "patients": inputs, "invocation": invocation, "datasets": {"states": []}}

            else:
                records, values = self.paired_fixture(system)

            for name, value in values.items():
                files.write_json(directory / (name + ".json"), value)

            (directory / "measurements.jsonl").write_text("\n".join(json.dumps(row) for row in records), encoding="utf-8")
            (directory / "implementation.zip").write_bytes(b"test fixture only")
            (directory / "publication").mkdir()
            (directory / "publication/publication-evidence.zip").write_bytes(b"immutable evidence fixture")
            files.write_json(directory / "publication/artifact-receipts.json", [])
            reports.provenance(directory, system)
            module.render(directory)

        files.write_json(directory / "complete.json", {
            "status": "complete", "summary_sha256": files.digest(directory / "summary.json"),
            "publication_manifest_sha256": files.digest(directory / "publication/manifest.json"),
            "system_data_removed": True,
        })

        return directory, module

    def paired_fixture(self, system):
        ranking = importlib.import_module("original_benchmarks." + system + ".measurement.ranking")
        components = {"ontology": {"date": "2010-01-01", "date_basis": "fixture", "url": "https://example.invalid",
                                   "git_blob_sha1": "a" * 40}}
        state = {"id": "fixture-state", "components": components}
        records, jobs = [], []

        for i in range(2):
            arms = {name: {"gene": ranking.rank({"1": score, "2": 1.0}, "1"),
                           "disease": ranking.rank({"OMIM:1": score, "OMIM:2": 1.0}, "OMIM:1")}
                    for name, score in (("rebuilt_reference", 2.0), ("historical", 0.0))}

            if system == "lirical":
                for arm in arms.values():
                    arm["disease"]["native_rank"] = arm["disease"]["rank"]

            row = {"patient_id": str(i), "cohort": "fixture", "gene_symbol": "GENE", "gene_id": "1", "disease_id": "OMIM:1",
                   "pmid": str(i + 1), "doi": None, "stratum": "unresolved", "stratum_basis": "fixture", "date_basis": "fixture",
                   "publication": {"lower": "2011-01-01", "upper": "2011-01-01"}, "exclusion": None,
                   "component_age_days": {"ontology": 365}, "software_test_only": True, "arms": arms}
            records.append(row)
            jobs.append({"patient": {"patient_id": row["patient_id"], "input_sha256": "b" * 64},
                         "exclusion": None, "state": state})

        catalogue = {"paper": {"doi": "fixture"}, "published_counts": {}}
        values = {"plan": {"jobs": jobs, "dry_run": True}, "summary": {"status": "software_validation",
                  "original_entries": 2, "selected_entries": 2, "paired_entries": 2, "historical_states": 1},
                  "patients": {}, "datasets": {}, "reference": {}, "engine": {}, "invocation": {"catalogue": catalogue}}

        return records, values

    def test_all_four_refresh_without_inputs_and_keep_measurements_unchanged(self):
        for system in SYSTEMS:
            with self.subTest(system=system):
                directory, module = self.prepare(system)
                inputs = {path.name: files.digest(path) for path in directory.iterdir()
                          if path.is_file() and path.name not in ("report.html", "complete.json")}
                tables = {path.name: path.read_bytes() for path in (directory / "publication").glob("*.csv")}

                with patch("subprocess.Popen", side_effect=AssertionError("Report-only mode launched a process")):
                    module.regenerate(directory)
                    module.regenerate(directory)

                self.assertEqual(tables, {path.name: path.read_bytes() for path in (directory / "publication").glob("*.csv")})
                self.assertTrue(all(files.digest(directory / name) == digest for name, digest in inputs.items()))
                completed = files.read_json(directory / "complete.json")
                self.assertEqual(completed["publication_manifest_sha256"], files.digest(directory / "publication/manifest.json"))
                self.assertTrue(files.read_json(directory / "publication/reporting.json")["measurements_reused"])
                self.assertEqual(files.read_json(directory / "publication/scoring-policy.json"), metrics.policy(system))
                self.assertFalse(list(directory.glob(".report-*")))

    def test_incomplete_study_and_modified_inputs_are_rejected(self):
        directory, module = self.prepare("phen2gene")
        original = (directory / "report.html").read_bytes()
        (directory / "plan.json").write_text("{}")

        with self.assertRaisesRegex(ValueError, "Retained report input changed"):
            module.regenerate(directory)

        self.assertEqual((directory / "report.html").read_bytes(), original)
        (directory / "complete.json").unlink()

        with self.assertRaisesRegex(ValueError, "completed study"):
            module.regenerate(directory)

    def test_lirical_primary_retains_native_rank_for_ties_in_both_conditions(self):
        from original_benchmarks.lirical.reporting import analysis

        records, values = self.paired_fixture("lirical")

        for row in records:
            for arm in row["arms"].values():
                arm["disease"].update(score=1.0, rank=1, best=1, worst=2, tie_count=2, native_rank=2)

        analysis.validate(records, values["plan"])
        calculated = analysis.calculate(records, values["plan"])
        top1 = next(row for row in calculated["primary"] if row["top_k"] == 1)
        sensitivity = next(row for row in calculated["comparisons"]
                           if row["top_k"] == 1 and row["subset"] == "all_eligible" and row["tie_policy"] == "tie_average")
        self.assertEqual((top1["reference_percent"], top1["historical_percent"]), (0.0, 0.0))
        self.assertEqual((sensitivity["reference_percent"], sensitivity["historical_percent"]), (50.0, 50.0))
        self.assertTrue(top1["author_tie_rule_verified"])
        self.assertFalse(sensitivity["author_tie_rule_verified"])
        records[0]["arms"]["historical"]["disease"].pop("native_rank")

        with self.assertRaisesRegex(ValueError, "original LIRICAL rank"):
            analysis.validate(records, values["plan"])

    def test_render_failure_does_not_replace_existing_report(self):
        directory, _ = self.prepare("phen2gene")
        previous = {name: (directory / name).read_bytes() for name in ("report.html", "complete.json", "publication/manifest.json")}

        def fail(work):
            (work / "report.html").write_text("partial")
            raise RuntimeError("render failed")

        with self.assertRaisesRegex(RuntimeError, "render failed"):
            reports.refresh(directory, "phen2gene", fail)

        self.assertEqual(previous, {name: (directory / name).read_bytes() for name in previous})
        self.assertFalse(list(directory.glob(".report-*")))

    def test_publish_failure_restores_complete_previous_package(self):
        directory, module = self.prepare("phen2gene")
        previous = {name: (directory / name).read_bytes() for name in ("report.html", "complete.json", "publication/manifest.json")}
        replace = Path.replace

        def fail(source, target):
            if source.name == "report.html" and source.parent.name.startswith(".report-") and Path(target) == directory / "report.html":
                raise PermissionError("simulated report lock")

            return replace(source, target)

        with patch.object(Path, "replace", fail), self.assertRaisesRegex(PermissionError, "simulated report lock"):
            module.regenerate(directory)

        self.assertEqual(previous, {name: (directory / name).read_bytes() for name in previous})
        self.assertFalse(list(directory.glob(".report-*")))

    def test_reporting_cannot_rewrite_measurements(self):
        directory, _ = self.prepare("phen2gene")
        before = (directory / "measurements.jsonl").read_bytes()

        def corrupt(work):
            (work / "measurements.jsonl").write_text("modified")

        with self.assertRaisesRegex(ValueError, "changed a retained"):
            reports.refresh(directory, "phen2gene", corrupt)

        self.assertEqual((directory / "measurements.jsonl").read_bytes(), before)

    def test_all_coordinators_skip_acquisition_and_measurement_for_report_only(self):
        for system in SYSTEMS:
            coordinator = importlib.import_module("original_benchmarks." + system + ".coordinator")
            owners = SimpleNamespace(reporting=Mock(), execution=Mock(), measurement=Mock(), finalization=Mock())
            settings = SimpleNamespace(directories=SimpleNamespace(results=self.root))

            with patch.object(coordinator.configuration, "read_settings", return_value=settings):
                coordinator.run(owners, report_only=True)

            owners.reporting.regenerate.assert_called_once_with(self.root)
            owners.execution.open.assert_not_called()
            owners.measurement.run.assert_not_called()
            owners.finalization.run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
