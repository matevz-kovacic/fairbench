"""Prepare a provenance-limited HPO control; does not run or score any tool.

Delete HPOA evidence rows whose parseable publication references all belong to
the specified report family. Unknown support is retained. Gene/phenotype rows
are removed only when all corresponding positive HPOA support was removed.
No gene-disease mapping or unrecorded source is claimed to have been cleansed.
Native untreated reconstruction must be verified before experimental use.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path


def publication(value):
    value=value.strip()
    if re.fullmatch(r'PMID:[1-9][0-9]*',value,re.I):
        return value.upper()
    value=re.sub(r'^https?://(?:dx\.)?doi\.org/', 'DOI:', value, flags=re.I)
    if re.fullmatch(r'DOI:10\.[0-9]{4,9}/\S+',value,re.I):
        return 'DOI:'+value[4:].lower()
    return None


def support(reference, targets):
    # Unexpected separators or tokens are unknown, never grounds for deletion.
    values=[x.strip() for x in re.split(r'[;|]',reference) if x.strip()]
    parsed=[publication(x) for x in values]
    if not values or any(x is None for x in parsed):
        return 'unknown_support_retained'
    if all(x in targets for x in parsed):
        return 'source_exclusive_removed'
    return 'other_publication_support_retained'


def sha256(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def hpoa(source, output, targets):
    """Return positive (disease,HPO) assertions losing all recorded support."""
    source,output=Path(source),Path(output)
    if source.resolve()==output.resolve():
        raise ValueError('Never alter a source file')
    counts=Counter()
    assertions=defaultdict(Counter)
    columns=None
    try:
        with source.open('rb') as reading,output.open('xb') as writing:
            for number,raw in enumerate(reading,1):
                line=raw.decode('utf-8-sig').rstrip('\r\n')
                possible=line.removeprefix('#').split('\t')
                if columns is None and {'database_id','hpo_id','qualifier','reference'}<=set(possible):
                    if len(possible)!=len(set(possible)):
                        raise ValueError('Duplicate HPOA columns')
                    columns=possible;writing.write(raw);continue
                if not line or line.startswith('#'):
                    writing.write(raw);continue
                if columns is None:
                    raise ValueError('HPOA header was not found')
                values=line.split('\t')
                if len(values)!=len(columns):
                    raise ValueError('Malformed HPOA row '+str(number))
                row=dict(zip(columns,values))
                if row['qualifier'] not in ('','NOT'):
                    raise ValueError('Unrecognized HPOA qualifier')
                decision=support(row['reference'],targets)
                counts[decision]+=1
                if row['qualifier']=='':
                    assertions[(row['database_id'],row['hpo_id'])][decision]+=1
                if decision!='source_exclusive_removed':
                    writing.write(raw)
        if columns is None:
            raise ValueError('Empty or unsupported HPOA file')
    except BaseException:
        # An existing destination must not be deleted after open('xb') failed.
        if 'writing' in locals():
            output.unlink(missing_ok=True)
        raise
    removed={key for key,c in assertions.items() if c['source_exclusive_removed']==sum(c.values())}
    counts['positive_assertions_all_support_removed']=len(removed)
    counts['positive_assertions_with_recorded_support']=len(assertions)
    return removed,set(assertions),dict(counts)


def gene_rows(source, output, removed, supported):
    """Filter the exact native input, keeping unmatched provenance unknown."""
    source,output=Path(source),Path(output)
    if source.resolve()==output.resolve():
        raise ValueError('Never alter a source file')
    counts=Counter()
    try:
        with source.open('rb') as reading,output.open('xb') as writing:
            raw=reading.readline()
            line=raw.decode('utf-8-sig').rstrip('\r\n')
            if line.startswith('#Format: '):
                columns=line.removeprefix('#Format: ').split('<tab>')
                disease,term='disease-ID for link','HPO-Term-ID'
            else:
                columns=line.split('\t');disease,term='disease_id','hpo_id'
            if disease not in columns or term not in columns or len(columns)!=len(set(columns)):
                raise ValueError('Gene annotations lack unambiguous disease/HPO provenance')
            writing.write(raw)
            for number,raw in enumerate(reading,2):
                line=raw.decode('utf-8-sig').rstrip('\r\n')
                if not line or line.startswith('#'):
                    writing.write(raw);continue
                values=line.split('\t')
                if len(values)!=len(columns):
                    raise ValueError('Malformed gene annotation row '+str(number))
                row=dict(zip(columns,values));key=(row[disease],row[term])
                if key in removed:
                    counts['source_exclusive_rows_removed']+=1
                else:
                    counts['unmatched_provenance_retained' if key not in supported else 'supported_rows_retained']+=1
                    writing.write(raw)
    except BaseException:
        if 'writing' in locals():
            output.unlink(missing_ok=True)
        raise
    return dict(counts)


def prepare(hpoa_source, destination, target_references, *, genes_source=None):
    """Build a new control directory, refusing replacement of previous work."""
    targets={publication(x) for x in target_references}
    if None in targets:
        raise ValueError('Every target reference must be an explicit PMID or DOI')
    destination=Path(destination)
    destination.mkdir(parents=True,exist_ok=False)
    removed,supported,counts=hpoa(hpoa_source,destination/'phenotype.hpoa',targets)
    report={'status':'prepared_not_native_validated','target_references':sorted(targets),
            'scope':'recorded source-exclusive HPO phenotype evidence; not all source-derived knowledge',
            'hpoa':{'input_sha256':sha256(hpoa_source),'output_sha256':sha256(destination/'phenotype.hpoa'),'counts':counts},
            'positive_assertions_removed':[list(x) for x in sorted(removed)],
            'gene_disease_links':'not directly modified',
            'unknown_provenance':'retained; not certified independent',
            'derived_quantities':'native rebuild required; not performed by this utility'}
    if genes_source is not None:
        counts=gene_rows(genes_source,destination/'genes_to_phenotype.txt',removed,supported)
        report['genes']={'input_sha256':sha256(genes_source),'output_sha256':sha256(destination/'genes_to_phenotype.txt'),'counts':counts}
    (destination/'intervention.json').write_text(json.dumps(report,indent=2)+'\n')
    return report
