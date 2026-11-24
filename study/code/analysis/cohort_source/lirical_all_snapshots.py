"""All evaluated LIRICAL releases: source accounting and native components.

Saved observations define coverage. Missing scheduled cells are never zeros.
Report variable observed cohorts and the common observed cohort separately.
Source groups are recomputed at each release; they are not fixed strata.
"""
import concurrent.futures,csv,json,subprocess
from collections import defaultdict
from pathlib import Path
import pandas as pd
from lirical_cohort import reference_set,sha,require,accounting
from verify_lirical_components import MATCHES
HERE=Path(__file__).resolve().parent;ROOT=HERE.parent
PLAN=json.loads((HERE/'all-snapshots/plan.json').read_text())['systems']['lirical']
CACHE=HERE/'all-snapshots/lirical-inputs';OUT=HERE/'all-snapshots/lirical';OUT.mkdir(exist_ok=True)


def source_profile(spec):
    paths={name:CACHE/(digest+'-'+name) for name,digest in spec['assets'].items()}
    for name,p in paths.items():require(sha(p)==spec['assets'][name],'Frozen source identity mismatch')
    mapping=defaultdict(set)
    with paths['genes_to_disease.txt'].open(encoding='utf-8-sig') as stream:
        for row in csv.DictReader(stream,delimiter='\t'):
            if row['disease_id'].startswith('OMIM:'):
                mapping[row['ncbi_gene_id'].removeprefix('NCBIGene:')].add(row['disease_id'])
    support=defaultdict(set)
    with paths['phenotype.hpoa'].open(encoding='utf-8-sig') as stream:
        for row in csv.DictReader((line for line in stream if not line.startswith('#')),delimiter='\t'):
            if row['qualifier'] or row['aspect']!='P':continue
            support[row['database_id'],row['hpo_id']].update(reference_set(row['reference']))
    disease_terms=defaultdict(set)
    for disease,term in support:disease_terms[disease].add(term)
    return paths,mapping,support,disease_terms


