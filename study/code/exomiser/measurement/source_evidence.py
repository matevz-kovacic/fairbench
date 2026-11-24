"""Retain a declared NF1 audit from a completed native output, without rescoring.

Selection is by the published source cohort, before outcomes are known. No
truth labels or audit settings enter the native command. The complete matching
gene record is preserved so later analyses can check its variant statements.
"""
import json

PUBLICATION_PREFIX = 'PMID_29290338_'


def collect(patient_id, output):
    if not patient_id.startswith(PUBLICATION_PREFIX):
        return None
    genes=[]
    with output.open(encoding='utf-8') as stream:
        for line in stream:
            if not line.strip():continue
            row=json.loads(line)
            if (row.get('geneSymbol') or row.get('geneIdentifier',{}).get('geneSymbol'))=='NF1':genes.append(row)
    if len(genes)>1:
        raise ValueError('Ambiguous native NF1 record in declared audit cohort')
    return dict(selection='All evaluated cases from PMID:29290338; fixed before scoring',
                gene_symbol='NF1',returned=bool(genes),native_record=genes[0] if genes else None)
