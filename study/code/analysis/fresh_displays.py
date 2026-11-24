"""Render manuscript displays exclusively from the new verified calculations.

The original plotting/table functions are reused with explicit fresh directories.
Their old archive-reading analysis module is deliberately never imported. Output
belongs to results/paper, so rendering cannot alter the manuscript being checked.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile
import types

import pandas as pd
import fresh_analysis as main

LABELS=dict(zip(main.SYSTEMS,['Exomiser','LIRICAL','Phrank','Phen2Disease']))


def checked(folder,record='verification.json'):
    receipt=main.read_json(folder/record)
    main.require(receipt['status']=='passed','Unverified display inputs')
    for name,digest in receipt['outputs'].items():
        path=(folder/name).resolve()
        main.require(path.is_relative_to(folder.resolve()) and main.sha(path)==digest,'Changed display input: '+name)
    return receipt


def load(folder,name):
    return pd.read_csv(folder/name,keep_default_na=False,float_precision='round_trip')


def table(output,name,headers,rows,alignment=None):
    lines=[r'\begin{tabular}{'+(alignment or 'l'+'r'*(len(headers)-1))+'}',r'\toprule',
           ' & '.join(headers)+r' \\',r'\midrule']
    lines+=[' & '.join(map(str,r))+r' \\' for r in rows]
    lines+=[r'\bottomrule',r'\end{tabular}']
    (output/name).write_text('\n'.join(lines)+'\n',encoding='utf-8',newline='\n')


def ci(r,decimals=1):
    return f'{r.ci_low_pp:.{decimals}f}--{r.ci_high_pp:.{decimals}f}'


def supplementary(main_root,supplement,output):
    summaries=load(main_root,'main-summary.csv')
    rowdata=[];presence={};weighted={};sensitivity={};donor=[];endpoints=[]
    for system in main.SYSTEMS:
        presence[system]=load(main_root/system/'supporting','presence-contributions.csv')
        weighted[system]=load(main_root/system/'supporting','balanced-weighting.csv')
        sensitivity[system]=load(main_root/system/'supporting','sensitivity-estimates.csv')
        group=sensitivity[system]
        for r in group[group.subset.eq('baseline_within_90_days') & group.top_k.eq(1)].itertuples():
            rowdata.append([LABELS[system],f'{r.n:,}',f'{r.baseline_percent:.1f}',f'{r.later_percent:.1f}',f'{r.difference_pp:.1f}',ci(r)])
        if system in ('exomiser','lirical'):
            for r in load(supplement/system,'donor-sensitivity.csv').query('top_k == 1').itertuples():
                donor.append([LABELS[system],f'{r.n:,}',r.donors,f'{r.difference_pp:.2f}',ci(r,2)])
        path=supplement/system/'endpoint-sensitivity.csv'
        if path.stat().st_size>1:
            values=load(supplement/system,path.name).query('top_k == 1').sort_values('endpoint')
            if len(values):
                main.require(values.n.nunique()==1 and len(values)==3,'Unexpected endpoint display coverage')
                endpoints.append([LABELS[system],f'{values.n.iloc[0]:,}',*[f'{v:.2f}' for v in values.difference_pp]])
    table(output,'table-review-recency.tex',['System','Cases','Baseline','Final','Change',r'95\% CI'],rowdata)
    table(output,'table-review-donor-sensitivity.tex',['System','Patients','Donors','Change (pp)',r'95\% CI'],donor)
    table(output,'table-review-endpoint.tex',['System','Cases','8 Jan','16 Feb','3 Sep'],endpoints)
    rows=[]
    groups={'present_both':'Returned at both endpoints','appears_later':'Returned only later',
            'lost_later':'Returned only at baseline','absent_both':'Absent at both endpoints'}
    for field,title in [('cases','Case counts'),('contribution_pp','Contribution to net Top-1 change (pp)')]:
        rows.append([r'\multicolumn{5}{l}{\textit{'+title+'}}'])
        for key,label in groups.items():
            values=[]
            for system in main.SYSTEMS:
                r=presence[system].query('top_k == 1').set_index('group').loc[key]
                values.append(f'{int(r[field]):,}' if field=='cases' else f'{r[field]:.2f}')
            rows.append([label,*values])
    table(output,'table-review-candidate-presence.tex',['Group',*LABELS.values()],rows)
    rows=[]
    for system in ('phrank','phen2disease'):
        group=sensitivity[system]
        for restriction,label in [('no_missing_terms_both','No missing terms'),('no_missing_or_mapped_terms_both','No missing or mapped terms')]:
            for r in group[group.subset.eq(restriction) & group.top_k.eq(1)].itertuples():
                rows.append([LABELS[system],label,f'{r.n:,}',f'{r.difference_pp:.1f}',ci(r)])
    table(output,'table-review-representation.tex',['System','Restriction','Cases','Change',r'95\% CI'],rows,'llrrr')
    rows=[]
    for system in main.SYSTEMS:
        group=weighted[system].query('top_k == 1').set_index('equal_weight_unit')
        patient=summaries[summaries.system.eq(system)&summaries.subset.eq('system_eligible')&summaries.top_k.eq(1)].iloc[0]
        rows.append([LABELS[system],int(group.loc['gene','units']),int(group.loc['publication_cluster','units']),
                     f'{patient.difference_pp:.1f}',*[f'{group.loc[k,"change_pp"]:.1f}' for k in ('gene','publication_cluster','disease_ids_baseline')]])
    table(output,'table-review-balanced.tex',['System','Genes','Papers','Patient','Gene','Paper','Disease set'],rows)


def provenance(proof,output):
    checked(proof/'profiles');checked(proof/'combined')
    summary=load(proof/'profiles','provenance-summary.csv');rows=[];all_exclusive={}
    names={'all_exclusive':'All rows','some_exclusive':'Some rows','none_exclusive':'No rows','gene_absent':'Gene absent'}
    for system in ('phrank','phen2disease'):
        selected=summary[summary.system.eq(system)]
        rows.append([r'\multicolumn{6}{l}{\textit{'+LABELS[system]+r' ($n='+f'{selected.patients.sum():,}'+r'$)}}'])
        for r in selected.itertuples():
            rows.append([names[r.category],f'{r.patients:,}',r.publications,f'{100*r.endpoint_credit_sum/r.patients:.2f}',
                r'\shortstack{'+f'{r.endpoint_contribution_pp:.2f}'+r'\\('+f'{r.endpoint_ci95_low_pp:.2f}--{r.endpoint_ci95_high_pp:.2f}'+')}',
                r'\shortstack{'+f'{r.endpoint_credit_share_pct:.2f}'+r'\\('+f'{r.share_ci95_low_pct:.2f}--{r.share_ci95_high_pct:.2f}'+')}'])
            if r.category=='all_exclusive':all_exclusive[system]=r
    table(output,'table-provenance-endpoint.tex',['Exclusive support','Patients','Papers',r'Final Top-1 (\%)',r'Final contribution pp (95\% CI)',r'Credit share \% (95\% CI)'],rows)
    main.require(all_exclusive['phrank'].patients==all_exclusive['phen2disease'].patients,'Shared all-exclusive count changed')
    macros={'OwnSupportCases':str(all_exclusive['phrank'].patients)}
    for system,prefix in [('phrank','ProvenancePhrankAll'),('phen2disease','ProvenancePhenTwoAll')]:
        r=all_exclusive[system];macros[prefix+'Endpoint']=f'{r.endpoint_contribution_pp:.2f}';macros[prefix+'Share']=f'{r.endpoint_credit_share_pct:.2f}'
    (output/'provenance-endpoint-values.tex').write_text('\n'.join('\\newcommand{\\'+k+'}{'+v+'}' for k,v in macros.items())+'\n',encoding='utf-8',newline='\n')
    rows=[]
    for system in main.SYSTEMS:
        frame=load(proof/'combined','publication-support.csv')
        r=frame[frame.system.eq(system)&frame.category.eq('at_least_one_exclusive_assertion')].iloc[0]
        rows.append([LABELS[system],f'{r.patients:,}',f'{r.baseline_pct:.2f}',f'{r.final_pct:.2f}',
            f'{r.temporal_contribution_pp:.2f} ({r.temporal_ci_low:.2f}--{r.temporal_ci_high:.2f})'])
    table(output,'table-publication-support.tex',['System','Patients','Historical','Final',r'Whole-cohort contribution (95\% CI)'],rows)


def run(root,proof,output):
    root,proof,output=map(Path,(root,proof,output));output.mkdir(parents=True,exist_ok=True)
    receipts={'main':checked(root/'main','fresh-analysis-verification.json'),
              'supplement':checked(root/'supplement'),'reassessments':checked(root/'reassessments'),
              'established':checked(root/'established'),
              'profile_provenance':checked(proof/'profiles'),'combined_provenance':checked(proof/'combined')}
    source=output/'source-data';source.mkdir(exist_ok=True)
    summary=load(root/'main','main-summary.csv').replace({'subset':{'system_eligible':'all_eligible','shared':'shared_eligible'}})
    summary['stratum']='all';summary['evidence']='all';main.save_csv(source/'main-summary.csv',summary)
    main.save_csv(source/'main-cohort-flow.csv',load(root/'main','cohort-flow.csv'))
    comparison=load(root/'reassessments','reassessment-summary.csv')
    comparison=comparison[(comparison.system.eq('lirical')&comparison.target.eq('disease'))|
                          (~comparison.system.eq('lirical')&comparison.target.eq('gene'))]
    main.save_csv(source/'reassessment-summary.csv',comparison)
    for input_name,output_name in [('fixed-trajectories.csv','main-fixed-cohort-trajectories.csv'),('all-snapshot-pairs.csv','main-trajectories.csv')]:
        frame=pd.concat([load(root/'supplement'/s,input_name) for s in main.SYSTEMS],ignore_index=True)
        if output_name=='main-trajectories.csv':frame['subset']='release_eligible'
        main.save_csv(source/output_name,frame)
    # These are pure renderers. Supplying this small configuration avoids the
    # legacy analyze.py import, which reads a workstation result bundle at import.
    config=types.ModuleType('analyze');config.HERE=output;config.TABLES=source
    config.SYSTEMS=list(main.SYSTEMS);config.LABELS=LABELS;config.KS=list(main.KS)
    original=sys.modules.get('analyze');sys.modules['analyze']=config
    try:
        for name in ('tables','figures'):
            path=Path(__file__).parent/'paper'/(name+'.py')
            spec=importlib.util.spec_from_file_location('fresh_renderer_'+name,path)
            renderer=importlib.util.module_from_spec(spec);spec.loader.exec_module(renderer)
            if name=='figures':
                def save(fig,name):
                    if name=='figure-time-accuracy':
                        # The fresh run need not fit the old figure's limits.
                        # Expand rather than clip new measured accuracies.
                        for ax in fig.axes:
                            values=[float(v) for line in ax.lines if line.get_label()=='accuracy' for v in line.get_ydata()]
                            main.require(values and min(values)>=0 and max(values)<=100,'Invalid plotted accuracy')
                            if max(values)>ax.get_ylim()[1]:
                                top=min(100,10*(int(max(values)//10)+1))
                                ax.set_ylim(0,top);ax.yaxis.set_major_locator(renderer.MaxNLocator(nbins=4))
                    for suffix in ('pdf','svg','png'):
                        metadata={'CreationDate':None,'ModDate':None} if suffix=='pdf' else {'Date':None} if suffix=='svg' else {}
                        fig.savefig(renderer.OUT/(name+'.'+suffix),dpi=300,bbox_inches='tight',pad_inches=.12,metadata=metadata)
                    renderer.plt.close(fig)
                renderer.save=save
                # This font ships with the pinned matplotlib wheel. Avoid a
                # workstation-only Arial dependency and thousands of fallbacks.
                renderer.plt.rcParams['font.family']=['DejaVu Sans']
                original_forest=renderer.forest
                def forest(ax,rows,labels,limits):
                    lo=min(limits[0],min(r.ci_low_pp for r in rows)-2)
                    hi=max(limits[1],max(r.ci_high_pp for r in rows)+2)
                    original_forest(ax,rows,labels,(lo,hi))
                    ax.xaxis.set_major_locator(renderer.MaxNLocator(nbins=4))
                renderer.forest=forest
                renderer.plt.rcParams['svg.hashsalt']='fairbench-code-only'
                renderer.REASSESSMENTS=[(*entry[:3],entry[3].split('; n =')[0]+f'; n = {int(comparison[(comparison.system==entry[0])&(comparison.cohort==entry[1])].iloc[0].n):,}') for entry in renderer.REASSESSMENTS]
            renderer.run()
    finally:
        if original is None:sys.modules.pop('analyze',None)
        else:sys.modules['analyze']=original
    supplementary(root/'main',root/'supplement',output);provenance(proof,output)
    # Discovery/established-evidence claims cannot be invented from rankings.
    # Their original evidence classification must be separately reconstructed.
    established=root/'established/table-review-established-basis.tex'
    main.require(established.is_file(),'Established-evidence source reconstruction required for this manuscript')
    checked(root/'established');shutil.copyfile(established,output/established.name)
    report=dict(status='passed',inputs=receipts,code_sha256=main.sha(Path(__file__)),
        renderers={name:main.sha(Path(__file__).parent/'paper'/(name+'.py')) for name in ('tables','figures')},
        outputs={p.relative_to(output).as_posix():main.sha(p) for p in sorted(output.rglob('*')) if p.is_file() and p.name!='verification.json'})
    main.save_json(output/'verification.json',report);return report


def verify(root,proof,output):
    output=Path(output);expected=checked(output)
    actual={p.relative_to(output).as_posix():main.sha(p) for p in output.rglob('*')
            if p.is_file() and p.name!='verification.json'}
    main.require(actual==expected['outputs'],'Display output coverage differs')
    with tempfile.TemporaryDirectory(prefix='fairbench-displays-') as temp:
        observed=run(root,proof,Path(temp)/'output')
    main.require(observed==expected,'Display recalculation differs')
    return dict(status='passed',recalculated_files=len(actual))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,default=Path('/output'))
    p.add_argument('--proof',type=Path,default=Path('/repository/results/source-proof'))
    p.add_argument('--output',type=Path,default=Path('/output/paper'))
    p.add_argument('--verify',action='store_true')
    a=p.parse_args();f=verify if a.verify else run
    print(json.dumps(dict(status=f(a.root,a.proof,a.output)['status'])))
