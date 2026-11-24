"""Run portable sign-regression checks; optionally exercise the pinned native LIRICAL CLI."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def execute(args):
    result = subprocess.run(list(map(str, args)), capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(result.stdout + "\n" + result.stderr)
    return result.stdout


def native_check(archive):
    from lirical.measurement import input_audit, native
    pin = json.loads((ROOT/'lirical/resources.json').read_text())["engine"]
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == pin['sha256']
    with tempfile.TemporaryDirectory(prefix="fairbench-signed-native-") as temp:
        work = Path(temp).resolve()
        with zipfile.ZipFile(archive) as source:
            for name in source.namelist():
                if name.endswith('.jar'):
                    target = (work/name).resolve()
                    assert target.is_relative_to(work)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(source.read(name))
        jar = work/'lirical-cli-2.4.1/lirical-cli-2.4.1.jar'
        dependencies = os.pathsep.join(map(str, [jar, *sorted((jar.parent/'lib').glob('*.jar'))]))
        classes = work/'classes'
        classes.mkdir()
        execute(['javac', '-cp', dependencies, '-d', classes,
                 ROOT/'lirical/engine/PhenotypeAudit.java', ROOT/'lirical/engine/CliPhenotypeProbe.java'])
        cp = os.pathsep.join((str(classes), dependencies))
        iri = lambda t: 'http://purl.obolibrary.org/obo/' + t.replace(':', '_')
        nodes = [{'id': iri(t), 'lbl': t, 'type': 'CLASS'} for t in
                 ('HP:0000001', 'HP:0000118', 'HP:0001250', 'HP:0004322', 'HP:0010001')]
        edges = [{'sub': iri(a), 'pred': 'is_a', 'obj': iri(b)} for a,b in
                 (('HP:0000118','HP:0000001'), ('HP:0001250','HP:0000118'),
                  ('HP:0004322','HP:0000118'), ('HP:0010001','HP:0004322'))]
        graph = {'graphs': [{'id': 'http://purl.obolibrary.org/obo/hp.owl',
                 'meta': {'version': 'http://purl.obolibrary.org/obo/hp/releases/2026-01-01/hp.owl'},
                 'nodes': nodes, 'edges': edges}]}
        (work/'hp.json').write_text(json.dumps(graph), encoding='utf-8')
        (work/'input.vcf').write_text('##fileformat=VCFv4.2\n', encoding='utf-8')
        snapshot = SimpleNamespace(directory=work, variants=work/'variants', clinvar=work/'clinvar')
        engine = SimpleNamespace(jar=jar, classpath=cp)
        settings = dict(java_memory_gb=1, transcripts='REFSEQ', parallelism=1, validation_policy='LENIENT')
        patient = SimpleNamespace(patient_id='signed', hpo_ids=('HP:0001250',),
            excluded_hpo_ids=('HP:0004322','HP:0010001','HP:9999999'), sex='FEMALE',
            assembly='hg38', vcf=work/'input.vcf')
        plain = SimpleNamespace(**{**vars(patient), 'patient_id': 'positive-only', 'excluded_hpo_ids': ()})
        expected = input_audit.prepare([patient, plain], snapshot, engine, settings, work)
        checked = []
        for case in (patient, plain):
            command = native.command(case, snapshot, engine, settings, work)
            cli = command[command.index('prioritize')+1:]
            target = work/(case.patient_id+'.json')
            execute(['java','-cp',cp,'CliPhenotypeProbe',work/'hp.json','LENIENT',target,*cli])
            actual = json.loads(target.read_text())
            report = input_audit.validate(case, expected[case.patient_id], actual, 'LENIENT')
            checked.append({'patient_id':case.patient_id, 'native_consumed':report['native_consumed'],
                            'issues':expected[case.patient_id]['issues']})
            if case is patient:
                assert actual['excludedPhenotypicFeatures'] == ['HP:0004322']
                # Reproduce the old omission through the actual native CLI parser.
                index = cli.index('--negated-phenotypes')
                del cli[index:index+2]
                execute(['java','-cp',cp,'CliPhenotypeProbe',work/'hp.json','LENIENT',target,*cli])
                try:
                    input_audit.validate(case, expected[case.patient_id], json.loads(target.read_text()), 'LENIENT')
                except ValueError:
                    pass
                else:
                    raise AssertionError('The gate accepted the old negative-phenotype omission')
        return {'pinned_distribution_sha256':pin['sha256'], 'scope':'Native CLI ingestion and sanitation; no disease or variant ranking',
                'cases':checked, 'old_omission_rejected':True,
                'java':execute(['java','--version']).splitlines()[0]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--native-lirical', type=Path)
    parser.add_argument('--phrank-archive', type=Path)
    parser.add_argument('--phen2disease-sources', type=Path)
    parser.add_argument('--report', type=Path)
    options = parser.parse_args()
    if options.phrank_archive:
        os.environ['PHRANK_TEST_ARCHIVE'] = str(options.phrank_archive.resolve())
    if options.phen2disease_sources:
        os.environ['PHEN2DISEASE_TEST_SOURCES'] = str(options.phen2disease_sources.resolve())
    names=[]
    for folder in ('patients','common/data','lirical','phrank','phen2disease','exomiser/measurement'):
        if not (ROOT/folder).exists():
            continue
        names.extend('.'.join(p.relative_to(ROOT).with_suffix('').parts)
                     for p in sorted((ROOT/folder).rglob('test_*.py')))
    result=unittest.TextTestRunner(verbosity=1).run(unittest.defaultTestLoader.loadTestsFromNames(names))
    if not result.wasSuccessful():
        raise SystemExit(1)
    report={'tests':result.testsRun,'skipped':len(result.skipped),'passed':True,
            'python':sys.version,'phenotype_policy':'explicit-phenotype-signs-v1'}
    if options.native_lirical:
        report['native_lirical']=native_check(options.native_lirical)
    if options.report:
        options.report.parent.mkdir(parents=True,exist_ok=True)
        options.report.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report,indent=2))


if __name__=='__main__':
    main()
