"""Draw the Results figures from the verified, unchanged source tables."""
import math

import matplotlib
matplotlib.use('Agg')
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import MaxNLocator
import numpy as np
import pandas as pd

from analyze import SYSTEMS, LABELS, KS, TABLES, HERE

OUT = HERE / 'figures'
BASELINE, LATER = '#68747C', '#006BA2'
INK, GRID = '#25313A', '#E6E9EB'
plt.rcParams.update({
    'font.family': ['Arial', 'DejaVu Sans'], 'font.size': 8.5,
    'axes.titlesize': 9, 'axes.labelsize': 8,
    'xtick.labelsize': 7.5, 'ytick.labelsize': 8.5,
    'legend.fontsize': 8, 'axes.spines.top': False,
    'axes.spines.right': False, 'axes.spines.left': False,
    'axes.edgecolor': '#A0A8AD', 'axes.linewidth': .5,
    'text.color': INK, 'axes.labelcolor': INK,
    'xtick.color': INK, 'ytick.color': INK,
    'pdf.fonttype': 42, 'ps.fonttype': 42, 'svg.fonttype': 'none',
    'savefig.facecolor': 'white',
})


def save(fig, name):
    for suffix in ['pdf', 'svg', 'png']:
        fig.savefig(OUT / (name + '.' + suffix), dpi=300,
                    bbox_inches='tight', pad_inches=.12)
    plt.close(fig)


def grid(ax, axis='x'):
    ax.set_axisbelow(True)
    ax.grid(axis=axis, color=GRID, linewidth=.45)


def pair_legend(fig):
    handles = [
        Line2D([], [], linestyle='none', marker='o', color=BASELINE,
               markerfacecolor='white', markersize=4.5,
               label='Prepublication data'),
        Line2D([], [], linestyle='none', marker='o', color=LATER,
               markersize=4.5, label='Latest data'),
    ]
    fig.legend(handles=handles, loc='upper center', ncol=2,
               frameon=False, bbox_to_anchor=(.56, 1.0),
               handletextpad=.5, columnspacing=2.0)


def paired_row(ax, row, y):
    before, later = row.baseline_percent, row.later_percent
    ax.plot([before, later], [y, y], color='#A9B2B8', lw=.9, zorder=2)
    ax.scatter([before], [y], s=23, facecolor='white',
               edgecolor=BASELINE, linewidth=.9, zorder=3)
    ax.scatter([later], [y], s=23, color=LATER, zorder=3)
    for value, color in [(before, BASELINE), (later, LATER)]:
        ax.annotate(f'{value:.1f}', (value, y), xytext=(0, 7),
                    textcoords='offset points', ha='center',
                    va='bottom', color=color, fontsize=7.5)
    ax.annotate(f'{row.difference_pp:+.1f} pp',
                ((before + later) / 2, y), xytext=(0, -8),
                textcoords='offset points', ha='center',
                va='top', fontsize=7.5, color=INK)


def paired_axes(ax, labels):
    ax.set_xlim(-4, 104)
    ax.set_xticks([0, 50, 100])
    ax.set_ylim(3.6, -.65)
    ax.set_yticks(range(4), labels)
    ax.tick_params(axis='y', length=0, pad=10)
    ax.tick_params(axis='x', length=2.5, colors=BASELINE)
    ax.spines['bottom'].set_bounds(0, 100)


def arrow_row(ax, row, y):
    before, later = row.baseline_percent, row.later_percent
    ax.annotate('', xy=(later, y), xytext=(before, y),
                arrowprops=dict(arrowstyle='-|>', color=LATER,
                                linewidth=.85, mutation_scale=8,
                                shrinkA=0, shrinkB=0))
    ax.annotate(f'{row.difference_pp:+.1f} pp',
                ((before + later) / 2, y), xytext=(0, 7),
                textcoords='offset points', ha='center',
                va='bottom', fontsize=7.5, color=INK)
    for value, color in [(before, BASELINE), (later, LATER)]:
        ax.annotate(f'{value:.1f}%', (value, y), xytext=(0, -8),
                    textcoords='offset points', ha='center',
                    va='top', fontsize=7.5, color=color)


