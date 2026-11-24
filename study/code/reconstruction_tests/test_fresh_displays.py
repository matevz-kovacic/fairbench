"""Render from synthetic new-run calculations and recheck every display byte."""
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest

from test_fresh_analysis import fixture, fresh
from test_fresh_supplement import supplement
sys.modules['fresh_analysis']=fresh
HERE=Path(__file__).resolve().parents[1]
path=HERE/'fresh_displays.py' if (HERE/'fresh_displays.py').exists() else HERE/'analysis/fresh_displays.py'
spec=importlib.util.spec_from_file_location('fresh_displays',path)
displays=importlib.util.module_from_spec(spec);spec.loader.exec_module(displays)


def seal(folder):
    fresh.save_json(folder/'verification.json',dict(status='passed',code_sha256='synthetic',
        outputs={p.relative_to(folder).as_posix():fresh.sha(p) for p in folder.rglob('*') if p.is_file()}))


class DisplayTests(unittest.TestCase):
    def test_all_displays_from_new_calculations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);data=root/'calculations';proof=root/'proof'
            for system in fresh.SYSTEMS:fixture(root/'native'/system/'run',system)
            for i in range(4):
                fresh.save_json(root/'patients/inputs'/str(i)/'manifest.json',dict(patient_id=f'p{i}',vcf_sha256=str(i)*64,
                    background_sha256=str(i//2)*64,background=dict(sample='donor'+str(i//2),population='P',superpopulation='S')))
            fresh.run(root/'native',data/'main',draws=100)
            supplement.run(root/'native',root/'patients',data/'supplement',draws=100)
            rows=[]
            for s,c,t in [('exomiser','PhEval public cases','gene'),('lirical','public384','disease'),
                *[('phen2disease','cohort'+str(i),'gene') for i in range(1,4)]]:
                for k in (1,3,10):rows.append(dict(system=s,cohort=c,target=t,top_k=k,n=4,
                    comparison='reproduced_reference' if s=='exomiser' else 'reconstructed_reference',
                    historical_percent=10.,reference_percent=90.,difference_pp=80.,ci_low_pp=60.,ci_high_pp=95.))
            fresh.save_csv(data/'reassessments/reassessment-summary.csv',rows);seal(data/'reassessments')
            (data/'established').mkdir();(data/'established/table-review-established-basis.tex').write_text('synthetic table\n')
            seal(data/'established')
            rows=[]
            for s in ('phrank','phen2disease'):
                for group in ('all_exclusive','some_exclusive','none_exclusive','gene_absent'):
                    rows.append(dict(system=s,category=group,patients=1,publications=1,endpoint_credit_sum=.5,
                        endpoint_contribution_pp=12.5,endpoint_ci95_low_pp=0.,endpoint_ci95_high_pp=25.,
                        endpoint_credit_share_pct=25.,share_ci95_low_pct=0.,share_ci95_high_pct=50.))
            fresh.save_csv(proof/'profiles/provenance-summary.csv',rows);seal(proof/'profiles')
            fresh.save_csv(proof/'combined/publication-support.csv',[
                dict(system=s,category='at_least_one_exclusive_assertion',patients=2,baseline_pct=0.,final_pct=50.,
                     temporal_contribution_pp=25.,temporal_ci_low=0.,temporal_ci_high=50.) for s in fresh.SYSTEMS])
            seal(proof/'combined')
            report=displays.run(data,proof,root/'paper')
            self.assertEqual(report['status'],'passed')
            self.assertIn('figures/figure-time-accuracy.pdf',report['outputs'])
            self.assertIn('95\\% CI',(root/'paper/table-main-full.tex').read_text())
            self.assertEqual(displays.verify(data,proof,root/'paper')['status'],'passed')
            (data/'reassessments/reassessment-summary.csv').write_text('changed')
            with self.assertRaisesRegex(ValueError,'Changed display input'):
                displays.run(data,proof,root/'changed')


if __name__=='__main__':unittest.main()
