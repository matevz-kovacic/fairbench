"""Opt-in trace replay entry point; the normal four services never import this.

Keep storage locking, UID drop, signal forwarding and export in the original
launcher. Substitute only the child command, in this process's memory. No source
file, original image or frozen result is patched. Require explicit patient and
release selections so a trace cannot accidentally start a complete study.
"""
import os
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, '/app')
from container_storage import cli, process


def main():
    system, *arguments = sys.argv[1:]
    if system not in ('lirical', 'exomiser'):
        raise ValueError('Trace replay is limited to LIRICAL and Exomiser')
    if not any(option in arguments for option in ('--help', '-h')):
        if '--patient' not in arguments or '--snapshot' not in arguments:
            raise ValueError('Trace replay requires --patient and --snapshot; original runs are not changed')
        if any(x == '--results' or x.startswith('--results=') for x in arguments):
            raise ValueError('Trace results must use the separate source-trace-v1 namespace')
        audit = Path(__file__).resolve().parent
        identities = {p.relative_to(audit).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                      for p in sorted(audit.rglob('*.py')) if '__pycache__' not in p.parts}
        contract = json.dumps({'system': system, 'arguments': arguments, 'capture_code': identities}, sort_keys=True)
        contract_hash = hashlib.sha256(contract.encode()).hexdigest()
        os.environ['FAIRBENCH_CAPTURE_CONTRACT_SHA256'] = contract_hash
        arguments += ['--results', '/app/results/' + system + '/source-trace-v1/' + contract_hash]
        trace_root = Path('/traces') / system
        trace_root.mkdir(parents=True, exist_ok=True)
        if os.geteuid() == 0:
            os.chown(trace_root, 1000, 1000)
    original = process._run

    def trace_child(command, check):
        expected = '/app/run_' + system + '.py'
        if command[:3] != [sys.executable, '-B', expected]:
            raise ValueError('Unexpected native launcher command; refusing a silent fallback')
        return original([sys.executable, '-B', '/audit/capture_run.py', system, *command[3:]], check)

    process._run = trace_child
    return cli.main([system, *arguments])


if __name__ == '__main__':
    raise SystemExit(main())
