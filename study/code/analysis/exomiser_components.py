"""Rebuild native human-model evidence from the new Exomiser execution.

Archive and member hashes come from that execution, never a prior result
bundle. Source declarations are reacquired from the provider. Unknown source
versions remain unresolved. This command does not remove database records.
"""
from collections import defaultdict
import argparse
import csv
import html
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile

import pandas as pd

sys.path.insert(0, "/app")
sys.path.insert(0, "/opt/analysis")
sys.path.insert(0, "/opt/audit")
from common import http, parallel_acquisition
from exomiser.exomiser_engine import runtime as engine_runtime
from exomiser.adapters.java import classpath
from source_audit.provenance import reference_set
import fresh_analysis as native
from proof_stats import accounting
import hpo_source_reader


def resource_plan(statuses, records):
    resources, selection = {}, {}
    for row in statuses.itertuples():
        if row.dataset_id not in set(records.dataset_id):
            continue
        state = json.loads(row.status)
        held = [a for a in state['acquisition']['archives'] if a['component'].endswith('_phenotype')]
        native.require(len(held) == 1, 'Expected exactly one consumed phenotype archive')
        a = held[0]
        members = [(n, v) for n, v in a['members'].items() if n.endswith(('_phenotype.h2.db', '_phenotype.mv.db'))]
        native.require(len(members) == 1, 'Ambiguous native phenotype store')
        name, identity = members[0]
        item = dict(component=a['component'], url=a['url'], archive_sha256=a['sha256'],
                    member=name, member_sha256=identity['sha256'], member_bytes=identity['bytes'])
        native.require(a['component'] not in resources or resources[a['component']] == item,
                       'Different bytes recorded for the same phenotype component')
        resources[a['component']] = item
        selection[row.dataset_id] = a['component']
    native.require(set(selection) == set(records.dataset_id), 'Missing consumed resource receipt')
    return resources, selection


def load_runtime(directory, work):
    freeze = native.read_json(directory/'manifest.json')['freeze']['provenance']
    with zipfile.ZipFile(directory/'evidence/engine.zip') as archive:
        raw = archive.read('engine.json')
    import hashlib
    native.require(hashlib.sha256(raw).hexdigest() == freeze['engine']['sha256'], 'Engine evidence differs from primary run')
    record = json.loads(raw)
    selected = record
    native.require(isinstance(selected, dict), 'Engine selection missing from native evidence')
    runtime = engine_runtime.prepare(selected, work, {})
    for name in ('engine_sha256', 'dependencies'):
        native.require(runtime['identity'][name] == freeze['runtime'][name], 'Native runtime bytes differ: '+name)
    return runtime


def run_java(runtime, source, args, folder, label, *, legacy=False, heap='6g'):
    command = ['java', '-Xmx'+heap, '-cp', classpath({'runtime':runtime}, 'pinned_h2_legacy' if legacy else 'pinned'),
               str(source), *map(str, args)]
    with (folder/(label+'.log')).open('wb') as log:
        subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=21600)
    return command


