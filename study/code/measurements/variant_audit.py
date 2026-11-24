"""Observe consumed variant stores without changing the native experiment.

Query every normalized causal allele, including compound heterozygotes, from
the preparation receipt. Never infer store absence from a gene not being ranked.
Truth is used only by this audit, not supplied to either scoring command.
"""
import base64
import csv
import hashlib
import json
from pathlib import Path
import subprocess
from common import files


def queries(inputs):
    rows = []
    for pid, patient in sorted(inputs.items()):
        receipt = files.read_json(patient.manifest)
        if receipt['vcf_sha256'] != patient.sha256 or files.digest(patient.vcf) != patient.sha256:
            raise ValueError('Variant audit input differs from native VCF')
        variants = receipt['causal_variants']
        if not variants or patient.assembly != 'hg38':
            raise ValueError('Variant audit requires normalized GRCh38 causal alleles')
        for variant in variants:
            chrom = str(variant['chrom']).removeprefix('chr')
            chromosome = {'X': 23, 'Y': 24, 'MT': 25}.get(chrom)
            if chromosome is None: chromosome = int(chrom)
            row = (pid, str(chromosome), str(variant['pos']), variant['ref'], variant['alt'])
            if not 1 <= chromosome <= 25 or int(row[2]) < 1 or any('\t' in str(x) or '\n' in str(x) for x in row):
                raise ValueError('Invalid normalized variant key')
            rows.append(row)
    if len(set(rows)) != len(rows): raise ValueError('Duplicate normalized causal allele')
    return rows


def parse(path, expected):
    result = {pid: [] for pid, *_ in expected}
    seen = set()
    with Path(path).open(encoding='utf-8', newline='') as stream:
        for row in csv.DictReader(stream, delimiter='\t'):
            key = tuple(row[k] for k in ('patient_id','chr','pos','ref','alt'))
            identity = key + (row['store'],)
            if identity in seen or key not in expected or row['store'] not in ('alleles','clinvar'):
                raise ValueError('Unexpected/duplicate variant audit record')
            seen.add(identity)
            if row['found'] not in ('true','false'): raise ValueError('Invalid native presence flag')
            found = row['found'] == 'true'
            if found:
                raw = base64.b64decode(row['payload_base64'], validate=True)
                if hashlib.sha256(raw).hexdigest() != row['payload_sha256']:
                    raise ValueError('Variant audit payload hash mismatch')
                text = base64.b64decode(row['text_base64'], validate=True).decode('utf-8')
            else:
                if any(row[k] for k in ('payload_sha256','payload_base64','text_base64')):
                    raise ValueError('Absent variant has a payload')
                text = ''
            result[key[0]].append(dict(chrom=key[1],pos=int(key[2]),ref=key[3],alt=key[4],
                assembly='GRCh38',store=row['store'],present=found,
                payload_sha256=row['payload_sha256'],native_record_text=text))
    if seen != {r + (store,) for r in expected for store in ('alleles','clinvar')}:
        raise ValueError('Incomplete causal variant/store coverage')
    return result


def capture(inputs, variants, clinvar, classpath, directory, *, reader="exomiser"):
    rows = queries(inputs)
    source = Path(__file__).with_name({'exomiser':'VariantAudit.java','lirical':'LiricalVariantAudit.java'}[reader])
    identity = dict(stores={kind: dict(sha256=files.digest(path),name=Path(path).name)
                           for kind,path in (('alleles',variants),('clinvar',clinvar))},
                    queries_sha256=hashlib.sha256(json.dumps(rows).encode()).hexdigest(),
                    reader_sha256=files.digest(source),adapter_sha256=files.digest(Path(__file__)))
    fingerprint = hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
    directory = Path(directory)/fingerprint
    directory.mkdir(parents=True,exist_ok=True)
    query, output, manifest = directory/'queries.tsv', directory/'records.tsv', directory/'manifest.json'
    if manifest.exists():
        saved=files.read_json(manifest)
        if saved['identity'] != identity or files.digest(output) != saved['output_sha256']:
            raise ValueError('Changed variant audit; cannot resume')
    else:
        query.write_text(''.join('\t'.join(r)+'\n' for r in rows),encoding='utf-8',newline='\n')
        command=['java','-Xmx2g','-cp',classpath,str(source),str(variants),str(clinvar),str(query),str(output)]
        with (directory/'native.log').open('wb') as log:
            subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=3600)
        parse(output,set(rows))
        # A successful reader is insufficient if it modified its input stores.
        for kind,path in (('alleles',variants),('clinvar',clinvar)):
            if files.digest(path) != identity['stores'][kind]['sha256']:
                raise ValueError('Read-only variant audit changed a consumed store')
        files.write_json(manifest,dict(status='passed',identity=identity,output_sha256=files.digest(output),
            rows=2*len(rows),command=command,scope='Native exact-key presence and classification; not patient-source attribution'))
    parsed=parse(output,set(rows))
    return {pid:dict(audit_fingerprint=fingerprint,stores=identity['stores'],
                    normalized_causal_variants=values,record_sha256=files.digest(output))
            for pid,values in parsed.items()}