def endpoints(subset, name, *, arrows=False):
    data = pd.read_csv(TABLES / 'main-summary.csv')
    data = data[data.subset.eq(subset) & data.stratum.eq('all')
                & data.evidence.eq('all')]
    fig, axs = plt.subplots(1, 3, figsize=(7.08, 3.1 if arrows else 3.45))
    for index, (k, ax) in enumerate(zip(KS, axs)):
        rows = data[data.top_k.eq(k)].set_index('system').loc[SYSTEMS]
        for y, row in enumerate(rows.itertuples()):
            (arrow_row if arrows else paired_row)(ax, row, y)
        labels = [f'{LABELS[s]}\nn = {int(rows.loc[s, "n"]):,}'
                  for s in SYSTEMS] if index == 0 else [''] * 4
        paired_axes(ax, labels)
        if arrows:
            ax.set_xticks([])
            ax.spines['bottom'].set_visible(False)
        ax.set_title(f'{chr(97 + index)}  Top-{k}', loc='left', pad=9)
    if arrows:
        fig.text(.56, .98, 'Prepublication → latest data',
                 ha='center', va='top', fontsize=8)
        fig.subplots_adjust(left=.17, right=.99, top=.77,
                            bottom=.04, wspace=.23)
    else:
        pair_legend(fig)
        fig.supxlabel('Causal-gene accuracy (%)', y=.02, fontsize=8)
        fig.subplots_adjust(left=.17, right=.99, top=.81,
                            bottom=.15, wspace=.23)
    save(fig, name)


def trajectory_data(fixed):
    name = 'main-fixed-cohort-trajectories.csv' if fixed else 'main-trajectories.csv'
    data = pd.read_csv(TABLES / name)
    if fixed:
        return data
    if 'novelty_stratum' in data:
        return data[data.novelty_stratum.eq('all')]
    # Corrected trajectories contain only the aggregate eligible cohort.
    assert data.subset.eq('release_eligible').all()
    return data.rename(columns={'n': 'paired_cases',
                                'difference_pp': 'inflation_percentage_points'})


def trajectory_values(rows, fixed):
    return rows.difference_pp if fixed else rows.inflation_percentage_points


def trajectory_limits(values):
    lower = min(0, float(np.min(values)))
    upper = max(0, float(np.max(values)))
    unit = 5 if upper < 35 else 10
    return (math.floor(lower / unit) * unit - unit * .15,
            math.ceil(upper / unit) * unit + unit * .45)


def time_axis(ax, system, limits):
    ax.set_ylim(*limits)
    ax.yaxis.set_major_locator(MaxNLocator(nbins=4, steps=[1, 2, 2.5, 5, 10]))
    ax.axhline(0, color=BASELINE, lw=.65)
    ax.xaxis.set_major_locator(mdates.YearLocator(2 if system == 'exomiser' else 1))
    ax.xaxis.set_major_formatter(mdates.DateFormatter('%Y'))
    ax.margins(x=.07)
    ax.tick_params(axis='both', length=3)
    grid(ax, 'y')


def time_line(ax, rows, fixed):
    dates = pd.to_datetime(rows.dataset_date)
    values = trajectory_values(rows, fixed)
    ax.plot(dates, values, color=LATER, marker='o', markersize=2.2,
            linewidth=1.3)
    ax.annotate(f'{values.iloc[-1]:+.1f} pp',
                (dates.iloc[-1], values.iloc[-1]), xytext=(-2, 8),
                textcoords='offset points', ha='right', va='bottom',
                fontsize=8.5, color=LATER)


def trajectories(fixed, name):
    data = trajectory_data(fixed)
    fig, axs = plt.subplots(2, 2, figsize=(7.5, 5.7))
    for index, (system, ax) in enumerate(zip(SYSTEMS, axs.flat)):
        rows = data[data.system.eq(system) & data.top_k.eq(1)].sort_values('dataset_date')
        time_line(ax, rows, fixed)
        time_axis(ax, system, trajectory_limits(trajectory_values(rows, fixed)))
        count = (f'fixed n = {int(rows.iloc[0].n):,}' if fixed else
                 f'paired n = {rows.paired_cases.min():,}–{rows.paired_cases.max():,}')
        ax.set_title(f'{chr(97 + index)}  {LABELS[system]}\n{count}',
                     loc='left', linespacing=1.5, pad=10)
    fig.text(.53, .98, 'Top-1 · vertical scales differ between panels',
             ha='center', va='top', fontsize=9)
    fig.supylabel('Accuracy increase over prepublication baseline (pp)', x=.01, fontsize=9)
    fig.supxlabel('Data snapshot date', y=.01, fontsize=9)
    fig.subplots_adjust(left=.10, right=.99, top=.85, bottom=.09,
                        hspace=.66, wspace=.25)
    save(fig, name)