def native_export(item, runtime, work, output):
    folder, retained = work/item['component'], output/item['component']
    folder.mkdir(parents=True, exist_ok=True)
    retained.mkdir(parents=True, exist_ok=True)
    source = Path(__file__).with_name('NativeHumanProfiles.java')
    identity = dict(resource=item, runtime=runtime['identity']['dependencies'], source_sha256=native.sha(source))
    receipt = retained/'export.json'
    target = folder/Path(item['member']).name
    if receipt.exists():
        old = native.read_json(receipt)
        native.require(old['identity'] == identity and all(native.sha(retained/n) == h for n,h in old['outputs'].items()),
                       'Changed native export; use a fresh output directory')
        if target.exists():
            native.require(native.sha(target) == item['member_sha256'], 'Native store changed after export')
            return target, retained/'native-human-profiles.tsv', old
        # Results may outlive reconstructible scratch. Reacquire an absent
        # store instead of returning a nonexistent path to the native scorer.
    archive = http.download_file(item['url'], folder/'original.zip', expected_sha256=item['archive_sha256'])
    # Extract one explicitly named member, never an archive-controlled path.
    if not target.exists():
        native.require(shutil.disk_usage(folder).free > item['member_bytes'] + 20*2**30,
                       'Insufficient space for authenticated native store')
        with zipfile.ZipFile(archive) as z, z.open(item['member']) as stream:
            native.require(z.getinfo(item['member']).file_size == item['member_bytes'], 'Unexpected member size')
            temporary = target.with_suffix(target.suffix+'.partial')
            with temporary.open('wb') as dest:
                shutil.copyfileobj(stream, dest, 2**20)
        native.require(native.sha(temporary) == item['member_sha256'], 'Native member hash mismatch')
        temporary.replace(target)
    native.require(native.sha(target) == item['member_sha256'], 'Native member changed')
    table = retained/'native-human-profiles.tsv'
    command = run_java(runtime, source, [target, table], retained, 'native-export', legacy=target.name.endswith('.h2.db'))
    matches = re.findall(r'^MODELS\tHUMAN\t(\d+)\t(\d+)\t([0-9a-f]{64})$', (retained/'native-export.log').read_text(), re.M)
    native.require(len(matches) == 1, 'Native consumer export did not complete')
    count, terms, checksum = matches[0]
    native.require(native.sha(target) == item['member_sha256'], 'Read-only native export modified input')
    report = dict(status='passed', identity=identity, command=command,
                  model_digest=dict(models=int(count),phenotype_terms=int(terms),sha256=checksum),
                  outputs={p.name:native.sha(p) for p in (table,retained/'native-export.log')})
    native.save_json(receipt, report)
    return target, table, report


def declared_source(pin, work):
    if not pin.get('hpo_annotation_date'):
        return None, dict(status='annotation_source_version_unresolved', provider=pin['evidence_urls'])
    folder = work/'sources'/pin['hpo_annotation_date']
    folder.mkdir(parents=True, exist_ok=True)
    # A pinned HPOA alone does not establish that Exomiser used that release.
    # Require the provider's declaration as well. A changed page fails visibly.
    page = http.download_file(pin['evidence_urls'], folder/'provider.html')
    text = re.sub(r'<[^>]*>', ' ', html.unescape(page.read_text(encoding='utf-8')))
    text = re.sub(r'\s+', ' ', text)
    pattern = r'HPO\s+annotations\s*[:=]?\s*'+re.escape(pin['hpo_annotation_date'])
    native.require(re.search(pattern,text,re.I), 'Provider does not declare pinned HPO annotation version')
    hpo = http.download_file(pin['url'], folder/'phenotype.hpoa', expected_sha256=pin['sha256'])
    return hpo, dict(status='declared_source_acquired',provider=pin['evidence_urls'],
                    provider_sha256=native.sha(page),date=pin['hpo_annotation_date'],url=pin['url'],sha256=native.sha(hpo))


def source_profiles(table, hpo):
    profiles, support, aspects = defaultdict(set), defaultdict(set), defaultdict(set)
    with table.open(encoding='utf-8',newline='') as stream:
        for row in csv.DictReader(stream,delimiter='\t'):
            for term in row['HP_ID'].split(','):
                if term not in ('', '\\N'):
                    profiles[row['GENE_ID']].add((row['DISEASE_ID'],term))
    if hpo is not None:
        with hpo.open(encoding='utf-8-sig',newline='') as stream:
            # Annotation releases before 2023 name their columns in a header
            # line that itself starts with '#'. The shared reader accepts the
            # two published layouts and stops on any other header or on a row
            # whose column count differs; it never guesses a layout.
            for row in hpo_source_reader.rows(stream):
                if row['qualifier']:
                    continue
                key = row['database_id'],row['hpo_id']
                aspects[key].add(row['aspect'])
                if row['aspect']=='P':
                    support[key].update(reference_set(row['reference']))
    return profiles,support,aspects


