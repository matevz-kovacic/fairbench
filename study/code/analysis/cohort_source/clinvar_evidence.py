"""Qualified germline citation paths in versioned ClinVar XML.

Classification and ObservedData citations are evidence, whereas assertion-
method, observation-method and disease-description citations are not treated
as variant evidence. A VCV version can receive metadata edits without a version
increment; its last-updated date is therefore a conservative eligibility gate,
not the first availability date of every assertion it contains.
"""
from datetime import date

PATHS=('Citation/ID','Classification/Citation/ID','ClinicalSignificance/Citation/ID',
       'ObservedInList/ObservedIn/Citation/ID',
       'ObservedInList/ObservedIn/ObservedData/Citation/ID')


def inspect(candidate,root,accession,cutoff):
    result=dict(candidate,source_accession=accession,source_updated='',allele_matches=False,
        variant_evidence_citation=False,contributing_submission_citation=False,
        contributing_submission_accessions='',evidence_paths='',
        status='no_cached_version_with_eligible_last_updated_date')
    if root is None:return result
    updated=root.get('DateLastUpdated');date.fromisoformat(updated)
    if updated>=cutoff:raise ValueError('Selected XML is newer than the declared source cutoff')
    result['source_updated']=updated
    def matches(x):
        chromosome={'X':'23','Y':'24','MT':'25','M':'25'}.get(x.get('Chr'),x.get('Chr'))
        return (chromosome,x.get('positionVCF'),x.get('referenceAlleleVCF'),x.get('alternateAlleleVCF'))==tuple(candidate[k] for k in ['chr','pos','ref','alt'])
    result['allele_matches']=any(matches(x) for x in root.findall('.//SequenceLocation') if x.get('Assembly')=='GRCh38')
    contributing=[];paths=[]
    aggregate='ClassifiedRecord/Classifications/GermlineClassification/Citation/ID'
    if any(x.get('Source')=='PubMed' and x.text==candidate['pmid'] for x in root.findall(aggregate)):
        paths.append('aggregate:'+aggregate)
    for assertion in root.findall('.//ClinicalAssertion'):
        germline=(assertion.find('Classification/GermlineClassification') is not None or
                  assertion.find('ClinicalSignificance') is not None)
        if not germline:continue
        matched=[path for path in PATHS if any(x.get('Source')=='PubMed' and x.text==candidate['pmid'] for x in assertion.findall(path))]
        if not matched:continue
        assertion_date=assertion.get('DateLastUpdated')
        if assertion_date:
            date.fromisoformat(assertion_date)
            if assertion_date>=cutoff:
                result['status']='record_dates_inconsistent_for_citing_submission'
                return result
        acc=assertion.find('ClinVarAccession')
        label=acc.get('Accession')+'.'+acc.get('Version') if acc is not None else 'UNKNOWN'
        paths.extend(label+':'+p for p in matched)
        if assertion.get('ContributesToAggregateClassification')=='true':contributing.append(label)
    result.update(variant_evidence_citation=bool(paths),contributing_submission_citation=bool(contributing),
        contributing_submission_accessions=';'.join(sorted(set(contributing))),evidence_paths=';'.join(sorted(set(paths))))
    result['status']=('allele_not_confirmed' if not result['allele_matches'] else 'dated_aggregate_support' if contributing else
        'dated_variant_citation_without_contributing_submission' if paths else 'own_citation_not_in_selected_version')
    return result
