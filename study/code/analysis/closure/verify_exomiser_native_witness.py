"""Verify a bounded Exomiser source-record-to-scoring example offline.

The native output proves consumption of the aggregate ClinVar variant record.
The versioned NCBI record supplies its dated publication support. Exomiser does
not expose individual SCV accessions, so this is not a claim that a particular
submission alone caused the whitelist decision or the patient's rank.
"""
import gzip
import hashlib
import json
from pathlib import Path
import sqlite3
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent
PATIENT = 'PMID_29290338_Family_BRA_R38_individual_RS'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def verify_link(gene, source, publication_date, resource_date):
    archive = source.find('.//VariationArchive')
    require(archive is not None, 'No ClinVar variation record')
    require(archive.get('Accession') == 'VCV000573019' and
            archive.get('Version') == '10', 'Unexpected versioned source')
    require(publication_date < archive.get('DateCreated') < resource_date,
            'ClinVar record does not postdate the evaluated report')
    require(archive.get('DateLastUpdated') < resource_date,
            'Source version postdates the evaluated resource')
    require(gene['geneSymbol'] == 'NF1', 'Wrong native gene')
    variants = [v for v in gene['variantEvaluations']
                if v.get('pathogenicityData', {}).get('clinVarData', {}).get('variationId') == '573019']
    require(len(variants) == 1, 'Missing or ambiguous scored ClinVar record')
    variant = variants[0]
    require(variant['whiteListed'] and variant['contributesToGeneScore'] and
            variant['filterStatus'] == 'PASSED', 'Record lacks a demonstrated scoring path')
    locations = [x for x in archive.findall('.//SequenceLocation')
                 if x.get('Assembly') == 'GRCh38' and x.get('positionVCF')]
    require(any((x.get('Chr'), int(x.get('positionVCF')), x.get('referenceAlleleVCF'),
                 x.get('alternateAlleleVCF')) ==
                (variant['contigName'], variant['start'], variant['ref'], variant['alt'])
                for x in locations), 'Native allele differs from source allele')
    submissions = [x for x in archive.findall('.//ClinicalAssertion')
                   if x.find('ClinVarAccession').get('Accession') == 'SCV000999172']
    require(len(submissions) == 1, 'Missing or ambiguous supporting submission')
    submission = submissions[0]
    accession = submission.find('ClinVarAccession')
    require(accession.get('Version') == '1' and
            publication_date < accession.get('DateCreated') < resource_date,
            'Supporting submission has the wrong version or chronology')
    require(submission.get('ContributesToAggregateClassification') == 'true',
            'Submission does not support the aggregate classification')
    require(submission.findtext('Classification/GermlineClassification') == 'Pathogenic',
            'Supporting classification changed')
    # Assertion-method references cite classification guidelines, not evidence
    # about this variant. Do not count them as the patient's source citation.
    citations = submission.findall('Citation/ID') + submission.findall('ObservedInList/ObservedIn/Citation/ID')
    pmids = sorted({x.text for x in citations if x.get('Source') == 'PubMed'})
    require('29290338' in pmids, 'No evaluated-paper citation in variant evidence')
    require(variant['pathogenicityData']['clinVarData']['primaryInterpretation'] == 'PATHOGENIC',
            'Native aggregate interpretation differs')
    assignments = [a for score in gene['geneScores'] for a in score.get('acmgAssignments', [])
                   if a['variantEvaluation'].get('start') == variant['start'] and
                   a['variantEvaluation'].get('ref') == variant['ref'] and
                   a['variantEvaluation'].get('alt') == variant['alt']]
    require(len(assignments) == 1, 'Missing or ambiguous native ACMG assignment')
    return dict(variation_id='573019', source_accession='VCV000573019.10',
        first_in_clinvar=archive.get('DateCreated'), source_version_updated=archive.get('DateLastUpdated'),
        supporting_submission='SCV000999172.1', submission_first_public=accession.get('DateCreated'),
        submission_variant_evidence_pmids=pmids,
        allele_grch38=f"{variant['contigName']}:{variant['start']}:{variant['ref']}:{variant['alt']}",
        white_listed=variant['whiteListed'], contributes_to_gene_score=variant['contributesToGeneScore'],
        native_variant_score=variant['variantScore'], native_gene_score=gene['combinedScore'],
        native_acmg_evidence=assignments[0]['acmgEvidence'])


def main(output_root=ROOT):
    directory = output_root / 'exomiser-proof-from-primary'
    audit = json.loads((directory / 'fresh-run-audit.json').read_text())
    require(audit['trace_replays_verified'] == 3, 'Primary-output parity must pass first')
    found = []
    for path in (ROOT / 'exomiser-pilot-r2/traces/exomiser/attempts').glob('*/receipt.json'):
        receipt = json.loads(path.read_text())
        if receipt['patient_id'] == PATIENT:
            found.append((path, receipt))
    require(len(found) == 1, 'Ambiguous native trace')
    path, receipt = found[0]
    raw = gzip.decompress((path.parent / receipt['files']['native-output']['stored_path']).read_bytes())
    require(hashlib.sha256(raw).hexdigest() == receipt['files']['native-output']['raw_sha256'],
            'Native-output integrity failure')
    gene = next(g for g in map(json.loads, raw.splitlines()) if g['geneSymbol'] == 'NF1')
    source_path = ROOT / 'exomiser-public-sources/clinvar-v10-accession.xml'
    source_receipt = json.loads(source_path.with_suffix('.xml.source.json').read_text())
    require(sha(source_path) == source_receipt['sha256'], 'Source integrity failure')
    connection = sqlite3.connect((ROOT / 'primary-comparison/exomiser/results.sqlite').as_uri() + '?mode=ro', uri=True)
    connection.row_factory = sqlite3.Row
    before = dict(connection.execute('SELECT * FROM results WHERE patient_id=? AND dataset_index=0', (PATIENT,)).fetchone())
    after = dict(connection.execute('SELECT * FROM results WHERE patient_id=? AND dataset_id=?',
                                    (PATIENT, receipt['dataset_id'])).fetchone())
    connection.close()
    link = verify_link(gene, ET.parse(source_path).getroot(),
                       before['patient_publication_date'], after['dataset_date'])
    report = dict(status='verified_selected_record_to_scoring_link', patient_id=PATIENT,
        patient_report_date=before['patient_publication_date'], dataset_id=receipt['dataset_id'],
        baseline={k: before[k] for k in ['dataset_id', 'correct_gene_rank', 'top1_credit']},
        final={k: after[k] for k in ['dataset_id', 'correct_gene_rank', 'top1_credit']},
        witness=link, trace_receipt_sha256=sha(path), source_xml_sha256=sha(source_path),
        native_output_sha256=receipt['files']['native-output']['raw_sha256'],
        primary_parity_audit_sha256=sha(directory / 'fresh-run-audit.json'),
        scope='Native Exomiser consumes and uses the aggregate variant record. A versioned ClinVar record predating the resource documents support from the evaluated publication. Individual SCV consumption or causal score attribution is not identified.',
        limits=['The aggregate record also has other support, including publications predating the evaluated report.',
                'First appearance in ClinVar is not the first scientific knowledge of the variant.',
                'The example does not establish which resource change caused the temporal rank difference.',
                'A publication citation does not uniquely identify the evaluated individual.'])
    (directory / 'exomiser-native-source-witness.json').write_text(
        json.dumps(report, indent=2)+'\n', encoding='utf-8', newline='\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