def process(spec,frame,baseline,common):
    dataset=spec['dataset_id'];folder=OUT/dataset;folder.mkdir(exist_ok=True)
    paths,mapping,support,terms=source_profile(spec)
    cases=[];queries=[];witnesses={}
    for row in frame.to_dict('records'):
        pid=row['patient_id'];b=baseline.loc[pid];diag=json.loads(row['diagnostics']);pub=b.publication_cluster
        require(row['outcome'] in ['ranked','not_ranked'],'Failed outcome must not become zero')
        gene=str(diag['expected_gene']['entrez_id']);diseases=mapping[gene]
        profile=[(d,t) for d in diseases for t in terms[d]]
        own=[key for key in profile if support[key]=={pub}];any_own=[key for key in profile if pub in support[key]]
        witnesses[pid]={key: support[key]=={pub} for key in any_own}
        category=('no_mapped_disease' if not diseases else 'no_phenotype_assertions' if not profile else
            'all_exclusive' if len(own)==len(profile) else 'some_exclusive' if own else 'none_exclusive_recorded')
        cases.append(dict(patient_id=pid,publication=pub,gene_id=gene,dataset_id=dataset,category=category,
            source_assertions=len(profile),exclusive_source_assertions=len(own),any_source_assertions=len(any_own),
            baseline_top1=b.top1_credit_baseline,final_top1=row['top1_credit'],
            baseline_cell=(dataset==b.dataset_id_baseline),before_publication=(row['dataset_date']<row['patient_publication_date']),
            common_cohort=(pid in common)))
        native=diag['native_inputs']
        for disease in sorted(diseases):
            for sign,key in [('observed','observedPhenotypicFeatures'),('excluded','excludedPhenotypicFeatures')]:
                for term in sorted(set(native[key])):queries.append((pid,disease,sign,term))
    q=folder/'queries.tsv'
    with q.open('w',newline='') as f:csv.writer(f,delimiter='\t',lineterminator='\n').writerows(queries)
    result=folder/'native-components.tsv';receipt=folder/'native-components.json'
    identity={name:spec['assets'][name] for name in ['hp.json','phenotype.hpoa']}
    identity.update(queries=sha(q),code=sha(HERE/'LiricalPhenotypeComponents.java'))
    cached=json.loads(receipt.read_text()) if receipt.exists() else {}
    if cached.get('inputs')!=identity or not result.exists() or cached.get('output_sha256')!=sha(result):
        project=Path.cwd();libs=project/'paper/reproducibility/phenotype-signs-2026-11-11/native-fixture/program/lirical-cli-2.4.1/lib'
        command=['docker','run','--rm','--network','none','--cpus','2','--memory','4g','--entrypoint','java',
            '--mount',f'type=bind,source={libs},target=/native/lib,readonly',
            '--mount',f'type=bind,source={HERE},target=/audit,readonly',
            '--mount',f'type=bind,source={folder},target=/out',
            'fairbench-lirical:signed-20261111','-Xmx3g','-cp','/native/lib/*','/audit/LiricalPhenotypeComponents.java',
            '/audit/'+paths['hp.json'].relative_to(HERE).as_posix(),'/audit/'+paths['phenotype.hpoa'].relative_to(HERE).as_posix(),
            '/out/queries.tsv','/out/native-components.tsv']
        with (folder/'native.log').open('w') as log:subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,check=True)
        receipt.write_text(json.dumps(dict(inputs=identity,output_sha256=sha(result),command=command),indent=2)+'\n')
    components=pd.read_csv(result,sep='\t',keep_default_na=False,float_precision='round_trip')
    require(len(components)==len(queries),'Native component coverage incomplete')
    traced=[]
    for r in components.to_dict('records'):
        if r['match_type'] not in MATCHES:continue
        key=(r['disease_id'],r['matching_hpo_id'])
        if key in witnesses[r['patient_id']]:traced.append(dict(**r,exclusive=witnesses[r['patient_id']][key]))
    exclusive={r['patient_id'] for r in traced if r['exclusive']}
    all_traced={r['patient_id'] for r in traced}
    cases=pd.DataFrame(cases)
    cases['native_component_group']=cases.patient_id.map(lambda p:'exclusive_source_term' if p in exclusive else 'mixed_source_term' if p in all_traced else 'no_direct_source_witness')
    cases.to_csv(folder/'cases.csv',index=False)
    pd.DataFrame(traced,columns=[*components.columns,'exclusive']).to_csv(folder/'native-source-witnesses.csv',index=False)
    summaries=[]
    for cohort,subset in [('observed_at_release',cases),('observed_at_every_release',cases[cases.common_cohort])]:
        for column in ['category','native_component_group']:
            rows,draws=accounting(subset,column,dataset)
            for r in rows:r.update(cohort=cohort,cohort_n=len(subset),draws_sha256=draws)
            summaries.extend(rows)
    pd.DataFrame(summaries).to_csv(folder/'summary.csv',index=False)
    verification=dict(status='completed',dataset_id=dataset,patients=len(cases),native_component_rows=len(components),
        source_trace_patients=len(all_traced),exclusive_source_trace_patients=len(exclusive),
        baseline_cells_with_own_source=int((cases.baseline_cell & cases.any_source_assertions.gt(0)).sum()),
        before_publication_cells_with_own_source=int((cases.before_publication & cases.any_source_assertions.gt(0)).sum()),
        inputs=identity,outputs={n:sha(folder/n) for n in ['cases.csv','summary.csv','native-source-witnesses.csv','native-components.tsv']},
        scope='Native phenotype component replay plus saved outcome accounting; no removal and no new variant-aware ranking.')
    (folder/'verification.json').write_text(json.dumps(verification,indent=2)+'\n')
    return verification


if __name__=='__main__':
    acquisition=json.loads((HERE/'all-snapshots/lirical-acquisition.json').read_text());require(acquisition['status']=='verified','Inputs incomplete')
    image=subprocess.check_output(['docker','image','inspect','fairbench-lirical:signed-20261111','--format','{{.Id}}'],text=True).strip()
    require(image=='sha256:8f747218b2c1cac7e9de5649e41e6d62be2941695805ac4c3cc3468e2987b554','Native image changed')
    records=pd.read_csv(ROOT/'corrected-analysis/lirical/records.csv',keep_default_na=False,float_precision='round_trip')
    baseline=pd.read_csv(ROOT/'corrected-analysis/lirical/pairs.csv',keep_default_na=False,float_precision='round_trip').set_index('patient_id')
    groups={d:g for d,g in records.groupby('dataset_id')};common=set.intersection(*[set(g.patient_id) for g in groups.values()])
    completed=[]
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        futures=[pool.submit(process,spec,groups[spec['dataset_id']],baseline,common) for spec in PLAN['snapshots']]
        for future in concurrent.futures.as_completed(futures):
            result=future.result();completed.append(result)
            (OUT/'status.json').write_text(json.dumps(dict(completed=len(completed),total=len(futures),snapshots=completed),indent=2)+'\n')
            print(result['dataset_id'],result['patients'],'patients;',result['exclusive_source_trace_patients'],'exclusive component traces',flush=True)
    pd.concat([pd.read_csv(OUT/spec['dataset_id']/'summary.csv') for spec in PLAN['snapshots']],ignore_index=True).to_csv(OUT/'summary-all-releases.csv',index=False)
