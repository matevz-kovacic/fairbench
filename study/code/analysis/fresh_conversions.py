"""Require preserved native conversion checks for every newly measured release.

The expensive traversal runs before disposable converted files are removed.
This command verifies that its records cover exactly the resources consumed by
the complete primary run. A successful ranking alone cannot substitute for it.
"""
import argparse
import json
from pathlib import Path

import fresh_analysis as main


def inspect(system, status):
    main.require(status.get('normalization')=='passed','Normalization did not pass')
    report=status.get('preservation' if system=='exomiser' else 'inspection',{})
    main.require(report.get('status')=='passed','Required native preservation inspection missing: '+system)
    if system=='exomiser':
        conversion=status['conversion']['artifacts'];checks=report['semantics']['artifacts']
        main.require(len({x['id'] for x in conversion})==len(conversion),'Duplicate conversion artifact')
        main.require(len({x['artifact'] for x in checks})==len(checks),'Duplicate preservation check')
        main.require({x['id'] for x in conversion}=={x['artifact'] for x in checks},'Conversion check coverage differs')
        operations={x['id']:x['operation'] for x in conversion}
        for check in checks:
            main.require(check['operation']==operations[check['artifact']],'Preservation operation changed')
            main.require(bool(check['result']),'Empty preservation result')
        engine=report['engine_tests']
        main.require({'combined','phenotype'} <= {x.get('name') for x in engine},'Missing native integration mode')
        main.require(report['post_execution_identities'],'Resources not rechecked after execution')
        return len(checks),report
    if system=='lirical':
        main.require(set(report['stores'])=={'alleles','clinvar'} and len(report['transcripts'])==6,
                     'LIRICAL inspection does not cover both stores and six transcript resources')
        return len(status['provenance']),report
    main.require(status['provenance'],'Missing phenotype conversion provenance')
    return len(status['provenance']),report


def run(root,output):
    root,output=Path(root),Path(output);rows=[];inputs={};details={}
    for system in main.SYSTEMS:
        folders=list((root/system).glob('*/results.sqlite'))
        main.require(len(folders)==1,'Expected one complete run: '+system)
        _,frame,_,_,statuses,identities=main.read_native(folders[0].parent,system)
        inputs[system]=identities
        main.require(set(statuses.dataset_id)==set(frame.dataset_id),'Preservation state coverage differs')
        for row in statuses.itertuples():
            status=json.loads(row.status);count,report=inspect(system,status)
            rows.append(dict(system=system,dataset_id=row.dataset_id,status='passed',components=count))
            details[system+'/'+row.dataset_id]=report
    main.save_csv(output/'preservation-matrix.csv',rows)
    main.save_json(output/'preservation-details.json',details)
    report=dict(status='passed',native_inputs=inputs,code_sha256=main.sha(Path(__file__)),
        snapshots=len(rows),outputs={n:main.sha(output/n) for n in ('preservation-matrix.csv','preservation-details.json')})
    main.save_json(output/'verification.json',report);return report


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,default=Path('/repository/results/native/main'))
    p.add_argument('--output',type=Path,default=Path('/output/conversions'))
    args=p.parse_args();result=run(args.root,args.output)
    print(json.dumps(dict(status=result['status'],snapshots=result['snapshots'])))
