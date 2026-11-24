"""Acceptance check: the component stage must read every pinned annotation source.

For each Exomiser phenotype release that declares an HPO annotation version,
this calls the stage's own functions: declared_source (the provider's
declaration, then the annotation file by its pinned SHA-256) and
source_profiles (the reader the stage uses). A release without a declared
version is reported as unresolved, exactly as the stage treats it. A file the
reader cannot read, or one that yields no phenotype evidence, fails the check.

Unit tests use synthetic rows, because the release ships no provider data.
This step is the one that meets the real files. It needs network access,
writes only below /proof-work/acceptance-source-pins and scores nothing.
"""
import json
from pathlib import Path
import sys

sys.path.insert(0, '/opt/analysis')
import exomiser_components as stage


def main():
    pins = json.loads(Path(stage.__file__).with_name('exomiser-source-pins.json').read_text(encoding='utf-8'))
    work = Path('/proof-work/acceptance-source-pins')
    work.mkdir(parents=True, exist_ok=True)
    # The reader is exercised through the stage's public function. An empty
    # native profile table keeps every other input out of this check.
    table = work/'no-native-profiles.tsv'
    table.write_text('GENE_ID\tDISEASE_ID\tHP_ID\n', encoding='utf-8', newline='\n')
    report, failed = {}, []
    for component in sorted(pins):
        try:
            source, receipt = stage.declared_source(pins[component], work)
            if source is None:
                report[component] = dict(status=receipt['status'])
                continue
            _, support, aspects = stage.source_profiles(table, source)
            if not support:
                raise ValueError('Pinned annotation source yields no phenotype evidence')
            report[component] = dict(status='read', hpo_annotation_date=receipt['date'], sha256=receipt['sha256'],
                                     positive_assertions=len(aspects), phenotype_assertions=len(support))
        except Exception as error:
            failed.append(component)
            report[component] = dict(status='failed', error_type=type(error).__name__, error=str(error)[:300])
    print(json.dumps(dict(status='failed' if failed else 'passed', pinned_components=len(pins),
                          read=sum(r['status'] == 'read' for r in report.values()),
                          unresolved=sum(r['status'] == 'annotation_source_version_unresolved' for r in report.values()),
                          failed=failed, components=report), indent=2))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
