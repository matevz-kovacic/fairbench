"""Independent XML/allele/citation recount of the dated ClinVar link tables."""
import csv,gzip,hashlib,json,math,xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
import pandas as pd
import numpy as np
P=Path(__file__).resolve().parent;BASE=P/'all-snapshots/clinvar'


def sha(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()


def main():
    plan=json.loads((P/'all-snapshots/plan.json').read_text())['systems']['exomiser']
    checked=[];xml_seen={};links_total=0;classifications={}
    for item in plan['clinvar_resources']:
        folder=BASE/item['component']
        if not (folder/'qualification.json').exists():continue
        proof=json.loads((folder/'qualification.json').read_text())
        assert sha(folder/'qualified-links.csv')==proof['output_sha256']
        native_proof=json.loads((folder/'verification.json').read_text())
        assert sha(folder/'lookups.tsv')==native_proof['output_sha256']
        with (folder/'lookups.tsv').open() as f:
            native={tuple(r[k] for k in ['patient_id','chr','pos','ref','alt']):json.loads(r['clinvar_json'])
                    for r in csv.DictReader(f,delimiter='\t') if r['found']=='true'}
        with (folder/'qualified-links.csv').open() as f:rows=list(csv.DictReader(f))
        for row in rows:
            key=tuple(row[k] for k in ['patient_id','chr','pos','ref','alt'])
            assert native[key]['variationId']==row['variation_id']
            assert row['pmid']==row['patient_id'].split('_')[1]
            accession=row['source_accession']
            if not accession:
                assert row['status']=='no_cached_version_with_eligible_last_updated_date';continue
            if accession not in xml_seen:
                path=P/'inputs/clinvar-versions'/(accession+'.xml.gz')
                raw=gzip.decompress(path.read_bytes());meta=json.loads(path.with_suffix('.json').read_text())
                assert hashlib.sha256(raw).hexdigest()==meta['raw_sha256']
                root=ET.fromstring(raw)
                assert root.attrib['Accession']+'.'+root.attrib['Version']==accession
                xml_seen[accession]=root
            root=xml_seen[accession]
            assert root.attrib['DateLastUpdated']==row['source_updated']<proof['exclusive_cutoff']
            locations=[]
            for element in root.iter('SequenceLocation'):
                a=element.attrib
                if a.get('Assembly')!='GRCh38':continue
                chrom={'X':'23','Y':'24','MT':'25','M':'25'}.get(a.get('Chr'),a.get('Chr'))
                locations.append((chrom,a.get('positionVCF'),a.get('referenceAlleleVCF'),a.get('alternateAlleleVCF')))
            match=key[1:] in locations
            # Traverse only variant-evidence contexts. A PubMed ID buried in
            # an assertion/observation METHOD or disease description is not
            # evidence for this variant. Keep this implementation independent
            # of the producer's path-list parser.
            aggregate=root.find('ClassifiedRecord/Classifications/GermlineClassification')
            contexts=[] if aggregate is None else [(aggregate,'aggregate:ClassifiedRecord/Classifications/GermlineClassification')]
            paths=[];contributing=[];inconsistent=False
            for context,label in contexts:
                for citation in context.findall('Citation'):
                    if any(n.attrib.get('Source')=='PubMed' and n.text==row['pmid'] for n in citation.findall('ID')):
                        paths.append(label+'/Citation/ID')
            for assertion in root.iter('ClinicalAssertion'):
                if assertion.find('Classification/GermlineClassification') is None and assertion.find('ClinicalSignificance') is None:
                    continue
                contexts=[(assertion,'')]
                for tag in ['Classification','ClinicalSignificance']:
                    contexts.extend((n,tag+'/') for n in assertion.findall(tag))
                for observed in assertion.findall('ObservedInList/ObservedIn'):
                    contexts.append((observed,'ObservedInList/ObservedIn/'))
                    contexts.extend((n,'ObservedInList/ObservedIn/ObservedData/') for n in observed.findall('ObservedData'))
                matched=[]
                for context,prefix in contexts:
                    for citation in context.findall('Citation'):
                        if any(n.attrib.get('Source')=='PubMed' and n.text==row['pmid'] for n in citation.findall('ID')):
                            matched.append(prefix+'Citation/ID')
                if not matched:continue
                if assertion.attrib.get('DateLastUpdated','')>=proof['exclusive_cutoff']:
                    inconsistent=True;break
                acc=assertion.find('ClinVarAccession')
                label=acc.attrib['Accession']+'.'+acc.attrib['Version'] if acc is not None else 'UNKNOWN'
                paths.extend(label+':'+p for p in matched)
                if assertion.attrib.get('ContributesToAggregateClassification')=='true':
                    contributing.append(label)
            if inconsistent:
                assert row['status']=='record_dates_inconsistent_for_citing_submission'
                assert row['variant_evidence_citation']=='False' and row['contributing_submission_accessions']==''
                links_total+=1;continue
            citing=bool(paths)
            expected=('allele_not_confirmed' if not match else 'dated_aggregate_support' if contributing else
                'dated_variant_citation_without_contributing_submission' if citing else 'own_citation_not_in_selected_version')
            assert row['status']==expected
            assert row['allele_matches']==str(match) and row['variant_evidence_citation']==str(citing)
            assert row['contributing_submission_accessions']==';'.join(sorted(set(contributing)))
            assert row['evidence_paths']==';'.join(sorted(set(paths)))
            links_total+=1
        by_patient=defaultdict(list)
        for row in rows:by_patient[row['patient_id']].append(row)
        counts=defaultdict(int)
        for key in native:counts[key[0]]+=1
        classifications[item['component']]=(by_patient,counts)
        checked.append(item['component'])
    pairs=pd.read_csv(P.parent/'corrected-analysis/exomiser/pairs.csv',keep_default_na=False,float_precision='round_trip').set_index('patient_id')
    original=pd.read_csv(P.parent/'corrected-analysis/exomiser/records.csv',keep_default_na=False,float_precision='round_trip')
    cells=0;intervals=0;assessed_baseline_cells=0;baseline_links=[]
    for spec in plan['snapshots']:
        folder=BASE/'accounting'/spec['dataset_id']
        if not (folder/'cases.csv').exists():continue
        cases=pd.read_csv(folder/'cases.csv',keep_default_na=False,float_precision='round_trip').set_index('patient_id')
        saved=original[original.dataset_id==spec['dataset_id']].set_index('patient_id')
        assert set(cases.index)==set(saved.index)
        for pid,r in cases.iterrows():
            assert r.baseline_top1==pairs.loc[pid].top1_credit_baseline and r.final_top1==saved.loc[pid].top1_credit
            if not spec.get('clinvar'):expected='standalone_channel_unassessed'
            else:
                links,counts=classifications[spec['clinvar']];statuses={q['status'] for q in links[pid]}
                expected=('dated_contributing_submission_link' if 'dated_aggregate_support' in statuses else
                    'dated_variant_citation_contribution_unconfirmed' if 'dated_variant_citation_without_contributing_submission' in statuses else
                    'current_candidate_without_dated_confirmation' if links[pid] else
                    'native_record_no_own_link_discovered' if counts[pid] else 'no_standalone_native_record')
            assert r.category==expected,(pid,spec['dataset_id'])
            if spec.get('clinvar') and spec['dataset_id']==pairs.loc[pid].dataset_id_baseline:
                assessed_baseline_cells+=1
                if expected in ('dated_contributing_submission_link','dated_variant_citation_contribution_unconfirmed'):
                    baseline_links.append(dict(patient_id=pid,dataset_id=spec['dataset_id'],category=expected))
            cells+=1
        frame=cases.reset_index();pubs=sorted(set(frame.publication));members=[np.flatnonzero(frame.publication.eq(p)) for p in pubs]
        b=frame.baseline_top1.to_numpy();f=frame.final_top1.to_numpy()
        draws=np.random.default_rng(20261111).integers(0,len(pubs),size=(10000,len(pubs)))
        denominators=np.array([len(m) for m in members])[draws].sum(axis=1)
        totals=np.array([math.fsum(f[m]) for m in members])[draws].sum(axis=1)
        summary=pd.read_csv(folder/'summary.csv',float_precision='round_trip').set_index('category')
        for group in sorted(set(frame.category)):
            mask=frame.category.eq(group).to_numpy();row=summary.loc[group]
            assert row.patients==int(mask.sum())
            assert row.gained==int(((f-b)[mask]>1e-12).sum()) and row.lost==int(((f-b)[mask]<-1e-12).sum())
            end=np.array([math.fsum(f[m][mask[m]]) for m in members])[draws].sum(axis=1)
            delta=np.array([math.fsum((f-b)[m][mask[m]]) for m in members])[draws].sum(axis=1)
            with np.errstate(invalid='ignore',divide='ignore'):shares=100*end/totals
            for name,values in [('endpoint',100*end/denominators),('temporal',100*delta/denominators),('share',shares)]:
                np.testing.assert_allclose([row[name+'_ci_low'],row[name+'_ci_high']],np.percentile(values,[2.5,97.5]),rtol=0,atol=1e-10,equal_nan=True)
                intervals+=1
    result=dict(status='passed' if len(checked)==len(plan['clinvar_resources']) and cells==len(original) else 'passed_available_stores',
        stores=checked,versioned_records_checked=len(xml_seen),dated_link_rows_checked=links_total,
        outcome_cells_checked=cells,intervals_checked=intervals,disagreements=0,verifier_sha256=sha(Path(__file__)),
        standalone_channel_baseline_cells=assessed_baseline_cells,baseline_cells_with_dated_own_citations=baseline_links,
        scope='Independent source/allele/citation and saved-outcome checks; does not identify native SCV consumption.')
    from verify_endpoint_channels import verify as verify_joint
    result['joint_endpoint_check']=verify_joint(classifications)
    from verification_output import write_record
    write_record(BASE/'independent-verification.json',result)
    print(json.dumps(result,indent=2))


if __name__=='__main__':main()