def classify(frame, pairs, profiles, support, aspects, *, resolved):
    baseline = pairs.set_index('patient_id')
    cases, witnesses = [], []
    for r in frame.to_dict('records'):
        b = baseline.loc[r['patient_id']]
        diag = json.loads(r['diagnostics'])
        gene, pub = str(diag['expected_gene']['entrez_id']), b.publication_cluster
        profile = profiles[gene]
        own = [key for key in profile if support.get(key)=={pub}]
        mixed = [key for key in profile if pub in support.get(key,set()) and key not in own]
        group = ('source_version_unresolved' if not resolved else
                 'exclusive_recorded_support_present' if own else 'mixed_recorded_support_only' if mixed else
                 'no_own_support_traced' if profile else 'no_human_profile')
        cases.append(dict(patient_id=r['patient_id'],publication=pub,gene_id=gene,dataset_id=r['dataset_id'],
            support_group=group,native_profile_pairs=len(profile),exclusive_source_pairs=len(own),mixed_source_pairs=len(mixed),
            unresolved_pairs=sum(k not in support and not aspects.get(k,set()) & {'I','C'} for k in profile),
            baseline_top1=b.top1_credit_baseline,final_top1=r['top1_credit']))
        for disease,term in sorted(own+mixed):
            witnesses.append(dict(patient_id=r['patient_id'],publication=pub,gene_id=gene,disease_id=disease,hpo_id=term,
                                  recorded_support=';'.join(sorted(support[disease,term])),exclusive=(disease,term) in own))
    return pd.DataFrame(cases), pd.DataFrame(witnesses,columns=['patient_id','publication','gene_id','disease_id','hpo_id','recorded_support','exclusive'])


def components(runtime, database, pairs, folder):
    queries = []
    for r in pairs.to_dict('records'):
        diag = json.loads(r['diagnostics_latest'])
        native.require(diag['input_sha256'] == json.loads(r['diagnostics_baseline'])['input_sha256'], 'Paired patient inputs differ')
        terms = diag['phenotype_input']['source_observed_hpo_ids']
        queries.append((r['patient_id'],str(diag['expected_gene']['entrez_id']),','.join(terms)))
    query = folder/'queries.tsv'
    with query.open('w',encoding='utf-8',newline='') as stream:
        csv.writer(stream,delimiter='\t',lineterminator='\n').writerows(queries)
    source = Path(__file__).with_name('ExomiserPhenotypeComponents.java')
    output = folder/'native-components.tsv'
    identity = dict(database=native.sha(database),queries=native.sha(query),code=native.sha(source),runtime=runtime['identity']['dependencies'])
    receipt = folder/'components.json'
    if receipt.exists():
        old = native.read_json(receipt)
        native.require(old['identity']==identity and native.sha(output)==old['output_sha256'], 'Changed component replay')
    else:
        command = run_java(runtime,source,[database,query,output],folder,'components',heap='8g')
        native.require(native.sha(database)==identity['database'], 'Read-only replay modified store')
        native.save_json(receipt,dict(status='passed',identity=identity,command=command,output_sha256=native.sha(output)))
    result = pd.read_csv(output,sep='\t',keep_default_na=False,float_precision='round_trip')
    native.require(set(result.patient_id)==set(pairs.patient_id), 'Incomplete native component patient coverage')
    return result