def accuracy_trajectories():
    data = trajectory_data(True)
    fig, axs = plt.subplots(2, 2, figsize=(7.08, 4.5))
    ticks = {'exomiser': [0, 50, 100], 'lirical': [0, 50, 100],
             'phrank': [0, 10, 20, 30], 'phen2disease': [0, 25, 50]}
    for index, (system, ax) in enumerate(zip(SYSTEMS, axs.flat)):
        rows = data[data.system.eq(system) & data.top_k.eq(1)]
        rows = rows.sort_values('dataset_date').reset_index(drop=True)
        assert rows.n.nunique() == 1 and rows.dataset_date.is_unique
        dates = pd.to_datetime(rows.dataset_date)
        values = rows.later_percent
        ax.plot(dates, values, color=LATER, marker='o', markersize=2.4,
                linewidth=1.2, label='accuracy', zorder=3)
        ax.set_ylim(0, ticks[system][-1])
        ax.set_yticks(ticks[system])
        for level in ticks[system][1:]:
            ax.axhline(level, color=GRID, linewidth=.45, zorder=0)
        span = dates.iloc[-1] - dates.iloc[0]
        middle = dates.iloc[0] + span / 2
        midpoint = (dates - middle).abs().idxmin()
        ax.set_xticks(dates.iloc[[0, midpoint, len(dates) - 1]])
        ax.xaxis.set_major_formatter(mdates.DateFormatter('%b %Y'))
        ax.set_xlim(dates.iloc[0] - span * .04,
                    dates.iloc[-1] + span * .04)
        ax.tick_params(axis='both', length=2.5, pad=4)
        ax.set_title(f'{chr(97 + index)}  {LABELS[system]}',
                     loc='left', fontsize=9, pad=8)
    fig.supylabel('Top-1 gene-prioritization accuracy (%)', x=.01,
                  fontsize=9)
    fig.supxlabel('Knowledge database release date', y=.01, fontsize=9)
    fig.subplots_adjust(left=.10, right=.98, top=.93, bottom=.13,
                        hspace=.52, wspace=.30)
    save(fig, 'figure-time-accuracy')


def supporting_trajectories():
    data = trajectory_data(True)
    fig, axs = plt.subplots(4, 2, figsize=(7.5, 8.5))
    for index, system in enumerate(SYSTEMS):
        group = data[data.system.eq(system) & data.top_k.isin([3, 10])]
        limits = trajectory_limits(group.difference_pp)
        for column, k in enumerate([3, 10]):
            ax = axs[index, column]
            rows = group[group.top_k.eq(k)].sort_values('dataset_date')
            time_line(ax, rows, True)
            time_axis(ax, system, limits)
            label = f'{LABELS[system]} · Top-{k} · n = {int(rows.iloc[0].n):,}'
            ax.set_title(label, loc='left', fontsize=9, pad=7)
    fig.supylabel('Accuracy increase over prepublication baseline (pp)', x=.01, fontsize=9)
    fig.supxlabel('Data snapshot date', y=.01, fontsize=9)
    fig.subplots_adjust(left=.10, right=.99, top=.97, bottom=.06,
                        hspace=.58, wspace=.25)
    save(fig, 'figure-S3-supporting-trajectories')


def strata():
    data = pd.read_csv(TABLES / 'main-summary.csv')
    data = data[data.subset.eq('all_eligible') & data.evidence.eq('all')
                & data.top_k.eq(1)]
    order = ['new_disease_gene', 'new_association_known_gene', 'known_association']
    names = ['Newly implicated\ndisease gene', 'New association\nin a known gene*',
             'Established\nassociation']
    fig, axs = plt.subplots(1, 3, figsize=(7.08, 3.45))
    for index, (stratum, title, ax) in enumerate(zip(order, names, axs)):
        rows = data[data.stratum.eq(stratum)].set_index('system').loc[SYSTEMS]
        for y, row in enumerate(rows.itertuples()):
            paired_row(ax, row, y)
        paired_axes(ax, [LABELS[s] for s in SYSTEMS] if index == 0 else [''] * 4)
        ax.set_title(f'{chr(97 + index)}  {title}', loc='left', pad=9, fontsize=8.5)
    pair_legend(fig)
    fig.supxlabel('Top-1 causal-gene accuracy (%)', y=.02, fontsize=8)
    fig.subplots_adjust(left=.17, right=.99, top=.75, bottom=.15, wspace=.23)
    save(fig, 'figure-3-knowledge-status')


