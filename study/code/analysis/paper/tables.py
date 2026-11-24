"""Render compact manuscript tables from the verified analysis outputs."""
import textwrap

import pandas as pd

from analyze import HERE, TABLES, SYSTEMS, LABELS


def write(name, text):
    # Retain LaTeX's outer cell padding, including on group headings.
    text = text.replace('@{}', '')
    text = '\n'.join(textwrap.fill(line, width=70,
                                 break_long_words=False,
                                 break_on_hyphens=False)
                     for line in text.splitlines())
    (HERE / name).write_text(text + '\n', encoding='utf-8')


def run():
    flow = pd.read_csv(TABLES / 'main-cohort-flow.csv').set_index('system')
    lines = [r'\begin{tabular}{llr}', r'\toprule',
             r'System & Earliest usable dataset snapshot & Patients included \\', r'\midrule']
    for system in SYSTEMS:
        r = flow.loc[system]
        earliest = pd.Timestamp(r.earliest_snapshot)
        date_label = f'{earliest.day} {earliest:%B %Y}'
        lines.append(f'{LABELS[system]} & {date_label} & '
                     f'{r.eligible_cases:,} ' + r'\\')
    lines += [r'\bottomrule', r'\end{tabular}']
    write('table-cohort.tex', '\n'.join(lines))
    summary = pd.read_csv(TABLES / 'main-summary.csv')
    summary = summary[summary.stratum.eq('all') & summary.evidence.eq('all')]
    summary = summary.set_index(['subset', 'top_k', 'system']).sort_index()
    subsets = ['all_eligible', 'shared_eligible']
    for subset, filename in [('all_eligible', 'table-main-full.tex'),
                             ('shared_eligible', 'table-main-shared.tex')]:
        lines = [r'\begin{tabular}{@{}lrrr@{}}',
                 r'System & \shortstack{Before\\case report} &',
                 r'\shortstack{Final\\available} & \shortstack{Increase\\(95\% CI)} \\',
                 r'\midrule']
        for k in [1, 3, 10]:
            if k != 1:
                lines.append(r'\addlinespace[0.8em]')
            lines.append(r'\multicolumn{4}{@{}l}{\textit{Top-' + str(k) + r'}} \\')
            for system in SYSTEMS:
                row = summary.loc[(subset, k, system)]
                values = [f'{row.baseline_percent:.1f}',
                          f'{row.later_percent:.1f}',
                          r'\textbf{' + f'{row.difference_pp:.1f}' + '}'
                          + f' ({row.ci_low_pp:.1f}--{row.ci_high_pp:.1f})']
                lines.append(f'{LABELS[system]} & ' + ' & '.join(values) + r' \\')
        lines += [r'\bottomrule', r'\end{tabular}']
        write(filename, '\n'.join(lines))
    shared_n = summary.loc[('shared_eligible', 1)].n
    assert shared_n.nunique() == 1
    lines = [r'\begin{tabular}{@{}lrr@{}}', r'\toprule',
             f'System & All eligible cases & Shared {int(shared_n.iloc[0]):,} cases ' + r'\\',
             r'\midrule']
    for k in [1, 3, 10]:
        if k != 1:
            lines.append(r'\addlinespace[0.8em]')
        lines.append(r'\multicolumn{3}{@{}l}{\textit{Top-' + str(k) + r'}} \\')
        for system in SYSTEMS:
            intervals = []
            for subset in subsets:
                row = summary.loc[(subset, k, system)]
                intervals.append(f'{row.ci_low_pp:.1f}--{row.ci_high_pp:.1f}')
            lines.append(f'{LABELS[system]} & ' + ' & '.join(intervals) + r' \\')
    lines += [r'\bottomrule', r'\end{tabular}']
    write('table-main-intervals.tex', '\n'.join(lines))
    reassessments()
    strata = pd.read_csv(TABLES / 'main-summary.csv')
    strata = strata[strata.subset.eq('all_eligible') & strata.evidence.eq('all')
                    & strata.top_k.eq(1)]
    # Corrected primary estimates deliberately do not certify discovery labels.
    # Do not silently regenerate the superseded exploratory discovery table.
    if set(strata.stratum) == {'all'}:
        return
    order = [
        ('new_disease_gene', 'Provisional new-gene group'),
        ('new_association_known_gene', 'Association first in source cases'),
        ('known_association', 'Established disease--gene associations'),
        ('unresolved', 'New or established status uncertain'),
    ]
    lines = [r'\begin{tabular}{@{}lrrrr@{}}',
             r'System & Cases & \shortstack{Before\\case report} &',
             r'\shortstack{Final\\available} & Increase \\', r'\midrule']
    for index, (key, label) in enumerate(order):
        if index:
            lines.append(r'\addlinespace[0.8em]')
        lines.append(r'\multicolumn{5}{@{}l@{}}{%')
        lines.append(r'\textit{' + label + r'}} \\')
        rows = strata[strata.stratum.eq(key)].set_index('system').loc[SYSTEMS]
        for system, row in rows.iterrows():
            lines.append(f'{LABELS[system]} & {int(row.n):,} & '
                         f'{row.baseline_percent:.1f} & {row.later_percent:.1f} & '
                         + r'\textbf{' + f'{row.difference_pp:.1f}' + r'} \\')
    lines += [r'\bottomrule', r'\end{tabular}']
    write('table-knowledge-status.tex', '\n'.join(lines))