def run(native_root, work, output, pins, *, final_only=False):
    roots=list((Path(native_root)/'exomiser').glob('*/results.sqlite'))
    native.require(len(roots)==1,'Ambiguous fresh Exomiser run')
    directory=roots[0].parent
    pairs, records, _, _, statuses, inputs = native.read_native(directory,'exomiser')
    work, output = Path(work), Path(output)
    work.mkdir(parents=True,exist_ok=True)
    output.mkdir(parents=True,exist_ok=True)
    runtime=load_runtime(directory,work/'runtime')
    resources, selection=resource_plan(statuses,records)
    final_ids=set(pairs.dataset_id_latest)
    native.require(len(final_ids)==1,'Ambiguous final resource state')
    final_id=next(iter(final_ids)); final_key=selection[final_id]
    if final_only:
        selection={final_id:final_key}; resources={final_key:resources[final_key]}
    source_pins=native.read_json(pins)
    native.require(set(resources)<=source_pins.keys(),'Unreviewed upstream source mapping')
    def prepare(key):
        target,table,receipt=native_export(resources[key],runtime,work/'native',output/'resources')
        source,source_receipt=declared_source(source_pins[key],work)
        return key,(target,table,receipt,source,source_receipt)
    prepared=dict(parallel_acquisition.ordered(prepare,sorted(resources)))
    # Re-exporting an original store is useful only if it is the same model
    # content that survived conversion into the actual scoring database.
    for row in statuses.itertuples():
        if row.dataset_id not in selection:continue
        state=json.loads(row.status)
        inspected=state.get('preservation',{})
        native.require(inspected.get('status')=='passed','Primary historical preservation check missing')
        models=[r['result']['native_models']['models']['HUMAN'] for r in inspected['semantics']['artifacts']
                if 'native_models' in r['result']]
        native.require(len(models)==1 and models[0]==prepared[selection[row.dataset_id]][2]['model_digest'],
                       'Native human export differs from primary conversion certificate')
    completed=[]
    for dataset,key in sorted(selection.items()):
        target,table,receipt,source,source_receipt=prepared[key]
        profiles,support,aspects=source_profiles(table,source)
        cases,witnesses=classify(records[records.dataset_id.eq(dataset)],pairs,profiles,support,aspects,resolved=source is not None)
        folder=output/dataset; folder.mkdir(parents=True,exist_ok=True)
        summary,draws=accounting(cases,'support_group',dataset)
        native.save_csv(folder/'cases.csv',cases);native.save_csv(folder/'source-witnesses.csv',witnesses)
        native.save_csv(folder/'summary.csv',summary)
        report=dict(status='passed',dataset_id=dataset,patients=len(cases),source=source_receipt,
                    native_profile_sha256=native.sha(table),draws_sha256=draws,
                    outputs={n:native.sha(folder/n) for n in ('cases.csv','source-witnesses.csv','summary.csv')})
        if dataset==final_id:
            scored=components(runtime,target,pairs,folder)
            linked=scored[scored.status.eq('native_component')].merge(witnesses,left_on=['patient_id','disease_id','match'],
                right_on=['patient_id','disease_id','hpo_id'],how='inner',validate='many_to_one',suffixes=('','_source'))
            native.save_csv(folder/'native-source-witnesses.csv',linked)
            report['outputs'].update({n:native.sha(folder/n) for n in ('native-components.tsv','native-source-witnesses.csv')})
            report['native_component_patients']=scored.patient_id.nunique()
        native.save_json(folder/'verification.json',report);completed.append(report)
    result=dict(status='passed',system='exomiser',scope='final' if final_only else 'all_evaluated_releases',
                native_input_hashes=inputs,code_sha256=native.sha(Path(__file__)),snapshots=completed,
                interpretation='Native component use and descriptive source accounting, not a causal accuracy decomposition. Full diagnostic parity is checked separately.')
    native.save_json(output/'verification.json',result)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--native-root',type=Path,default=Path('/runs'))
    parser.add_argument('--work',type=Path,default=Path('/proof-work'))
    parser.add_argument('--output',type=Path,default=Path('/output/exomiser'))
    parser.add_argument('--pins',type=Path,default=Path(__file__).with_name('exomiser-source-pins.json'))
    parser.add_argument('--final-only',action='store_true')
    args=parser.parse_args()
    result=run(args.native_root,args.work,args.output,args.pins,final_only=args.final_only)
    print(json.dumps(dict(status=result['status'],releases=len(result['snapshots']))))


if __name__=='__main__':main()
