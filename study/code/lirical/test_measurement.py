"""Resume a synthetic study without re-running completed scientific cells."""

import csv
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from common import files
from patients.novelty.classification import classify
from lirical import measurement


class MeasurementTest(unittest.TestCase):
    def test_failed_cell_retries_and_completed_cell_is_reused(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            handles = {}

            for name in ("patients", "engine", "datasets"):
                manifest = root / name / "manifest.json"
                files.write_json(manifest, {"fixture": name})
                handles[name] = SimpleNamespace(directory=manifest.parent, manifest=manifest)

            handles["datasets"].intervals = tuple({"id": day, "assembly": "hg38", "start_inclusive": day,
                                                  "hpo": {"resources": {}}, "genome": {"url": "https://example.org/genome"}}
                                                 for day in ("2024-07-01", "2024-09-01"))
            resources = {"engine": handles["engine"], "datasets": handles["datasets"],
                         "common": SimpleNamespace(patients=handles["patients"], inputs=object())}
            patient = {"patient_id": "synthetic", "assembly": "hg38", "diseases": [], "truth": {"entrez_id": "1"},
                       "novelty": classify({"diseases": []}, {}), "publication": {"date": "2024-08-01",
                       "lower": "2024-08-01", "upper": "2024-08-01"}}
            handles["engine"].classpath = "synthetic"
            settings = {"study_date": date(2026, 10, 23), "analysis": {}}
            runs = []

            def execution(patient_input, snapshot, engine, analysis, directory, **kwargs):
                runs.append(snapshot.identifier)

                if snapshot.identifier == "2024-09-01" and runs.count(snapshot.identifier) == 1:
                    raise RuntimeError("synthetic native failure")

                return [{"id": "NCBIGene:1", "score": .9, "identifiers": {"entrez_id": "1"}}], {}

            def processing(interval, datasets, engine, shared, analysis, consume, reporter, *, deep_inspection):
                self.assertTrue(deep_inspection)
                consume(SimpleNamespace(identifier=interval["id"], provenance={}, variants=root/"v", clinvar=root/"c"), {}, root)

                return {"normalization": "passed", "temporary_data_removed": True}

            with patch.object(measurement.catalogue, "read", return_value=[patient]), \
                    patch.object(measurement.cohort_policy, "apply", return_value=[patient]), \
                    patch.object(measurement.patients, "read_input", return_value="prepared VCF"), \
                    patch.object(measurement.dataset_processing, "process", side_effect=processing), \
                    patch.object(measurement.native, "run", side_effect=execution), \
                    patch.object(measurement.input_audit, "prepare", return_value={"synthetic": {}}), \
                    patch.object(measurement.variant_audit, "capture", return_value={"synthetic": {}}):
                first = measurement.run(resources, settings, root / "results")
                self.assertEqual(files.read_json(first.manifest)["failed_cells"], 1)
                second = measurement.run(resources, settings, root / "results")

            self.assertEqual(runs, ["2024-07-01", "2024-09-01", "2024-09-01"])
            self.assertEqual(files.read_json(second.manifest)["status"], "complete")

            with second.records.open(encoding="utf-8", newline="") as stream:
                rows = list(csv.DictReader(stream))

            self.assertEqual([row["dataset_index"] for row in rows], ["0", "1"])
            self.assertEqual([row["outcome"] for row in rows], ["ranked", "ranked"])


if __name__ == "__main__":
    unittest.main()