def reassessments():
    data = pd.read_csv(TABLES / 'reassessment-summary.csv')
    data = data.set_index(['system', 'cohort', 'comparison', 'top_k'])
    comparisons = [
        ('exomiser', 'PhEval public cases', 'reproduced_reference',
         r'Exomiser$^{\dagger}$'),
        ('lirical', 'public384', 'reconstructed_reference',
         'LIRICAL (2022 reference)'),
        ('phen2disease', 'cohort1', 'reconstructed_reference',
         'Phen2Disease: LIRICAL'),
        ('phen2disease', 'cohort2', 'reconstructed_reference',
         'Phen2Disease: Phen2Gene'),
        ('phen2disease', 'cohort3', 'reconstructed_reference',
         'Phen2Disease: PhenoApt'),
    ]
    lines = [r'\begin{tabular}{@{}lrrrr@{}}',
             r'System and comparison & Cases &',
             r'\shortstack{Before\\case report} &',
             r'\shortstack{Benchmark\\reference} & \shortstack{Increase\\(95\% CI)} \\',
             r'\midrule']
    for k in [1, 3, 10]:
        if k != 1:
            lines.append(r'\addlinespace[0.8em]')
        lines.append(r'\multicolumn{5}{@{}l@{}}{\textit{Top-'
                     + str(k) + r'}} \\')
        for system, cohort, comparison, label in comparisons:
            row = data.loc[(system, cohort, comparison, k)]
            lines.append(f'{label} & {int(row.n):,} &')
            lines.append(f'{row.historical_percent:.1f} & '
                         f'{row.reference_percent:.1f} & '
                         + r'\textbf{' + f'{row.difference_pp:.1f}'
                         + '}' + f' ({row.ci_low_pp:.1f}--{row.ci_high_pp:.1f})' + r' \\')
    lines += [r'\bottomrule', r'\end{tabular}']
    write('table-reassessment-included.tex', '\n'.join(lines))

    lines = [r'\begin{tabular}{@{}lrrr@{}}',
             r'System and comparison & Top-1 & Top-3 & Top-10 \\',
             r'\midrule']
    for system, cohort, comparison, label in comparisons:
        intervals = []
        for k in [1, 3, 10]:
            row = data.loc[(system, cohort, comparison, k)]
            intervals.append(f'${row.ci_low_pp:.1f}$ to '
                             f'${row.ci_high_pp:.1f}$')
        lines.append(label + ' &')
        lines.append(' & '.join(intervals) + r' \\')
    lines += [r'\bottomrule', r'\end{tabular}']
    write('table-reassessment-included-intervals.tex', '\n'.join(lines))


if __name__ == '__main__':
    run()
