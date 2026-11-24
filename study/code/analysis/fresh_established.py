"""Recompute established-association sensitivity using the new catalogue.

Only the retained evidence-basis analysis is reported. Curated evidence combines
the authors' manually reviewed gene first reports, a named authored input, with
dated original GenCC assertions; other known associations rest on earlier source
cases. The analysis groups cases by that basis and certifies no label itself.
"""
import argparse
import json
from pathlib import Path
import tempfile

import fresh_analysis as main


def estimate(pair,system,label):
    main.require(len(pair)>0 and pair.publication_cluster.nunique()>1,'Insufficient established-evidence subgroup: '+system+':'+label)
    delta=pair.top1_credit_latest-pair.top1_credit_baseline
    low,high,n=main.interval(delta,pair.publication_cluster,system+':'+label,base_seed=20261111)
    return dict(system=system,subset=label,cases=len(pair),publications=n,
        baseline_percent=100*pair.top1_credit_baseline.mean(),final_percent=100*pair.top1_credit_latest.mean(),
        change_pp=100*delta.mean(),ci_low_pp=low[0],ci_high_pp=high[0])


def run(root,output):
    root,output=Path(root),Path(output);rows=[];concentration=[];inputs={}
    for system in main.SYSTEMS:
        paths=list((root/system).glob('*/results.sqlite'));main.require(len(paths)==1,'Ambiguous native run')
        pair,_,metadata,_,_,identities=main.read_native(paths[0].parent,system);inputs[system]=identities
        main.require(any(r.get('novelty',{}).get('basis')=='curated_evidence' for r in metadata.values()),
                     'Curated-evidence acquisition not represented in fresh catalogue')
        known=pair.novelty_stratum_baseline.eq('known_association')
        curated=known & pair.novelty_basis_baseline.eq('curated_evidence')
        for name,mask in [('known_curated',curated),('known_cohort_prior',known & ~curated),('all_other_cases',~curated)]:
            rows.append(estimate(pair[mask],system,name))
        group=pair[curated];counts=group.groupby('publication_cluster').size().sort_values(ascending=False,kind='stable')
        concentration.extend(dict(system=system,publication=pub,cases=int(n)) for pub,n in counts.items())
        rows.append(estimate(group[~group.publication_cluster.eq(counts.index[0])],system,'known_curated_without_largest_publication'))
    main.save_csv(output/'established-evidence.csv',rows)
    main.save_csv(output/'established-concentration.csv',concentration)
    lines=[r'\begin{tabular}{lrrrrr}',r'\toprule',r'System & Cases & Papers & Baseline & Final & Change (95\% CI) \\',r'\midrule']
    labels=dict(zip(main.SYSTEMS,['Exomiser','LIRICAL','Phrank','Phen2Disease']))
    for key,title in [('known_curated','Independent curated evidence'),('known_cohort_prior','Earlier source case')]:
        lines.append(r'\multicolumn{6}{l}{\textit{'+title+r'}} \\')
        for r in rows:
            if r['subset']==key:
                lines.append(f"{labels[r['system']]} & {r['cases']:,} & {r['publications']} & {r['baseline_percent']:.1f} & {r['final_percent']:.1f} & {r['change_pp']:.1f} ({r['ci_low_pp']:.1f}--{r['ci_high_pp']:.1f})"+r' \\')
    lines += [r'\bottomrule',r'\end{tabular}']
    (output/'table-review-established-basis.tex').write_text('\n'.join(lines)+'\n',encoding='utf-8',newline='\n')
    report=dict(status='passed',native_inputs=inputs,code_sha256=main.sha(Path(__file__)),
        classification_policy='Author-reviewed gene first reports, dated GenCC assertions and source-case chronology',
        outputs={n:main.sha(output/n) for n in ('established-evidence.csv','established-concentration.csv','table-review-established-basis.tex')})
    main.save_json(output/'verification.json',report);return report


def verify(root,output):
    output=Path(output);expected=main.read_json(output/'verification.json')
    actual={p.relative_to(output).as_posix():main.sha(p) for p in output.rglob('*')
            if p.is_file() and p.name!='verification.json'}
    main.require(actual==expected['outputs'],'Established-evidence output coverage or hashes differ')
    with tempfile.TemporaryDirectory(prefix='fairbench-established-') as temp:
        observed=run(root,Path(temp)/'output')
    main.require(observed==expected,'Established-evidence recalculation differs')
    return dict(status='passed',recalculated_files=len(actual))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,default=Path('/repository/results/native/main'))
    p.add_argument('--output',type=Path,default=Path('/output/established'))
    p.add_argument('--verify',action='store_true')
    a=p.parse_args();f=verify if a.verify else run
    print(json.dumps(dict(status=f(a.root,a.output)['status'])))
