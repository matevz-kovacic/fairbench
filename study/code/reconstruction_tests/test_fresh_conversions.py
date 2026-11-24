"""Missing or partial preservation records must fail even if rankings exist."""
import copy
import importlib.util
from pathlib import Path
import sys
import unittest

from test_fresh_analysis import fresh
sys.modules['fresh_analysis']=fresh
HERE=Path(__file__).resolve().parents[1]
path=HERE/'fresh_conversions.py' if (HERE/'fresh_conversions.py').exists() else HERE/'analysis/fresh_conversions.py'
spec=importlib.util.spec_from_file_location('fresh_conversions',path)
checks=importlib.util.module_from_spec(spec);spec.loader.exec_module(checks)


class PreservationTests(unittest.TestCase):
    def test_all_artifacts_both_native_modes_and_post_execution_hashes_required(self):
        status=dict(normalization='passed',conversion=dict(artifacts=[dict(id='phenotype',operation='as_shipped')]),
            preservation=dict(status='passed',semantics=dict(artifacts=[dict(artifact='phenotype',operation='as_shipped',result=dict(models=100))]),
                engine_tests=[dict(name='combined'),dict(name='phenotype')],post_execution_identities=dict(phenotype='hash')))
        self.assertEqual(checks.inspect('exomiser',status)[0],1)
        altered=copy.deepcopy(status);altered['preservation']['semantics']['artifacts']=[]
        with self.assertRaisesRegex(ValueError,'coverage'):checks.inspect('exomiser',altered)
        altered=copy.deepcopy(status);altered['preservation']['engine_tests']=[]
        with self.assertRaisesRegex(ValueError,'integration mode'):checks.inspect('exomiser',altered)
        altered=copy.deepcopy(status);altered['preservation']['post_execution_identities']={}
        with self.assertRaisesRegex(ValueError,'rechecked'):checks.inspect('exomiser',altered)

    def test_skipped_inspection_is_not_conversion_validation(self):
        for system in ('exomiser','lirical','phrank','phen2disease'):
            with self.subTest(system=system),self.assertRaisesRegex(ValueError,'inspection missing'):
                checks.inspect(system,dict(normalization='passed',inspection=dict(status='not_run')))


if __name__=='__main__':unittest.main()
