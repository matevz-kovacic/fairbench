"""Run an offline audit against read-only evidence, with an explicit output root."""
import argparse
import platform
from pathlib import Path
from .integrity import require, verify_manifest, write_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['verify', 'all', 'provenance', 'exomiser', 'lirical', 'precision', 'fresh'])
    parser.add_argument('--evidence', type=Path, default=Path('/evidence'))
    parser.add_argument('--output', type=Path, default=Path('/output'))
    parser.add_argument('--runs', type=Path, default=Path('/runs'))
    parser.add_argument('--traces', type=Path, default=Path('/traces'))
    args = parser.parse_args()
    root, output = args.evidence.resolve(), args.output.resolve()
    require(not output.is_relative_to(root) and not root.is_relative_to(output), 'Inputs and outputs must be separate trees')
    output.mkdir(parents=True, exist_ok=True)
    if args.action == 'fresh':
        from .fresh import run
        integrity = verify_manifest(root)
        result = run(args.runs, args.traces, root, output)
        result['integrity'] = integrity
    else:
        result = {'integrity': verify_manifest(root), 'python': platform.python_version()}
        if args.action != 'verify':
            from . import provenance, exomiser, lirical, precision
            for name, module in [('provenance', provenance), ('exomiser', exomiser), ('lirical', lirical), ('precision', precision)]:
                if args.action in ('all', name):
                    result[name] = module.run(root, output)
    write_json(output / (args.action + '-verification.json'), result)
    print('Audit complete:', args.action)
    if 'provenance' in result:
        print('Phrank and Phen2Disease: raw-resource classification and all endpoint/temporal intervals verified.')
    if args.action in ('all', 'exomiser', 'lirical', 'fresh'):
        print('Exomiser/LIRICAL: inspect scope and unresolved links in the reports; execution is not itself a contamination proof.')


if __name__ == '__main__':
    main()
