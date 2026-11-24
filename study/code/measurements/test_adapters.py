"""Exercise each installed main runner through its scientific record boundary."""

import importlib
import importlib.util
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from . import planning, storage
from .test_measurements import patient, intervals


class MainRunnerTests(unittest.TestCase):
    def test_all_installed_runners_save_ties_absence_and_failures(self):
        systems = [name for name in ("exomiser", "lirical", "phrank", "phen2disease")
                   if importlib.util.find_spec(name) is not None]
        self.assertTrue(systems)

        for system in systems:
            runner = importlib.import_module(system + ".measurement")
            tied = [{"id": str(index), "score": 0.0, "identifiers": {"entrez_id": str(index)}} for index in range(10)]

            for candidates, expected in ((tied, ("ranked", 1, 0, 10, .1, .3, 1.0)),
                                         ([], ("not_ranked", None, None, 0, 0.0, 0.0, 0.0)),
                                         (RuntimeError("native failed"), ("failed", None, None, None, None, None, None))):
                with self.subTest(system=system, expected=expected), tempfile.TemporaryDirectory() as temporary:
                    plan = planning.build([patient()], intervals(), date(2020, 3, 31))
                    handle = storage.initialize(Path(temporary), plan, {}, snapshot_ids=["a"])
                    job = storage.pending(handle, "a")[0]
                    truth = {"entrez_id": "0"}

                    options = {"side_effect": candidates} if isinstance(candidates, Exception) else {"return_value": (candidates, {})}

                    if system == "exomiser":
                        def execute(inputs, normalized, engine, analysis, directory, consume):
                            if isinstance(candidates, Exception):
                                raise runner.batch.NativeBatchError(str(candidates))
                            consume(0, candidates, {})
                        def measure():
                            runner._measure_batch([job], {job['patient_id']:object()},
                                                  {job['patient_id']:{'truth':truth}}, None, None, None,
                                                  None, handle, None, 0, 1)
                        with patch.object(runner.batch, "run", side_effect=execute):
                            if isinstance(candidates, Exception):
                                with self.assertRaises(runner.batch.NativeBatchError):
                                    measure()
                            else:
                                measure()
                    else:
                        with patch.object(runner.native, "run", **options) as native_run:
                            match system:
                                case "lirical":
                                    # Scoring is stubbed here; native signed-input validation has
                                    # its own fixtures. Verify that this boundary forwards the
                                    # per-patient expectation rather than silently dropping it.
                                    expectation = {"patient_id": job["patient_id"],
                                                   "validation_policy": "LENIENT",
                                                   "source_observed": [], "source_excluded": [],
                                                   "has_errors": False, "has_warnings": False,
                                                   "issues": [], "native_analysis_data": {
                                                       "observedPhenotypicFeatures": [],
                                                       "excludedPhenotypicFeatures": []}}
                                    runner._measure(job, object(), truth, None, None, None, None, handle, expectation)
                                    self.assertIs(native_run.call_args.kwargs["phenotype_expectation"], expectation)

                                case _:
                                    runner._measure(job, {"truth": truth}, SimpleNamespace(genes={}), None, None, handle)

                    with closing(sqlite3.connect(handle.database)) as connection:
                        row = connection.execute("SELECT outcome,correct_gene_rank,higher_score_count,tied_score_count,"
                                                 "top1_credit,top3_credit,top10_credit FROM results").fetchone()

                    self.assertEqual(row, expected)
                    storage.finish(handle)
