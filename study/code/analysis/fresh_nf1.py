"""Account for the declared NF1 cohort and changed archive members, without removal.

Hash equality supports a statement about resource identity. A rank transition
coinciding with a new whitelist does not identify a causal variant or filter.
"""
import json
from pathlib import PurePosixPath

import fresh_analysis as main


def archive_state(status):
    archives=json.loads(status)['acquisition']['archives']
    result={}
    for kind in ('hg38','phenotype'):
        held=[a for a in archives if a['component'].endswith('_'+kind)]
        main.require(len(held)==1,'Ambiguous NF1 resource component: '+kind)
        item=held[0];members={}
        for name,identity in item['members'].items():
            # Strip the release prefix only, so like-for-like field hashes can
            # be compared across archives without treating a rename as a change.
            key=PurePosixPath(name).name.removeprefix(item['component']+'_')
            if key.startswith(item['component']+'.'):
                key=kind+key[len(item['component']):]
            main.require(key not in members,'Duplicate NF1 archive member')
            members[key]=identity['sha256']
        result[kind]=dict(component=item['component'],archive_sha256=item['sha256'],members=members)
    return result


def calculate(pairs,frame,statuses):
    selected=pairs[pairs.patient_id.str.startswith('PMID_29290338_')]
    main.require(len(selected)>0 and selected.gene_symbol.eq('NF1').all(),'Declared NF1 source cohort missing or changed')
    ids=set(selected.patient_id);records=frame[frame.patient_id.isin(ids)]
    states={r.dataset_id:archive_state(r.status) for r in statuses.itertuples() if r.dataset_id in set(records.dataset_id)}
    main.require(set(states)==set(records.dataset_id),'NF1 resource receipts missing')
    chronology=records[['dataset_id','dataset_date']].drop_duplicates().sort_values('dataset_date')
    main.require(chronology.dataset_date.is_unique,'Ambiguous NF1 snapshot chronology')
    timelines=[];steps=[];changes=[];seen=set();first_whitelist=None;previous=None
    for snapshot,day in chronology.itertuples(index=False,name=None):
        current=records[records.dataset_id.eq(snapshot)].set_index('patient_id')
        main.require(set(current.index)==ids,'Changing NF1 membership across snapshots')
        state=states[snapshot]
        whitelist=any(n.endswith('_clinvar_whitelist.tsv.gz') or n=='clinvar_whitelist.tsv.gz' for n in state['hg38']['members'])
        introduced=whitelist and first_whitelist is None
        if introduced:first_whitelist=snapshot
        positive=set(current.index[current.top1_credit.gt(0)])
        timelines.append(dict(dataset_id=snapshot,dataset_date=day,patients=len(current),
            ranked=int(current.outcome.eq('ranked').sum()),top1_credit_sum=float(current.top1_credit.sum()),
            median_returned_rank=None if current.correct_gene_rank.dropna().empty else float(current.correct_gene_rank.median()),
            median_candidate_count=float(current.candidate_count.median()),
            first_positive_credit_cases=len(positive-seen),whitelist_present=whitelist,
            first_whitelist_release=introduced,genome_component=state['hg38']['component'],
            phenotype_component=state['phenotype']['component']))
        seen.update(positive)
        if previous is not None:
            prior_id,prior=previous;prior_state=states[prior_id]
            changed_kinds=[]
            for kind in ('hg38','phenotype'):
                old,new=prior_state[kind],state[kind]
                if old['archive_sha256']!=new['archive_sha256']:changed_kinds.append(kind)
                for member in sorted(old['members'].keys()|new['members'].keys()):
                    before,after=old['members'].get(member),new['members'].get(member)
                    changes.append(dict(previous=prior_id,dataset_id=snapshot,kind=kind,member=member,
                        before_sha256=before,after_sha256=after,changed=before!=after))
            delta=current.top1_credit-prior.top1_credit
            steps.append(dict(previous=prior_id,dataset_id=snapshot,patients=len(current),
                changed_archive_count=len(changed_kinds),changed_archive_kinds=';'.join(changed_kinds),
                before_credit=float(prior.top1_credit.sum()),after_credit=float(current.top1_credit.sum()),
                net_credit_change=float(delta.sum()),gained=int(delta.gt(1e-12).sum()),lost=int(delta.lt(-1e-12).sum()),
                median_rank_before=None if prior.correct_gene_rank.dropna().empty else float(prior.correct_gene_rank.median()),
                median_rank_after=None if current.correct_gene_rank.dropna().empty else float(current.correct_gene_rank.median())))
        previous=snapshot,current
    return {'nf1-source-pairs':selected,'nf1-resource-trajectory':timelines,
            'nf1-single-archive-steps':[r for r in steps if r['changed_archive_count']==1],
            'nf1-all-steps':steps,'nf1-member-comparison':changes}
