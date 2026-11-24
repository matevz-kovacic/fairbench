"""Preserve ephemeral native evidence in an opt-in, isolated replay.

Every hook calls its original function with the identical arguments and returns
the identical result object. Capture failure fails the trace replay, never falls
back to an apparently certified result. It does not run in the ordinary services.
Patient truth is not passed into native scoring or consulted by these hooks.
"""
from contextvars import ContextVar
import functools
import gzip
import hashlib
import importlib
import json
import os
from pathlib import Path
import shutil
import uuid

from .integrity import require, sha, write_json

ACTIVE = ContextVar('fairbench_trace_attempt', default=None)
BATCH = ContextVar('fairbench_trace_batch', default=None)


def preserve(path, destination):
    """Store exact bytes compressed; receipt distinguishes stored and raw hashes."""
    path = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    raw_digest = hashlib.sha256()
    size = 0
    with path.open('rb') as source, destination.open('xb') as target:
        with gzip.GzipFile(filename='', mode='wb', fileobj=target, mtime=0) as compressed:
            while chunk := source.read(1024*1024):
                size += len(chunk); raw_digest.update(chunk); compressed.write(chunk)
    return dict(stored_path=destination.name, stored_sha256=sha(destination),
                raw_sha256=raw_digest.hexdigest(), raw_bytes=size, source_name=path.name)


def receipt_files(directory, names):
    result = {}
    for name, source in names.items():
        source = Path(source)
        if source.is_file():
            result[name] = preserve(source, directory / (name + '.gz'))
    return result


