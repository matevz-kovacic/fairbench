"""Replay disagreements are evidence-based exclusions before any temporal score."""

import copy
import json
import tempfile
import unittest
from contextlib import nullcontext
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zipfile import ZipFile

from common import files
from original_benchmarks import checkpoints
from . import measurement
from .measurement import scoring
from .reporting import tables
from .reporting.test_reporting import fixture


class ReplayTests(unittest.TestCase):
    def test_rank_and_score_mismatches_are_reported_without_relaxing_tolerance(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'outputs.zip'

            with ZipFile(path, 'w') as archive:
                archive.writestr('p2goutput/p/output_file.associated_gene_list', 'ID\tScore\n1\t1.000000\n2\t0.500000\n')

            with ZipFile(path) as archive:
                patient = {'patient_id': 'AJHG/p'}
                good = {1: ['A', 2., 'SeedGene', 1], 2: ['B', 1., 'SeedGene', 1]}
                check = scoring.verify_released(good, patient, archive)
                self.assertTrue(scoring.replay_matches(check))
                good[2][1] = 1.01
                check = scoring.verify_released(good, patient, archive)
                self.assertTrue(check['same_entire_ranking'])
                self.assertFalse(scoring.replay_matches(check))
                self.assertEqual(scoring.replay_exclusion(None, check), 'released_reference_replay_mismatch')
                self.assertEqual(scoring.replay_exclusion('missing_date', check), 'missing_date')
                good[2][1] = 3.
                self.assertFalse(scoring.verify_released(good, patient, archive)['same_entire_ranking'])

    def test_mismatch_is_excluded_from_published_denominators_and_snapshots(self):
        records, plan, inputs, _ = fixture()
        records[0]['reference_check']['maximum_normalized_score_difference'] = 0.001
        records[0]['exclusion'] = 'released_reference_replay_mismatch'
        records[0]['arms'] = {'released_reference': records[0]['arms']['released_reference']}
        tables.validate(records, plan)
        result = tables.create(records, plan)
        self.assertEqual(result['replay'][0]['n'], 3)
        self.assertEqual(result['replay'][0]['replay_mismatches_excluded'], 1)
        self.assertEqual(result['snapshots'][0]['patients'], 3)
        self.assertEqual(measurement.summary.create(records, inputs, plan)['replay_checks_failed'], 1)
        records[0]['exclusion'] = None

        with self.assertRaisesRegex(ValueError, 'inconsistent'):
            tables.validate(records, plan)

    def test_mismatch_does_not_abort_other_patients_or_enter_either_temporal_path(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _, plan, inputs, _ = fixture()
            plan['jobs'] = plan['jobs'][:2]
            frozen = copy.deepcopy(plan)
            artifacts = {'plan': plan, 'patients': {**inputs, 'backgrounds': [[]] * 10},
                         'engine': {'artifacts': {'scorer.zip': {'path': 'fixture'}}}, 'reference': {}, 'datasets': {}}
            resources = {}

            for name, value in artifacts.items():
                path = root / 'data' / name / 'manifest.json'
                files.write_json(path, value)
                resources[name] = SimpleNamespace(directory=path.parent, manifest=path)

            resources = SimpleNamespace(**resources)
            settings = SimpleNamespace(mode='paired', dry_run=False, study_date=date(2026, 10, 30),
                                       catalogue=resources.datasets.manifest, patient_ids=None)
            study = SimpleNamespace(directory=root / 'results', reporter=Mock())
            study.directory.mkdir()
            (study.directory / 'implementation.zip').write_bytes(b'fixture')
            scorer = Mock()
            scorer.released.return_value = ({1: ['GENE', 1., 'SeedGene', 1]}, {}, '')
            calls = []

            def check(scores, patient, archive):
                return {'same_entire_ranking': not patient['patient_id'].endswith('p0'),
                        'maximum_normalized_score_difference': 0.0}

            def state(selected, jobs, resources, settings, study, scorer, backgrounds, records, destination, knowledge):
                arm = 'historical' if selected else 'rebuilt_reference'
                calls.append((arm, [job['patient']['patient_id'] for job in jobs]))

                for job in jobs:
                    records[job['patient']['patient_id']]['arms'][arm] = {'paper_rank': 2, 'truth_present': True}

                measurement._persist(destination, records)

            with patch.object(measurement.scoring, 'Scorer', return_value=scorer), \
                    patch.object(measurement.scoring, 'verify_released', side_effect=check), \
                    patch.object(measurement.reference, 'opened', return_value=nullcontext((None, None))), \
                    patch.object(measurement, '_measure_state', side_effect=state):
                measurement.run(resources, settings, study)
                paired = (study.directory / 'measurements.jsonl').read_bytes()
                checkpoint = files.read_json(study.directory / checkpoints.DOCUMENT)
                settings.mode = 'historical'
                child = SimpleNamespace(directory=study.directory / 'fairbench', reporter=Mock())
                measurement.run(resources, settings, child, baseline=checkpoint)

            self.assertEqual(paired, (child.directory / 'measurements.jsonl').read_bytes())
            self.assertEqual(calls, [('rebuilt_reference', ['AJHG/p1']), ('historical', ['AJHG/p1']), ('historical', ['AJHG/p1'])])
            self.assertEqual(files.read_json(resources.plan.manifest), frozen)
            self.assertNotIn('historical', checkpoint['records'][1]['arms'])


if __name__ == '__main__':
    unittest.main()
