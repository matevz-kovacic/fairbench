"""Reassessment adapters use new paired cases and reject altered reports."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

from test_fresh_analysis import fresh
sys.modules['fresh_analysis']=fresh
HERE=Path(__file__).resolve().parents[1]
path=HERE/'fresh_reassessments.py' if (HERE/'fresh_reassessments.py').exists() else HERE/'analysis/fresh_reassessments.py'
spec=importlib.util.spec_from_file_location('fresh_reassessments',path)
reassessment=importlib.util.module_from_spec(spec);spec.loader.exec_module(reassessment)


def rank(n):
    return dict(present=True,candidate_count=30,rank=n,best=n,worst=n,tie_count=1,native_rank=n)


class ReassessmentTests(unittest.TestCase):
    def test_reconstructed_reference_full_case_recalculation(self):
        for system in ('lirical','phen2disease'):
            with self.subTest(system=system),tempfile.TemporaryDirectory() as tmp:
                folder=Path(tmp);rows=[];jobs=[]
                for i in range(4):
                    pid='p'+str(i)
                    arms={name:{target:rank(n) for target in ('gene','disease')} for name,n in
                          (('rebuilt_reference',1 if i<3 else 20),('historical',20 if i<3 else 1))}
                    rows.append(dict(patient_id=pid,cohort='cohort',gene_id='1',disease_id='OMIM:1',pmid=str(i//2+1),doi='',
                        stratum='unresolved',exclusion=None,software_test_only=False,arms=arms,component_age_days={'hpo':10}))
                    jobs.append(dict(patient=dict(patient_id=pid),exclusion=None))
                plan=dict(jobs=jobs,dry_run=False)
                calc=reassessment.module('calculator_'+system,reassessment.NATIVE_SOURCE/'original_benchmarks'/system/'reporting/analysis.py')
                calc.validate(rows,plan);expected=calc.calculate(rows,plan)
                fresh.save_json(folder/'plan.json',plan)
                (folder/'measurements.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in rows))
                fresh.save_csv(folder/'publication/primary.csv',expected['primary'])
                fresh.save_json(folder/'publication/fidelity.json',dict(paper_accuracy_correction_supported=False,software_validation_only=False))
                fresh.save_json(folder/'summary.json',{})
                names=['plan.json','measurements.jsonl','summary.json','publication/primary.csv','publication/fidelity.json']
                manifest=dict(artifacts=[dict(path=n,sha256=fresh.sha(folder/n)) for n in names])
                fresh.save_json(folder/'publication/manifest.json',manifest)
                fresh.save_json(folder/'complete.json',dict(status='complete',dry_run=False,
                    summary_sha256=fresh.sha(folder/'summary.json'),publication_manifest_sha256=fresh.sha(folder/'publication/manifest.json')))
                actual,flow,fidelity=reassessment.reconstructed(folder,system)
                self.assertEqual(actual[0]['difference_pp'],50.)
                self.assertEqual(actual[0]['n'],4)
                self.assertFalse(fidelity['paper_accuracy_correction_supported'])
                (folder/'measurements.jsonl').write_text('changed')
                with self.assertRaisesRegex(ValueError,'Changed retained'):reassessment.reconstructed(folder,system)

    def test_temporal_manifest_cannot_escape_directory_or_accept_pilot(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);fresh.save_json(folder/'summary.json',{})
            fresh.save_json(folder/'manifest.json',{'../outside':dict(sha256='a'*64)})
            completion=dict(status='complete',dry_run=False,manifest_sha256=fresh.sha(folder/'manifest.json'),summary_sha256=fresh.sha(folder/'summary.json'))
            fresh.save_json(folder/'complete.json',completion)
            with self.assertRaisesRegex(ValueError,'temporal evidence'):reassessment.completed(folder)
            completion['dry_run']=True;fresh.save_json(folder/'complete.json',completion)
            with self.assertRaisesRegex(ValueError,'Incomplete/pilot'):reassessment.completed(folder)


if __name__=='__main__':unittest.main()
