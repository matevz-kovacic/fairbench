"""Offline independent checks; mount the repository read-only in Docker.

The optional partial flag supports inspecting an unfinished delivery. The default
requires the complete 20/19/7 snapshot coverage, so a missing release cannot pass
silently. No ranker or acquisition code runs here.
"""
import argparse,json,os,subprocess,sys
from pathlib import Path

P=Path(__file__).resolve().parent
CHECKS=[('verify_lirical_cohort.py',()),('verify_lirical_all_snapshots.py',()),
        ('verify_exomiser_phenotype.py',()),('verify_exomiser_all_snapshots.py',()),
        ('verify_exomiser_components.py',('--table','components.tsv')),
        ('verify_component_source_join.py',()),('verify_clinvar_snapshots.py',())]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--allow-partial',action='store_true')
    args=parser.parse_args();output=args.output.resolve();output.mkdir(parents=True,exist_ok=True)
    status=json.loads((P/'analysis-status.json').read_text())
    if not args.allow_partial and not status['complete']:
        raise ValueError('Audit is incomplete; inspect analysis-status.json')
    env=dict(os.environ,FAIRBENCH_AUDIT_OUTPUT=str(output),PYTHONDONTWRITEBYTECODE='1',
             OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1')
    records=[]
    for name,extra in CHECKS:
        with (output/(name+'.log')).open('w') as log:
            subprocess.run([sys.executable,'-B',str(P/name),*extra],stdout=log,stderr=subprocess.STDOUT,env=env,check=True)
        records.append(name);print('Passed',name,flush=True)
    result=dict(status='passed' if status['complete'] else 'passed_available_evidence',
        checks=records,network_required=False,rankers_rerun=False,source_inputs_modified=False,
        source_coverage=status)
    (output/'replay.json').write_text(json.dumps(result,indent=2)+'\n')


if __name__=='__main__':main()
