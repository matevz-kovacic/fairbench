"""A later classification export must never advance diagnostic-resource dates."""
from datetime import date
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from common import data
from common.data import configuration, storage
from patients import sources


class MetadataClockTests(unittest.TestCase):
    def test_classification_clock_is_separate_and_fingerprinted(self):
        settings = dict(patient_sources=[], patient_preparation={}, novelty={},
                        metadata_as_of='2026-11-16')
        cutoff = date(2026, 10, 23)
        with tempfile.TemporaryDirectory() as tmp:
            with (patch.object(data.sources, 'initialize') as acquire,
                  patch.object(data.references, 'initialize') as references,
                  patch.object(data.evidence, 'acquire') as evidence,
                  patch.object(data.catalogue, 'prepare'),
                  patch.object(data.batch, 'prepare')):
                data._initialize(cutoff, Path(tmp), settings, {}, None)
            self.assertEqual(acquire.call_args.args[0], cutoff)
            self.assertEqual(references.call_args.args[0], cutoff)
            self.assertEqual(evidence.call_args.kwargs['study_date'], date(2026, 11, 16))
        older = dict(settings, metadata_as_of='2026-10-23')
        self.assertNotEqual(storage.request(cutoff, settings), storage.request(cutoff, older))

    def test_release_profile_bundles_no_downloadable_classification_dataset(self):
        settings = configuration.read()
        self.assertEqual(settings['metadata_as_of'], '2026-11-16')
        # The export is downloaded; only the named authored evidence is local.
        self.assertEqual(set(settings['novelty']), {'gencc', 'gene_audit', 'reviewed_discoveries'})
        self.assertNotIn('archive', settings['novelty']['gencc'])
        self.assertEqual(settings['novelty']['gencc']['sha256'],
                         'aa6c02723d9fed8baee244f40ea2b78ad3a72dd164a3dd60e79fddad8041a8c9')

    def test_new_patient_release_cannot_silently_replace_selected_cases(self):
        provider = dict(name='test', files=['cases.zip'], expected_version='1')
        with (tempfile.TemporaryDirectory() as tmp,
            patch.object(sources.storage, 'load', return_value=None),
            patch.object(sources, '_catalogue', return_value=([], [])),
            patch.object(sources.selection, 'select', return_value={'version': '2'}),
            patch.object(sources.acquisition, 'acquire') as download,
            patch.object(sources.storage, 'publish') as publish):
            with self.assertRaisesRegex(ValueError, 'release differs'):
                sources.initialize(date(2026, 10, 23), tmp, [provider], {})
        download.assert_not_called()
        publish.assert_not_called()


if __name__ == '__main__':
    unittest.main()