def install(system, root):
    require(system in ('exomiser', 'lirical'), 'Unsupported trace consumer')
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    native = importlib.import_module(system + '.measurement.native')
    normalizer = importlib.import_module(system + '.dataset_normalization')
    snapshots = {}
    original_normalize, original_run = normalizer.normalize, native.run
    code_hashes = {system + '/measurement/native.py': sha(native.__file__),
                   system + '/dataset_normalization/__init__.py': sha(normalizer.__file__),
                   'audit/source_audit/capture.py': sha(__file__)}

    @functools.wraps(original_normalize)
    def normalize(*args, **kwargs):
        snapshot = original_normalize(*args, **kwargs)
        interval = args[0]['interval'] if system == 'exomiser' else args[0]
        dataset_id = interval['id']
        folder = root / 'snapshots' / uuid.uuid4().hex
        folder.mkdir(parents=True)
        files = {}
        if system == 'lirical':
            # Preserve the actual native HPOA and gene/disease mapping, including
            # rows of all aspects/signs. The audit never deletes support.
            for name in ('phenotype.hpoa', 'hp.json', 'mim2gene_medgen', 'hgnc_complete_set.txt'):
                path = snapshot.directory / name
                if path.is_file():
                    files[name] = preserve(path, folder / (name + '.gz'))
            provenance = snapshot.provenance
        else:
            # Large H2 stores remain in their pinned acquisition archives. Save
            # their normalizer identities, not a fictitious claim to have copied
            # or interpreted every record. Raw native output is captured below.
            provenance = snapshot
        record = dict(system=system, dataset_id=dataset_id, interval=interval,
                      normalization=provenance, files=files, implementation=code_hashes)
        write_json(folder / 'snapshot.json', record)
        # Keep the object alive while its identity is a lookup key. Otherwise a
        # later object could reuse the address after collection and borrow an
        # unrelated normalization receipt. These handles contain metadata/paths,
        # not open native databases; original workspace cleanup is unchanged.
        snapshots[id(snapshot)] = (snapshot, folder, record)
        return snapshot

    @functools.wraps(original_run)
    def run(*args, **kwargs):
        patient, snapshot = args[:2]
        require(id(snapshot) in snapshots, 'No recorded normalization for trace input')
        held, snapshot_folder, snapshot_record = snapshots[id(snapshot)]
        require(held is snapshot, 'Snapshot identity mismatch')
        directory = root / 'attempts' / uuid.uuid4().hex
        directory.mkdir(parents=True)
        context = dict(directory=directory, files={}, command=None)
        token = ACTIVE.set(context)
        receipt = dict(system=system, patient_id=patient.patient_id,
            capture_contract_sha256=os.environ.get('FAIRBENCH_CAPTURE_CONTRACT_SHA256'),
            dataset_id=snapshot_record['dataset_id'], input_sha256=patient.sha256,
            snapshot_path=(snapshot_folder / 'snapshot.json').relative_to(root).as_posix(),
            snapshot_sha256=sha(snapshot_folder / 'snapshot.json'), implementation=code_hashes,
            status='started', scope='Evidence capture in a selected replay; not itself a source-contamination verdict')
        write_json(directory / 'receipt.json', receipt)
        try:
            if system == 'exomiser':
                context['files'].update(receipt_files(directory, {'analysis-config': args[3]}))
            result = original_run(*args, **kwargs)
            candidates, diagnostics = result
            require(bool(context['files'].get('native-output')), 'Native output was not captured')
            require(context['files']['native-output']['raw_sha256'] == diagnostics['output_sha256'],
                    'Captured bytes differ from the validated native output')
            write_json(directory / 'candidates.json', candidates)
            receipt.update(status='native_return_validated', diagnostics=diagnostics,
                candidates_sha256=sha(directory / 'candidates.json'), candidate_count=len(candidates))
            return result  # Do not rebuild, round, sort or otherwise change native results.
        except BaseException as error:
            receipt.update(status='failed', error=type(error).__name__ + ': ' + str(error))
            raise
        finally:
            receipt.update(files=context['files'], command=context['command'])
            write_json(directory / 'receipt.json', receipt)
            ACTIVE.reset(token)

    def copy_output(path):
        context = ACTIVE.get()
        batch_context = BATCH.get()
        path = Path(path)
        if context is None and batch_context is not None:
            index = int(path.stem.removeprefix('case-'))
            require(0 <= index < len(batch_context), 'Unexpected batch output index')
            context = batch_context[index]
        if context is None:
            return
        names = {'native-output': path}
        work = path.parent.parent if batch_context is not None else path.parent
        for name in ('native.log', 'analysis.log', 'batch-analysis.log', 'sample.json',
                     'application.properties', 'output.json', 'analysis.yml', 'batch.txt'):
            names[name] = work / name
        if batch_context is not None:
            names['sample.json'] = work / 'inputs' / (str(index) + '.json')
        context['files'].update(receipt_files(context['directory'], names))

    if system == 'lirical':
        original_read, original_command = native.output.read, native.command

        @functools.wraps(original_read)
        def read(path, *args, **kwargs):
            copy_output(path)
            return original_read(path, *args, **kwargs)

        @functools.wraps(original_command)
        def command(*args, **kwargs):
            result = original_command(*args, **kwargs)
            if ACTIVE.get() is not None:
                ACTIVE.get()['command'] = result
            return result
        native.output.read, native.command = read, command
    else:
        original_read, original_execute = native.read, native.java.execute

        @functools.wraps(original_read)
        def read(path, *args, **kwargs):
            copy_output(path)
            return original_read(path, *args, **kwargs)

        @functools.wraps(original_execute)
        def execute(arguments, *args, **kwargs):
            if ACTIVE.get() is not None:
                ACTIVE.get()['command'] = arguments
            if BATCH.get() is not None:
                for context in BATCH.get():
                    context['command'] = arguments
            return original_execute(arguments, *args, **kwargs)
        native.read, native.java.execute = read, execute
        # The coordinator normally uses batch.run, not native.run. Preserve its
        # ordered consume callback and cleanup; never substitute single-case
        # execution for the evaluated batching policy.
        batch = importlib.import_module('exomiser.measurement.batch')
        original_batch = batch.run
        code_hashes['exomiser/measurement/batch.py'] = sha(batch.__file__)

        @functools.wraps(original_batch)
        def run_batch(patients, snapshot, engine, analysis_path, directory, consume, **kwargs):
            require(id(snapshot) in snapshots, 'No recorded batch normalization')
            held, snapshot_folder, snapshot_record = snapshots[id(snapshot)]
            require(held is snapshot, 'Batch snapshot identity mismatch')
            contexts, receipts = [], []
            for patient in patients:
                target = root / 'attempts' / uuid.uuid4().hex
                target.mkdir(parents=True)
                contexts.append(dict(directory=target, files={}, command=None))
                receipts.append(dict(system=system, patient_id=patient.patient_id,
                    capture_contract_sha256=os.environ.get('FAIRBENCH_CAPTURE_CONTRACT_SHA256'),
                    dataset_id=snapshot_record['dataset_id'], input_sha256=patient.sha256,
                    snapshot_path=(snapshot_folder / 'snapshot.json').relative_to(root).as_posix(),
                    snapshot_sha256=sha(snapshot_folder / 'snapshot.json'), implementation=code_hashes,
                    status='started', scope='Selected native batch replay; no source-contamination verdict'))
                write_json(target / 'receipt.json', receipts[-1])
            token = BATCH.set(contexts)

            def capture_consume(index, candidates, diagnostics):
                context, receipt = contexts[index], receipts[index]
                require(context['files']['native-output']['raw_sha256'] == diagnostics['output_sha256'],
                        'Captured batch bytes differ from validated output')
                write_json(context['directory'] / 'candidates.json', candidates)
                result = consume(index, candidates, diagnostics)
                receipt.update(status='native_return_validated', diagnostics=diagnostics,
                    candidates_sha256=sha(context['directory'] / 'candidates.json'), candidate_count=len(candidates))
                return result

            try:
                result = original_batch(patients, snapshot, engine, analysis_path, directory, capture_consume, **kwargs)
                require(all(r['status'] == 'native_return_validated' for r in receipts), 'Incomplete native batch')
                return result
            except BaseException as error:
                for receipt in receipts:
                    if receipt['status'] != 'native_return_validated':
                        receipt.update(status='failed', error=type(error).__name__ + ': ' + str(error))
                raise
            finally:
                for context, receipt in zip(contexts, receipts):
                    receipt.update(files=context['files'], command=context['command'])
                    write_json(context['directory'] / 'receipt.json', receipt)
                BATCH.reset(token)
        batch.run = run_batch
    normalizer.normalize, native.run = normalize, run
