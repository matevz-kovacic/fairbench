"""Inspect preserved native variant-store lookups, without inferring causality."""
import base64
import csv
import hashlib
import re

from .integrity import require, write_csv, write_json


def read_lookup(path):
    rows = {}
    with path.open(encoding='utf-8', newline='') as stream:
        for row in csv.DictReader(stream, delimiter='\t'):
            require(row['patient_id'] not in rows, 'Duplicate variant lookup patient')
            payload = base64.b64decode(row['payload_base64'], validate=True)
            text = base64.b64decode(row['text_base64'], validate=True).decode('utf-8')
            require(row['found'].lower() in ('true', 'false'), 'Invalid found flag')
            found = row['found'].lower() == 'true'
            if found:
                require(hashlib.sha256(payload).hexdigest() == row['payload_sha256'], 'Lookup payload hash mismatch')
            else:
                require(not payload and not text, 'Missing lookup has a payload')
            row.update(found=found, text=text)
            rows[row['patient_id']] = row
    return rows


def run(root, output):
    old = read_lookup(root / 'nf1' / '1802_hg38-lookups.tsv')
    new = read_lookup(root / 'nf1' / '1805_hg38-lookups.tsv')
    require(set(old) == set(new), 'Lookup patient sets differ')
    results = []
    for patient in sorted(old):
        a, b = old[patient], new[patient]
        allele = tuple(a[k] for k in ('chr', 'pos', 'ref', 'alt'))
        require(allele == tuple(b[k] for k in ('chr', 'pos', 'ref', 'alt')), 'Variant coordinates changed')
        changed = a['payload_sha256'] != b['payload_sha256']
        clinvar_a, clinvar_b = ('clinVar {' in a['text']), ('clinVar {' in b['text'])
        primary = re.search(r'primaryInterpretation:\s*(\S+)', b['text'])
        results.append(dict(patient_id=patient, allele=':'.join(allele), old_found=a['found'], new_found=b['found'],
            payload_changed=changed, old_clinvar_block=clinvar_a, new_clinvar_block=clinvar_b,
            new_primary_interpretation=primary.group(1) if primary else '',
            old_payload_sha256=a['payload_sha256'], new_payload_sha256=b['payload_sha256'],
            old_native_text=a['text'], new_native_text=b['text']))
    write_csv(output / 'exomiser-nf1-record-differences.csv', results)
    report = dict(status='record_differences_verified', patients=len(results),
        distinct_alleles=len({r['allele'] for r in results}),
        found_in_both=sum(r['old_found'] and r['new_found'] for r in results),
        missing_in_both=sum(not r['old_found'] and not r['new_found'] for r in results),
        changed_patient_records=sum(r['payload_changed'] for r in results),
        changed_distinct_alleles=len({r['allele'] for r in results if r['payload_changed']}),
        acquired_clinvar_block=sum(not r['old_clinvar_block'] and r['new_clinvar_block'] for r in results),
        established='Differences between exact archived variant-store lookup records',
        not_established=['Date of first public availability of each assertion',
                         'Derivation from these patients or their publications',
                         'Which changed record caused a native ranking change'],
        native_reader='Preserved Exomiser 13.3.0 compatibility reader; not a contemporaneous diagnostic run',
        payload_note='Binary payload hashes and supplied native text are preserved. This audit does not decode protobuf independently.',
        new_native_runs=0)
    write_json(output / 'exomiser-verification.json', report)
    return report