REASSESSMENTS = [
    ('exomiser', 'PhEval public cases', 'reproduced_reference',
     'Exomiser: PhEval\nReproduced reference; gene; n = 2,744'),
    ('lirical', 'public384', 'reconstructed_reference',
     'LIRICAL\nRecovered 2022 reference; disease; n = 313'),
    ('phen2disease', 'cohort1', 'reconstructed_reference',
     'Phen2Disease: LIRICAL cases\nRebuilt reference; gene; n = 292'),
    ('phen2disease', 'cohort2', 'reconstructed_reference',
     'Phen2Disease: Phen2Gene cases\nRebuilt reference; gene; n = 144'),
    ('phen2disease', 'cohort3', 'reconstructed_reference',
     'Phen2Disease: PhenoApt cases\nRebuilt reference; gene; n = 179'),
]


def reassessment_rows(k):
    data = pd.read_csv(TABLES / 'reassessment-summary.csv')
    rows = []
    for system, cohort, comparison, _ in REASSESSMENTS:
        selected = data[data.system.eq(system) & data.cohort.eq(cohort)
                        & data.comparison.eq(comparison) & data.top_k.eq(k)]
        assert len(selected) == 1
        rows.append(selected.iloc[0])
    return rows


def forest(ax, rows, labels, limits):
    for y, row in enumerate(rows):
        ax.errorbar(row.difference_pp, y,
                    xerr=[[row.difference_pp - row.ci_low_pp],
                          [row.ci_high_pp - row.difference_pp]],
                    fmt='o', markersize=4.8, color=LATER,
                    markerfacecolor=LATER, elinewidth=1,
                    capsize=0, zorder=3)
        ax.text(1.03, y, f'{row.difference_pp:+.1f}',
                transform=ax.get_yaxis_transform(), va='center',
                ha='left', fontsize=8, color=INK)
    ax.axvline(0, color=BASELINE, lw=.65)
    ax.set_yticks(range(len(rows)), labels)
    ax.tick_params(axis='y', length=0, pad=12, labelsize=8)
    ax.set_ylim(len(rows) - .5, -.65)
    ax.set_xlim(*limits)
    ax.set_xticks([value for value in [-10, 0, 20, 40, 60]
                  if limits[0] <= value <= limits[1]])
    ax.tick_params(axis='x', length=2.5, colors=BASELINE)



def reassessment():
    fig, ax = plt.subplots(figsize=(7.5, 4.9))
    forest(ax, reassessment_rows(1), [r[3] for r in REASSESSMENTS], (-10, 50))
    ax.set_xlabel('Reference minus prepublication accuracy (pp)', labelpad=10)
    ax.set_title('Top-1 difference and 95% interval', loc='left', pad=12)
    fig.subplots_adjust(left=.43, right=.91, top=.90, bottom=.13)
    save(fig, 'figure-4-reassessments')


def supporting_reassessments():
    fig, axs = plt.subplots(1, 2, figsize=(7.5, 4.9))
    for index, (k, ax) in enumerate(zip([3, 10], axs)):
        labels = [r[3] for r in REASSESSMENTS] if index == 0 else [''] * len(REASSESSMENTS)
        forest(ax, reassessment_rows(k), labels, (-10, 60))
        ax.set_title(f'Top-{k}', loc='left', pad=12)
    fig.supxlabel('Reference minus prepublication accuracy (pp)', y=.02, fontsize=9)
    fig.subplots_adjust(left=.40, right=.94, top=.90, bottom=.12, wspace=.42)
    save(fig, 'figure-reassessments-included')


def run():
    OUT.mkdir(exist_ok=True)
    accuracy_trajectories()
    trajectories(False, 'figure-S2-all-snapshot-pairs')
    supporting_trajectories()
    supporting_reassessments()
    print('Exported one main and three supporting figures as PDF, SVG and PNG.')


if __name__ == '__main__':
    run()

