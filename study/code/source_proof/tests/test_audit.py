"""Scientific failure modes and copy-only capture contracts; no diagnostic runs."""
from concurrent.futures import ThreadPoolExecutor
import gzip
import gc
import importlib.util
import json
from pathlib import Path
import tempfile
import types
import unittest
import sys
import weakref
from unittest.mock import patch

import pandas as pd

from source_audit.capture import install
from source_audit.fresh import compare_rank, unpack_checked, content_hashes, fresh_provenance, primary_database
from source_audit.integrity import read_json, safe_path, sha, verify_manifest, write_json
from source_audit.precision import full_precision_credit
from source_audit.lirical import validate_signed
from source_audit.provenance import annotation_index, category, reference_set


class ScientificGuards(unittest.TestCase):
    def test_hpoa_preserves_hash_inside_a_disease_name(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'phenotype.hpoa').write_text('# file metadata\n'
                'database_id\tdisease_name\thpo_id\tqualifier\treference\n'
                'OMIM:111400\t#111400 BLOOD GROUP\tHP:1\t\tPMID:12\n'
                '# further whole-line metadata\n'
                'OMIM:2\tOther # literal\tHP:2\t\tPMID:99\n')
            (root/'genes_to_phenotype.txt').write_text('ncbi_gene_id\tdisease_id\thpo_id\n'
                '1\tOMIM:111400\tHP:1\n2\tOMIM:2\tHP:2\n')
            actual = annotation_index(root)
            self.assertEqual(actual.owner.tolist(), ['PMID:12', 'PMID:99'])
            self.assertEqual(actual.recorded_support.tolist(), ['PMID:12', 'PMID:99'])

    def test_manifest_requires_exact_file_coverage(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); data = root/'data.txt'; data.write_text('evidence')
            write_json(root/'manifest.json', {'files': {'data.txt': {'sha256': sha(data), 'bytes': data.stat().st_size}}})
            self.assertEqual(verify_manifest(root)['files_verified'], 1)
            (root/'nested').mkdir(); extra = root/'nested/unlisted.txt'; extra.write_text('surprise')
            with self.assertRaisesRegex(ValueError, 'unlisted'):
                verify_manifest(root)
            extra.unlink(); data.unlink()
            with self.assertRaisesRegex(ValueError, 'missing'):
                verify_manifest(root)

    def test_precision_check_never_converts_failed_to_zero_credit(self):
        with self.assertRaises(ValueError): full_precision_credit('failed', '', '', 1)
        self.assertEqual(full_precision_credit('not_ranked', '', '0', 1), 0)

    def test_capture_help_creates_no_trace_directory(self):
        cli = types.SimpleNamespace(main=lambda arguments: 0)
        process = types.SimpleNamespace(_run=lambda *args: 0)
        stub = types.SimpleNamespace(cli=cli, process=process)
        entry = Path(__file__).resolve().parents[1] / 'capture_entry.py'
        with patch.dict('sys.modules', {'container_storage': stub}), patch.object(sys, 'path', list(sys.path)):
            spec = importlib.util.spec_from_file_location('capture_entry_fixture', entry)
            module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
            for option in ('--help', '-h'):
                with patch.object(sys, 'argv', ['capture_entry', 'lirical', option]), \
                     patch.object(Path, 'mkdir', side_effect=AssertionError('Help must not write storage')):
                    self.assertEqual(module.main(), 0)

    def test_fresh_export_selects_primary_date_not_trace_and_rejects_ambiguity(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in ('2026-10-23', 'source-trace-v1/abc'):
                (root/name).mkdir(parents=True); (root/name/'results.sqlite').touch()
            self.assertEqual(primary_database(root), root/'2026-10-23/results.sqlite')
            (root/'2026-11-14').mkdir(); (root/'2026-11-14/results.sqlite').touch()
            with self.assertRaises(ValueError): primary_database(root)

    def test_unknown_and_mixed_references_prevent_exclusivity(self):
        self.assertEqual(reference_set('pmid:12'), {'PMID:12'})
        self.assertEqual(reference_set('PMID:12;OMIM:123'), {'PMID:12', 'UNKNOWN'})
        self.assertEqual(reference_set(''), {'UNKNOWN'})
        self.assertEqual(reference_set('https://doi.org/10.1234/AbC'), {'DOI:10.1234/abc'})
        self.assertEqual(category(0, 0), 'gene_absent')
        self.assertEqual(category(3, 2), 'some_exclusive')

    def test_assertion_union_and_all_diseases(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'phenotype.hpoa').write_text('database_id\thpo_id\tqualifier\treference\n'
                'OMIM:1\tHP:1\t\tPMID:12\nOMIM:1\tHP:1\t\tPMID:99\n'
                'OMIM:2\tHP:2\t\tPMID:12\nOMIM:3\tHP:3\tNOT\tPMID:12\n')
            (root / 'genes_to_phenotype.txt').write_text('ncbi_gene_id\tdisease_id\thpo_id\n'
                '1\tOMIM:1\tHP:1\n1\tOMIM:2\tHP:2\n2\tOMIM:3\tHP:3\n')
            rows = annotation_index(root)
            self.assertEqual(rows.owner.tolist(), ['KEEP', 'PMID:12', 'KEEP'])
            self.assertEqual(category(2, sum(rows[rows.ncbi_gene_id == '1'].owner == 'PMID:12')), 'some_exclusive')

    def test_manifest_paths_and_duplicate_json_keys(self):
        with tempfile.TemporaryDirectory() as temp:
            for name in ('../secret', '/outside', 'a\\..\\secret'):
                with self.assertRaises(ValueError): safe_path(temp, name)
            p = Path(temp) / 'duplicate.json'; p.write_text('{"x":1,"x":2}')
            with self.assertRaises(ValueError): read_json(p)

    def test_negated_input_mismatch_is_not_a_verified_cell(self):
        expected = dict(patient_id='p', has_errors=False, source_observed=['HP:1'], source_excluded=['HP:2'],
                        native_analysis_data={'observedPhenotypicFeatures': ['HP:1'], 'excludedPhenotypicFeatures': ['HP:2']})
        consumed = {'observedPhenotypicFeatures': ['HP:1'], 'excludedPhenotypicFeatures': []}
        d = dict(input_sha256='x', rank_verified=True, native_inputs=consumed,
                 phenotype_input={'native_expected': expected, 'native_consumed': consumed})
        with self.assertRaises(ValueError):
            validate_signed(d, dict(patient_id='p', vcf_sha256='x', observed=1, absent=1))

    def test_fractional_ranking_not_integer_success(self):
        candidates = [{'score': 1, 'identifiers': {'entrez_id': str(i)}} for i in (1, 2, 3)]
        row = dict(diagnostics=json.dumps({'expected_gene': {'entrez_id': '1'}}), outcome='ranked',
                   candidate_count=3, higher_score_count=0, tied_score_count=3,
                   top1_credit=1/3, top3_credit=1, top10_credit=1)
        compare_rank(candidates, row)
        row['top1_credit'] = 1
        with self.assertRaises(ValueError): compare_rank(candidates, row)

    def test_resource_identity_ignores_paths_but_not_content(self):
        a = {'source': {'path': '/tmp/a', 'sha256': 'abc'}, 'outputs': [{'sha256': 'def'}]}
        b = {'source': {'path': '/tmp/b', 'sha256': 'abc'}, 'outputs': [{'sha256': 'def'}]}
        self.assertEqual(content_hashes(a), content_hashes(b))
        b['outputs'][0]['sha256'] = 'changed'
        self.assertNotEqual(content_hashes(a), content_hashes(b))
        self.assertNotEqual(content_hashes({'variants': {'sha256': 'a'}, 'clinvar': {'sha256': 'b'}}),
                            content_hashes({'variants': {'sha256': 'b'}, 'clinvar': {'sha256': 'a'}}))

    def test_fresh_accounting_lists_failed_pairs_instead_of_scoring_them(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); (root/'hpo').mkdir(); (root/'out').mkdir()
            (root/'hpo/phenotype.hpoa').write_text('database_id\thpo_id\tqualifier\treference\nOMIM:1\tHP:1\t\tPMID:12\n')
            gene = root/'hpo/genes_to_phenotype.txt'
            gene.write_text('ncbi_gene_id\tdisease_id\thpo_id\n1\tOMIM:1\tHP:1\n')
            rows = {}
            for patient in ('p', 'failed'):
                for i, date in enumerate(('2022-10-05', '2026-09-03')):
                    rows[(patient, date)] = dict(patient_id=patient, dataset_id=date, dataset_date=date,
                        dataset_index=i, outcome='failed' if patient == 'failed' else 'ranked', top1_credit=None if patient == 'failed' else i,
                        diagnostics=json.dumps({'expected_gene': {'entrez_id': '1'}}))
            result = fresh_provenance('phrank', rows, {'p': {'publication': {'pmid': '12'}}},
                {'2026-09-03': {'provenance': {'sources': {'genes_to_phenotype.txt': {'sha256': sha(gene)}}}}}, root, root/'out')
            self.assertEqual(result['cases'], 1)
            self.assertEqual(result['unpaired_cases'], 1)
            summary = pd.read_csv(root/'out/fresh-phrank-summary.csv')
            self.assertEqual(summary.iloc[0].temporal_contribution_pp, 100)
            self.assertIn('failed', (root/'out/fresh-phrank-unpaired.csv').read_text())


class CaptureContracts(unittest.TestCase):
    def test_snapshot_identity_registry_keeps_object_alive(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            native, normalizer, _ = self.make_modules(root)
            class Snapshot:
                pass
            def create(*args):
                value = Snapshot(); value.directory = root/'snapshot'; value.provenance = {}
                return value
            normalizer.normalize = create
            with patch.dict('sys.modules', {'lirical.measurement.native': native, 'lirical.dataset_normalization': normalizer}):
                install('lirical', root/'traces')
                first = normalizer.normalize({'id': 'first'})
                reference = weakref.ref(first)
                del first; gc.collect()
                self.assertIsNotNone(reference(), 'Snapshot identity outlived its object')
                second = normalizer.normalize({'id': 'second'})
                self.assertIsNot(reference(), second)

    def make_modules(self, root, fail=False):
        native = types.ModuleType('lirical.measurement.native'); native.__file__ = __file__
        normalizer = types.ModuleType('lirical.dataset_normalization'); normalizer.__file__ = __file__
        native.output = types.SimpleNamespace()
        snapshot = types.SimpleNamespace(directory=root / 'snapshot', provenance={'record': 'fixture'})
        snapshot.directory.mkdir()
        (snapshot.directory / 'phenotype.hpoa').write_text('unchanged data\n')
        normalizer.normalize = lambda *a, **kw: snapshot
        native.command = lambda patient, *a: ['java', patient.patient_id]
        native.output.read = lambda path, version: ([{'id': json.loads(path.read_text())['patient'], 'score': 0.25}], {})
        returned = {}

        def run(patient, snap, *a, **kw):
            self.assertIs(snapshot, snap)
            with tempfile.TemporaryDirectory(dir=root) as temporary:
                path = Path(temporary) / 'result.json'
                native.command(patient)
                path.write_text(json.dumps({'patient': patient.patient_id}))
                candidates, diagnostics = native.output.read(path, 'fixture')
                if fail:
                    raise ValueError('Native post-read validation failed')
                result = (candidates, {'output_sha256': sha(path)})
                returned[patient.patient_id] = result
                return result
        native.run = run
        return native, normalizer, returned

    def check_capture(self, fail=False):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            native, normalizer, returned = self.make_modules(root, fail=fail)
            source_before = sha(__file__)
            with patch.dict('sys.modules', {'lirical.measurement.native': native, 'lirical.dataset_normalization': normalizer}):
                install('lirical', root / 'traces')
                snap = normalizer.normalize({'id': 'release-1'})
                def work(i):
                    p = types.SimpleNamespace(patient_id='case-' + str(i), sha256='vcf-' + str(i))
                    result = native.run(p, snap)
                    self.assertIs(result, returned[p.patient_id])
                if fail:
                    with self.assertRaises(ValueError): work(1)
                else:
                    with ThreadPoolExecutor(2) as pool:
                        list(pool.map(work, range(2)))
            receipts = list((root / 'traces/attempts').glob('*/receipt.json'))
            self.assertEqual(len(receipts), 1 if fail else 2)
            for path in receipts:
                record = read_json(path)
                self.assertEqual(record['status'], 'failed' if fail else 'native_return_validated')
                raw = unpack_checked(path.parent, record['files']['native-output'])
                self.assertEqual(json.loads(raw)['patient'], record['patient_id'])
                self.assertEqual(record['command'][1], record['patient_id'])
            self.assertEqual(sha(__file__), source_before)
            self.assertFalse(list(root.glob('tmp*/result.json')), 'Original cleanup must still happen')

    def test_parallel_capture_preserves_results_and_cleanup(self):
        self.check_capture()

    def test_native_validation_failure_never_certifies_capture(self):
        self.check_capture(fail=True)

    def test_exomiser_batch_capture_preserves_consume_order(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            native = types.ModuleType('exomiser.measurement.native'); native.__file__ = __file__
            normalizer = types.ModuleType('exomiser.dataset_normalization'); normalizer.__file__ = __file__
            batch = types.ModuleType('exomiser.measurement.batch'); batch.__file__ = __file__
            native.java = types.SimpleNamespace(execute=lambda *a, **kw: None)
            native.read = lambda p, log: ([{'id': p.stem, 'score': 0.5}], 0)
            native.run = lambda *a, **kw: None
            normalized = {'interval': {'id': 'release-1'}, 'artifacts': []}
            normalizer.normalize = lambda *a, **kw: normalized

            def original_batch(patients, snapshot, engine, analysis, workroot, consume, **kw):
                with tempfile.TemporaryDirectory(dir=root) as tmp:
                    work = Path(tmp); (work/'outputs').mkdir(); (work/'inputs').mkdir()
                    native.java.execute(['java', 'batch'])
                    for i, patient in enumerate(patients):
                        (work/'inputs'/f'{i}.json').write_text(patient.patient_id)
                        output = work/'outputs'/f'case-{i}.jsonl'
                        output.write_text(patient.patient_id)
                        candidates, _ = native.read(output, 'validated fixture')
                        consume(i, candidates, {'output_sha256': sha(output)})
                        output.unlink()
                return 'original-return-object'
            batch.run = original_batch
            seen = []
            with patch.dict('sys.modules', {'exomiser.measurement.native': native,
                    'exomiser.dataset_normalization': normalizer, 'exomiser.measurement.batch': batch}):
                install('exomiser', root/'traces')
                snapshot = normalizer.normalize({'interval': {'id': 'release-1'}})
                patients = [types.SimpleNamespace(patient_id=f'p{i}', sha256=f'vcf{i}') for i in range(2)]
                value = batch.run(patients, snapshot, {}, None, root, lambda i, c, d: seen.append((i, c)))
                self.assertEqual(value, 'original-return-object')
            self.assertEqual([i for i, _ in seen], [0, 1])
            receipts = list((root/'traces/attempts').glob('*/receipt.json'))
            self.assertEqual(len(receipts), 2)
            for path in receipts:
                record = read_json(path)
                self.assertEqual(record['status'], 'native_return_validated')
                self.assertEqual(unpack_checked(path.parent, record['files']['native-output']).decode(), record['patient_id'])
                self.assertEqual(unpack_checked(path.parent, record['files']['sample.json']).decode(), record['patient_id'])


if __name__ == '__main__':
    unittest.main()
