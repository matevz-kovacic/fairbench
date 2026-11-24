"""Batch isolation, exact case accounting, failures and bounded scratch cleanup."""

import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from . import batch


class BatchTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.analysis = self.root / 'preset.yml'
        self.analysis.write_text('analysis: unchanged\n')
        self.normalized = {'interval': {'assembly':'hg38', 'genome':{'release':'1711'},
                                       'phenotype':{'release':'1711'}}, 'data_directory': self.root,
                           'artifacts':[{'role':'network','files':[{'name':'network.gz'}]}]}
        self.engine = {'runtime':{'identity':{'java':'java'},'jar':self.root/'engine.jar'}}
        self.patients = [SimpleNamespace(patient_id='p'+str(i), assembly='hg38', vcf=self.root/(str(i)+'.vcf'),
                                        sex='MALE', excluded_hpo_ids=(), hpo_ids=('HP:'+str(i).zfill(7),), sha256=str(i), truth='never supplied')
                         for i in range(2)]

    def execute(self, arguments, workspace, label, cwd):
        self.assertEqual(arguments[-2:], ['batch', 'batch.txt'])
        self.assertEqual((cwd/'analysis.yml').read_bytes(), self.analysis.read_bytes())
        lines = (cwd/'batch.txt').read_text().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(all(line.startswith('--sample inputs/') for line in lines))
        output = cwd/'outputs'
        output.mkdir()
        for i in range(2):
            sample = json.loads((cwd/'inputs'/(str(i)+'.json')).read_text())
            self.assertEqual(set(sample), {'genomeAssembly','vcf','proband','sex','hpoIds'})
            self.assertEqual(sample['hpoIds'], ['HP:'+str(i).zfill(7)])
            gene = {'geneIdentifier': {'entrezId':str(i+1)}, 'combinedScore':(i+1)/10}
            (output/('case-'+str(i)+'.jsonl')).write_text(json.dumps(gene)+'\n')
        log = cwd/'batch-analysis.log'
        log.write_text('Analysed sample PATIENT with 1 genes containing 3 filtered variants\n'
                       'Analysed sample PATIENT with 1 genes containing 7 filtered variants\n')
        return {'log':str(log),'exit':0,'seconds':10}

    def run_batch(self, callback, execute=None):
        with patch.object(batch.java, 'execute', side_effect=execute or self.execute):
            batch.run(self.patients, self.normalized, self.engine, self.analysis, self.root/'work', callback)

    def test_case_outputs_and_diagnostics_remain_separate_and_scratch_is_removed(self):
        received = []
        self.run_batch(lambda *args:received.append(args))
        self.assertEqual([row[0] for row in received], [0,1])
        self.assertEqual([row[1][0]['identifiers']['entrez_id'] for row in received], ['1','2'])
        self.assertEqual([row[2]['filtered_variants'] for row in received], [3,7])
        self.assertEqual([row[2]['input_sha256'] for row in received], ['0','1'])
        self.assertFalse(list((self.root/'work').iterdir()))

    def test_logged_error_prevents_any_publication_and_removes_scratch(self):
        def invalid(*args, **kwargs):
            result = self.execute(*args, **kwargs)
            with Path(result['log']).open('a') as output:
                output.write('2026-11-06 ERROR analysis failed\n')
            return result
        received = []
        with self.assertRaisesRegex(batch.NativeBatchError, 'ERROR'):
            self.run_batch(lambda *args:received.append(args), invalid)
        self.assertEqual(received, [])
        self.assertFalse(list((self.root/'work').iterdir()))

    def test_missing_output_and_wrong_completion_count_are_rejected(self):
        for mode in ('output','log'):
            def invalid(*args, **kwargs):
                result = self.execute(*args, **kwargs)
                if mode == 'output':
                    (kwargs['cwd']/'outputs/case-1.jsonl').unlink()
                else:
                    Path(result['log']).write_text('Analysed sample PATIENT with 1 genes containing 3 filtered variants\n')
                return result
            with self.subTest(mode=mode), self.assertRaises(batch.NativeBatchError):
                self.run_batch(lambda *args:self.fail('Incomplete batch was published'), invalid)

    def test_caller_integrity_error_is_not_demoted_to_native_failure(self):
        def invalid(*args):
            raise ValueError('rank integrity failed')
        with self.assertRaisesRegex(ValueError, 'rank integrity'):
            self.run_batch(invalid)
        self.assertFalse(list((self.root/'work').iterdir()))

    def test_oversized_batch_is_rejected_before_execution(self):
        with self.assertRaisesRegex(ValueError, 'between one'):
            batch.run(self.patients*(batch.SIZE+1), self.normalized, self.engine,
                      self.analysis, self.root/'work', lambda *args:None)
