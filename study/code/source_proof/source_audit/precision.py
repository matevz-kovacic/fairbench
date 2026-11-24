"""Document CSV serialization error without changing accepted outcome records."""
from .integrity import csv_rows, require, sha, write_json

LIMIT = 5e-13


def full_precision_credit(outcome, higher, tied, k):
    if outcome == 'not_ranked':
        return 0.0
    require(outcome == 'ranked', 'Failed or missing outcome is not a scored case')
    higher, tied = int(higher), int(tied)
    require(higher >= 0 and tied > 0, 'Invalid ranked tie group')
    # Re-express the existing fractional-credit convention from integer counts.
    # This does not run a ranker or derive a new patient outcome.
    return min(max(k-higher, 0), tied)/tied


def run(root, output):
    systems = {}
    for system in ('phrank', 'phen2disease'):
        path = root / f'pairs-{system}.csv'
        rows = csv_rows(path)
        require(len({r['patient_id'] for r in rows}) == len(rows), 'Duplicate paired patient')
        counts, maximum = {}, 0.0
        for side in ('baseline', 'latest'):
            for k in (1, 3, 10):
                differences = []
                for row in rows:
                    expected = full_precision_credit(row['outcome_'+side], row['higher_score_count_'+side],
                                                     row['tied_score_count_'+side], k)
                    difference = abs(float(row[f'top{k}_credit_{side}'])-expected)
                    require(difference <= LIMIT, 'Credit difference exceeds disclosed serialization bound: '
                            + row['patient_id'] + f' / {side} / Top-{k}')
                    differences.append(difference)
                largest = max(differences, default=0)
                counts[f'top{k}_{side}'] = {'different_cells': sum(x != 0 for x in differences),
                                          'max_absolute_error': largest}
                maximum = max(maximum, largest)
        systems[system] = dict(patients=len(rows), source_sha256=sha(path),
                               max_absolute_error=maximum, comparisons=counts)
    report = dict(status='verified', input_format='Approximately 12 significant digits in accepted pairs CSV credits',
        disposition='Accepted CSV bytes retained; format disclosed rather than silently replacing frozen outcomes',
        comparison='Full-precision fractional credit reconstructed from saved outcome and integer rank/tie counts',
        limit_absolute_credit=LIMIT, systems=systems, outcome_records_changed=False,
        future_export_policy='Use round-trip float serialization when final corrected cohorts are regenerated',
        new_native_runs=0)
    write_json(output / 'credit-precision.json', report)
    return report
