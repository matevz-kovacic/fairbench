"""Draw the Results figures from the verified, unchanged source tables."""
import math

import matplotlib
matplotlib.use('Agg')
from matplotlib import font_manager
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import MaxNLocator
from matplotlib.transforms import ScaledTranslation
import numpy as np
import pandas as pd

from analyze import SYSTEMS, LABELS, KS, TABLES, HERE

OUT = HERE / 'figures'
FONTS = HERE / 'fonts'
if FONTS.is_dir():
    for _file in sorted(FONTS.glob('*.ttf')):
        font_manager.fontManager.addfont(str(_file))
# All figures use the vendored face for the submission PDFs; journal
# production resets figure type, so dropping the first entry reverts
# the whole set to Arial.
MAIN_FONT = ['Barlow Semi Condensed', 'Arial', 'DejaVu Sans']
BASELINE, LATER = '#68747C', '#006BA2'
INK, GRID = '#25313A', '#E6E9EB'
plt.rcParams.update({
    'font.family': MAIN_FONT, 'font.size': 8.5,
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


# Fig. 2 is laid out in millimetres on a fixed 180 x 84 mm page,
# with all type between 5.5 and 7 pt at final size.
MM = 1 / 25.4
LINE, AXIS, RULE = '#A9B2B8', '#A0A8AD', '#D9DDE0'
T_LETTER = 7      # panel letters, bold
T_HEAD = 7        # panel titles, medium
T_ROW = 6.5       # system names, legend
T_VAL = 6         # accuracies above the dots
T_SMALL = 5.5     # n, cohort tags, column heads, tick labels
T_AXIS = 6        # axis title
MARK = 16         # dot area, pt^2 (about 1.6 mm across)
MASK = dict(boxstyle='square,pad=0.08', fc='white', ec='none')
# The dots are 4 pt across, so the bracket 3.3 pt below the line
# clears them by about 1 pt and never runs through the filled
# circle.
BRACKET = '#878E93'
BRACKET_LW = .6
BRACKET_DROP = 3.3   # pt below the dumbbell line
BRACKET_CAP = 2.4    # pt, full cap height
ELBOW = '#B7BFC4'


class Page:
    """A figure laid out in millimetres, y measured from the top."""

    def __init__(self, w, h):
        self.W, self.H = w, h
        self.fig = plt.figure(figsize=(w * MM, h * MM))
        self.o = self.fig.add_axes([0, 0, 1, 1], zorder=0)
        self.o.set_xlim(0, w)
        self.o.set_ylim(h, 0)
        self.o.axis('off')

    def axes(self, x, y, w, h):
        ax = self.fig.add_axes([x / self.W, 1 - (y + h) / self.H,
                                w / self.W, h / self.H], zorder=1)
        ax.patch.set_alpha(0)
        return ax

    def text(self, x, y, s, **kw):
        kw.setdefault('va', 'baseline')
        kw.setdefault('color', INK)
        return self.o.text(x, y, s, clip_on=False, **kw)

    def width_mm(self, artist):
        r = self.fig.canvas.get_renderer()
        return artist.get_window_extent(r).width / self.fig.dpi * 25.4

    def legend(self, x, y, items):
        for kind, label in items:
            if kind == 'pre':
                self.o.scatter([x + .9], [y], s=MARK,
                               facecolor='white', edgecolor=BASELINE,
                               linewidth=.8, clip_on=False)
            elif kind == 'late':
                self.o.scatter([x + .9], [y], s=MARK, facecolor=LATER,
                               edgecolor='none', clip_on=False)
            elif kind == 'bracket':
                self.o.plot([x - .6, x + 3.4], [y, y], color=BRACKET,
                            lw=BRACKET_LW, solid_capstyle='butt',
                            marker='|', markersize=BRACKET_CAP,
                            markeredgewidth=BRACKET_LW, clip_on=False)
                x += 2
            t = self.text(x + 2.6, y, label, fontsize=T_ROW,
                          va='center')
            x += 2.6 + self.width_mm(t) + 5

    def save(self, name):
        for ext in ('pdf', 'svg'):
            self.fig.savefig(OUT / (name + '.' + ext))
        self.fig.savefig(OUT / (name + '.png'), dpi=300)
        plt.close(self.fig)


def value_axis(ax, top, bottom):
    ax.set_xlim(-4, 104)
    ax.set_ylim(bottom, top)
    ticks = (0, 25, 50, 75, 100)
    ax.set_xticks(ticks)
    ax.set_xticklabels([str(t) for t in ticks])
    ax.set_yticks([])
    for side in ('top', 'right', 'left'):
        ax.spines[side].set_visible(False)
    sp = ax.spines['bottom']
    sp.set_bounds(0, 100)
    sp.set_color(AXIS)
    sp.set_linewidth(.5)
    ax.tick_params(axis='x', length=2, width=.5, color=AXIS,
                   labelsize=T_SMALL, labelcolor=BASELINE, pad=1.2)
    ax.set_axisbelow(True)
    ax.grid(axis='x', color=GRID, lw=.45)


def dumbbell(ax, r, y):
    ax.plot([r['pre'], r['late']], [y, y], color=LINE, lw=.9,
            solid_capstyle='butt', zorder=2)
    ax.scatter([r['pre']], [y], s=MARK, facecolor='white',
               edgecolor=BASELINE, linewidth=.8, zorder=3)
    ax.scatter([r['late']], [y], s=MARK, facecolor=LATER,
               edgecolor='none', zorder=3)
    # 3.6 pt up: the mask's pad must clear the open circle's stroke
    # (outer radius about 2.7 pt), or the white box cuts the arc.
    for v, color, weight in ((r['pre'], BASELINE, 'normal'),
                             (r['late'], LATER, 'semibold')):
        ax.annotate(f'{v:.1f}', (v, y), xytext=(0, 3.6),
                    textcoords='offset points', ha='center',
                    va='bottom', fontsize=T_VAL, color=color,
                    fontweight=weight, bbox=MASK, zorder=4)


def gain_bracket(ax, r, y, where, clipped):
    """95% CI of the paired increase on the accuracy axis, anchored
    at the open circle: (open + CI low) to (open + CI high). A
    bound outside 0-100 is clipped, loses its cap, and is reported
    for the caption."""
    lo, hi = r['pre'] + r['lo'], r['pre'] + r['hi']
    a, b = max(lo, 0.0), min(hi, 100.0)
    if (a, b) != (lo, hi):
        clipped.append(f'{where}: {lo:.1f}-{hi:.1f} clipped to '
                       f'{a:.1f}-{b:.1f}')
    off = ax.transData + ScaledTranslation(
        0, -BRACKET_DROP / 72, ax.figure.dpi_scale_trans)
    ax.plot([a, b], [y, y], transform=off, color=BRACKET,
            lw=BRACKET_LW, solid_capstyle='butt', zorder=2)
    caps = [x for x, cut in ((a, a != lo), (b, b != hi)) if not cut]
    ax.plot(caps, [y] * len(caps), transform=off, linestyle='none',
            marker='|', markersize=BRACKET_CAP,
            markeredgewidth=BRACKET_LW, color=BRACKET, zorder=2)


# Rows of the main figure, top to bottom: row position, system,
# subset in the summary table. LIRICAL appears once because its
# eligible cohort is the shared cohort.
MAIN_ROWS = [
    (0.00, 'exomiser', 'all_eligible'),
    (1.00, 'exomiser', 'shared_eligible'),
    (2.45, 'lirical', 'all_eligible'),
    (3.90, 'phrank', 'all_eligible'),
    (4.90, 'phrank', 'shared_eligible'),
    (6.35, 'phen2disease', 'all_eligible'),
    (7.35, 'phen2disease', 'shared_eligible'),
]
MAIN_SEPS = (1.725, 3.175, 5.625)


def main_results():
    """Fig. 2 in the accepted design, laid out in millimetres at
    exactly 180 x 84 mm (no tight bounding box), all type between
    5.5 and 7 pt. Panels a-c are Top-1/3/10; within each system
    the upper row is all its eligible cases and the lower row the
    shared cohort, LIRICAL once. The 95% interval of the increase
    is a bracket below each pair, anchored at the open circle; a
    bound outside 0-100 is clipped, loses its cap and is printed
    for the caption."""
    frame = pd.read_csv(TABLES / 'main-summary.csv')
    frame = frame[frame.stratum.eq('all') & frame.evidence.eq('all')]
    data = {(r.subset, r.system, r.top_k):
            dict(n=int(r.n), pre=r.baseline_percent,
                 late=r.later_percent, lo=r.ci_low_pp, hi=r.ci_high_pp)
            for r in frame.itertuples()}
    clipped = []
    pg = Page(180, 84)
    lbl, pw, gap = 39.5, 43, 5.5
    xs = [lbl + i * (pw + gap) for i in range(3)]
    pg.legend(.3, 3.2, [
        ('pre', 'Prepublication data'), ('late', 'Latest data'),
        ('bracket', '95% CI of the increase, anchored at the open '
                    'circle')])
    pitch, top, bottom = 7.2, -.62, 7.77
    y0, ah = 14, (bottom - top) * pitch
    ymm = lambda y: y0 + (y - top) * pitch
    for c, k in enumerate(KS):
        ax = pg.axes(xs[c], y0, pw, ah)
        value_axis(ax, top, bottom)
        for y, s, subset in MAIN_ROWS:
            dumbbell(ax, data[subset, s, k], y)
            gain_bracket(ax, data[subset, s, k], y,
                         f'Top-{k} {LABELS[s]} {subset}', clipped)
        pg.text(xs[c] + .3, 11.6, chr(97 + c), fontsize=T_LETTER,
                fontweight='bold')
        pg.text(xs[c] + 3.4, 11.6, f'Top-{k}', fontsize=T_HEAD,
                fontweight='medium')
    # label column: system name on its all-eligible row; the shared
    # cohort hangs under it on an elbow (a subset of those
    # patients), with its n
    tag_x, n_x = 16.9, 38.4
    pg.text(tag_x, 15.2, 'Cohort', fontsize=T_SMALL, color=BASELINE)
    pg.text(n_x, 15.2, 'n', fontsize=T_SMALL, color=BASELINE,
            ha='right')
    first = {}
    for y, s, subset in MAIN_ROWS:
        n = data[subset, s, 1]['n']
        pg.text(n_x, ymm(y), f'{n:,}', fontsize=T_SMALL,
                color=BASELINE, va='center', ha='right')
        if subset == 'all_eligible':
            first[s] = y
            pg.text(0, ymm(y), LABELS[s], fontsize=T_ROW,
                    va='center')
            tag = 'Both cohorts' if s == 'lirical' else 'All eligible'
            pg.text(tag_x, ymm(y), tag, fontsize=T_SMALL,
                    color=BASELINE, va='center')
        else:
            ex, ya, yb = tag_x + .5, ymm(first[s]) + 1.3, ymm(y)
            pg.o.plot([ex, ex, ex + 1.1], [ya, yb, yb], color=ELBOW,
                      lw=.5, solid_joinstyle='miter', clip_on=False)
            pg.text(ex + 1.7, yb, 'Shared cohort', fontsize=T_SMALL,
                    color=BASELINE, va='center')
    for y in MAIN_SEPS:
        pg.o.plot([0, 180], [ymm(y)] * 2, color=RULE, lw=.4,
                  zorder=0)
    pg.text(xs[1] + pw / 2, y0 + ah + 6.6, 'Causal-gene accuracy (%)',
            fontsize=T_AXIS, ha='center')
    pg.save('figure-main-results')
    print('Fig. 2 brackets clipped at 0/100 (state in caption):',
          '; '.join(clipped) if clipped else 'none')


def protocol_schematic():
    """Figure 1: the Fairbench protocol on one true time axis.
    Releases are drawn as the intervals during which each is
    current (irregular, as in reality); the two runs are bars
    ending at the release date each one uses, in the symbols of
    the result figures (open gray = prepublication data, filled
    blue = latest data)."""
    mathtext = {'mathtext.fontset': 'custom',
                'mathtext.rm': 'Barlow Semi Condensed',
                'mathtext.it': 'Barlow Semi Condensed:italic',
                'mathtext.bf': 'Barlow Semi Condensed:bold'}
    with matplotlib.rc_context(mathtext):
        _protocol_schematic_body()


def _protocol_schematic_body():
    fig, ax = plt.subplots(figsize=(7.08, 2.18))
    ax.set_xlim(0, 88)
    ax.set_ylim(7, 100)
    ax.axis('off')
    edges = [7, 18, 36, 42.5, 52, 61.5, 68, 71.5, 76]
    band_b, band_t = 70, 84
    case_x, pre_x, late_x = 54.5, 52, 71.5
    cell_labels = ['$D_1$', '$D_2$', r'$\cdots$', '$D_{i-1}$',
                   '$D_i$', '$D_{i+1}$', r'$\cdots$', '$D_n$']
    for a, b in zip(edges, edges[1:]):
        ax.add_patch(plt.Rectangle(
            (a, band_b), b - a, band_t - band_b,
            facecolor='#F2F4F5' if a == pre_x else 'white',
            edgecolor='#A0A8AD', linewidth=.8))
    ax.annotate('', xy=(83, band_b), xytext=(3, band_b),
                arrowprops=dict(arrowstyle='-|>', color=INK,
                                linewidth=1.0, mutation_scale=10))
    ax.text(83, 62.5, 'time', ha='right', fontsize=6.8,
            color=BASELINE)
    for i, (a, b) in enumerate(zip(edges, edges[1:])):
        x, color, weight = (a + b) / 2, '#A0A8AD', 400
        if a == pre_x:
            color, weight = BASELINE, 600
        elif a == late_x:
            color, weight = LATER, 600
        ax.text(x, 77, cell_labels[i], ha='center', va='center',
                fontsize=6.5, color=color, fontweight=weight)
    ax.text(7, 88, 'knowledge-database releases, each current '
            'until the next', ha='left', fontsize=7.3,
            color=BASELINE)
    ax.plot([76, 76], [84, 93.5], color='#A0A8AD', lw=.6,
            linestyle=(0, (1, 2)))
    ax.text(77.5, 96, 'study cutoff', ha='center', fontsize=6.8,
            color=BASELINE)
    ax.plot([case_x, case_x], [52, 90], color=INK, lw=.9,
            linestyle=(0, (4, 3)))
    ax.text(case_x, 96, "patient's case report", ha='center',
            fontsize=8, fontweight=600)
    for x, y in ((pre_x, 52), (late_x, 24.0)):
        ax.plot([x, x], [y, band_b], color='#A0A8AD', lw=.6,
                linestyle=(0, (1, 2)), zorder=1)
    ax.plot([7, pre_x], [52, 52], color=BASELINE, lw=2.2,
            solid_capstyle='butt')
    ax.scatter([pre_x], [52], s=46, facecolor='white',
               edgecolor=BASELINE, linewidth=1.3, zorder=5)
    ax.text(7, 55.5, 'Prepublication data — the Fairbench arm',
            ha='left', fontsize=8, fontweight=600, color=BASELINE)
    ax.text(7, 45.2, '$D_i$, the most recent release strictly '
            'before the case report; selected for each patient',
            ha='left', fontsize=6.8, fontstyle='italic',
            color=BASELINE)
    ax.plot([7, late_x], [24.0, 24.0], color=LATER, lw=2.2,
            solid_capstyle='butt')
    ax.scatter([late_x], [24.0], s=46, color=LATER, zorder=5)
    ax.text(7, 27.5, 'Latest data — standard practice',
            ha='left', fontsize=8, fontweight=600, color=LATER)
    ax.text(7, 17.2, '$D_n$, the last recovered '
            'release before the study cutoff; the same for every '
            'patient', ha='left', fontsize=6.8,
            fontstyle='italic', color=LATER)
    ax.text(41.5, 8.8, 'identical in both arms: patient inputs, '
            'ranking implementation and settings', ha='center',
            fontsize=7, color=INK)
    save(fig, 'figure-protocol-schematic')


def run():
    OUT.mkdir(exist_ok=True)
    protocol_schematic()
    main_results()
    accuracy_trajectories()
    trajectories(False, 'figure-S2-all-snapshot-pairs')
    supporting_trajectories()
    supporting_reassessments()
    print('Exported one main and three supporting figures as PDF, SVG and PNG.')


if __name__ == '__main__':
    run()

