"""Tests for scientific evidence boundaries, not just parsing success."""
import xml.etree.ElementTree as ET
import qualify_clinvar_snapshots as audit


def fixture(monkeypatch,citation,contributes='true',alt='G'):
    root=ET.fromstring(f'''<VariationArchive Accession="VCV000573019" Version="10" DateLastUpdated="2025-08-09">
      <ClassifiedRecord><SimpleAllele><Location><SequenceLocation Assembly="GRCh38" Chr="17"
      positionVCF="31229155" referenceAlleleVCF="T" alternateAlleleVCF="{alt}"/></Location></SimpleAllele>
      <ClinicalAssertionList><ClinicalAssertion ContributesToAggregateClassification="{contributes}">
      <ClinVarAccession Accession="SCV000999172" Version="1"/>
      <Classification><GermlineClassification>Pathogenic</GermlineClassification></Classification>{citation}
      </ClinicalAssertion></ClinicalAssertionList></ClassifiedRecord></VariationArchive>''')
    monkeypatch.setattr(audit,'read',lambda accession:root)
    return dict(patient_id='PMID_29290338_patient',chr='17',pos='31229155',ref='T',alt='G',
                variation_id='573019',pmid='29290338')


def test_assertion_method_reference_is_not_variant_evidence(monkeypatch):
    row=fixture(monkeypatch,'<AssertionMethod><Citation><ID Source="PubMed">29290338</ID></Citation></AssertionMethod>')
    result=audit.inspect(row,'VCV000573019.10')
    assert result['status']=='own_citation_not_in_selected_version'


def test_observation_citation_in_contributing_submission(monkeypatch):
    row=fixture(monkeypatch,'<ObservedInList><ObservedIn><Citation><ID Source="PubMed">29290338</ID></Citation></ObservedIn></ObservedInList>')
    result=audit.inspect(row,'VCV000573019.10')
    assert result['status']=='dated_aggregate_support'
    assert result['contributing_submission_accessions']=='SCV000999172.1'


def test_citation_does_not_override_wrong_allele(monkeypatch):
    row=fixture(monkeypatch,'<Citation><ID Source="PubMed">29290338</ID></Citation>',alt='C')
    assert audit.inspect(row,'VCV000573019.10')['status']=='allele_not_confirmed'


def test_missing_contribution_flag_does_not_prove_aggregate_contribution(monkeypatch):
    row=fixture(monkeypatch,'<Citation><ID Source="PubMed">29290338</ID></Citation>',contributes='')
    result=audit.inspect(row,'VCV000573019.10')
    assert result['variant_evidence_citation']
    assert not result['contributing_submission_citation']
    assert result['status']=='dated_variant_citation_without_contributing_submission'


def test_no_dated_version_is_unresolved_not_a_negative_reference_test(monkeypatch):
    row=fixture(monkeypatch,'<Citation><ID Source="PubMed">29290338</ID></Citation>')
    result=audit.inspect(row,'')
    assert result['status']=='no_cached_version_with_eligible_last_updated_date'


def test_observed_data_citation_is_variant_evidence(monkeypatch):
    row=fixture(monkeypatch,'<ObservedInList><ObservedIn><ObservedData><Citation><ID Source="PubMed">29290338</ID></Citation></ObservedData></ObservedIn></ObservedInList>')
    assert audit.inspect(row,'VCV000573019.10')['status']=='dated_aggregate_support'


def test_classification_citation_is_variant_evidence(monkeypatch):
    row=fixture(monkeypatch,'<Classification><Citation><ID Source="PubMed">29290338</ID></Citation></Classification>')
    assert audit.inspect(row,'VCV000573019.10')['status']=='dated_aggregate_support'


def test_observation_method_citation_is_not_variant_evidence(monkeypatch):
    row=fixture(monkeypatch,'<ObservedInList><ObservedIn><Method><Citation><ID Source="PubMed">29290338</ID></Citation></Method></ObservedIn></ObservedInList>')
    assert audit.inspect(row,'VCV000573019.10')['status']=='own_citation_not_in_selected_version'


def test_source_cutoff_uses_date_not_last_evaluated(monkeypatch):
    import pytest
    row=fixture(monkeypatch,'<Citation><ID Source="PubMed">29290338</ID></Citation>')
    with pytest.raises(ValueError,match='newer than'):
        audit.inspect(row,'VCV000573019.10',cutoff='2025-08-09')
    assert audit.inspect(row,'VCV000573019.10',cutoff='2025-08-10')['status']=='dated_aggregate_support'


def test_somatic_only_assertion_does_not_qualify_germline_support(monkeypatch):
    row=fixture(monkeypatch,'<Citation><ID Source="PubMed">29290338</ID></Citation>')
    root=audit.read('VCV000573019.10')
    classification=root.find('.//ClinicalAssertion/Classification')
    classification.remove(classification.find('GermlineClassification'))
    ET.SubElement(classification,'SomaticClinicalImpact').text='Tier I'
    assert audit.inspect(row,'VCV000573019.10')['status']=='own_citation_not_in_selected_version'


def test_future_citing_submission_is_not_qualified_by_older_outer_record(monkeypatch):
    row=fixture(monkeypatch,'<Citation><ID Source="PubMed">29290338</ID></Citation>')
    root=audit.read('VCV000573019.10')
    root.find('.//ClinicalAssertion').set('DateLastUpdated','2026-02-09')
    result=audit.inspect(row,'VCV000573019.10')
    assert result['status']=='record_dates_inconsistent_for_citing_submission'
    assert not result['contributing_submission_citation']
