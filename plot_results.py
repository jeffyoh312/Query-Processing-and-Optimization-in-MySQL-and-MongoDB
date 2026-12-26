"""Draw the figures from the results of a benchmark run."""
import argparse
import csv
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

from queries import QUERIES

RESULTS_DIR = Path(__file__).parent / 'results'
DATABASES = ['MySQL', 'MongoDB']
STRATEGY_STYLE = {
    'none': ('No index', '#257de0', 'o'),
    'single': ('Single-column indexes', '#f47230', 's'),
    'compound': ('Compound indexes', '#00b894', '^'),
}
PLAN_STYLE = {
    'full_scan_ms': ('Forced full scan', '#257de0', 'o'),
    'index_ms': ('Forced index', '#f47230', 's'),
}

plt.rcParams.update({
    'font.size': 9, 'axes.titlesize': 10, 'axes.spines.top': False,
    'axes.spines.right': False, 'axes.grid': True, 'axes.axisbelow': True,
    'grid.color': '#e1e0d9', 'grid.linewidth': 0.6, 'lines.linewidth': 2,
    'lines.markersize': 6, 'legend.frameon': False, 'savefig.dpi': 300,
    'savefig.bbox': 'tight',
})


def read_csv(path):
    with path.open(newline='', encoding='utf-8') as f:
        return list(csv.DictReader(f))


def short(number):
    return f'{number // 1000}k' if number >= 1000 else str(number)


def save(figure, path):
    figure.savefig(path)
    plt.close(figure)
    print(f'Saved {path}')


def strategy_legend(figure, axis):
    handles, labels = axis.get_legend_handles_labels()
    figure.legend(handles, labels, loc='upper center', ncol=3, bbox_to_anchor=(0.5, 1.0))


def plot_query_times(rows, path):
    """Line chart of mean time against dataset size, one panel per query."""
    figure, axes = plt.subplots(2, 4, figsize=(11, 5.6), sharex=True, sharey=True)
    for row_axes, database in zip(axes, DATABASES):
        for axis, query in zip(row_axes, QUERIES):
            for strategy, (label, color, marker) in STRATEGY_STYLE.items():
                points = [r for r in rows if (r['database'], r['query'], r['strategy'])
                          == (database, query, strategy)]
                axis.plot([int(r['orders']) for r in points],
                          [float(r['mean_ms']) for r in points],
                          color=color, marker=marker, label=label)
            sizes = sorted({int(r['orders']) for r in rows})
            axis.set(xscale='log', yscale='log', title=f'{database} {query}')
            axis.set_xticks(sizes, [short(s) for s in sizes])
            axis.minorticks_off()
    for axis in axes[1]:
        axis.set_xlabel('Orders')
    for axis in axes[:, 0]:
        axis.set_ylabel('Mean time (ms, log scale)')
    figure.tight_layout(rect=(0, 0, 1, 0.94))
    strategy_legend(figure, axes[0, 0])
    save(figure, path)


def plot_speedup(rows, path):
    """Bar chart of the speedup over no index at the largest dataset size."""
    largest = max(int(r['orders']) for r in rows)
    figure, axes = plt.subplots(1, 2, figsize=(9, 3.6), sharey=True)
    for axis, database in zip(axes, DATABASES):
        for offset, strategy in ((-0.2, 'single'), (0.2, 'compound')):
            label, color, _ = STRATEGY_STYLE[strategy]
            values = [next(float(r['speedup_vs_no_index']) for r in rows
                           if (r['database'], int(r['orders']), r['query'], r['strategy'])
                           == (database, largest, query, strategy)) for query in QUERIES]
            bars = axis.bar([i + offset for i in range(len(QUERIES))], values, width=0.37,
                            color=color, label=label)
            axis.bar_label(bars, labels=[f'{v:.0f}×' if v >= 100 else f'{v:.1f}×'
                                         for v in values], padding=2, fontsize=8)
        axis.axhline(1, color='#52514e', linewidth=1)
        axis.set(yscale='log', title=f'{database}, {largest:,} orders')
        axis.margins(y=0.1)
        axis.set_xticks(range(len(QUERIES)), QUERIES)
        axis.grid(axis='x', visible=False)
    axes[0].set_ylabel('Speedup over no index (log scale)')
    figure.tight_layout(rect=(0, 0, 1, 0.92))
    strategy_legend(figure, axes[0])
    save(figure, path)


def plot_plan_choice(rows, path):
    """Forced plans against selectivity, with the plan the optimizer picked marked."""
    figure, axes = plt.subplots(1, 2, figsize=(9, 3.8))
    for axis, database in zip(axes, DATABASES):
        points = [r for r in rows if r['database'] == database]
        selectivity = [float(r['selectivity_percent']) for r in points]
        for column, (label, color, marker) in PLAN_STYLE.items():
            axis.plot(selectivity, [float(r[column]) for r in points], color=color,
                      marker=marker, label=label)
        picked = [float(r['full_scan_ms' if r['optimizer_choice'] == 'full scan'
                          else 'index_ms']) for r in points]
        axis.scatter(selectivity, picked, s=110, facecolors='none', edgecolors='#0b0b0b',
                     linewidths=1.3, zorder=3, clip_on=False, label='Plan picked by optimizer')
        axis.set(title=f'{database}, {int(points[0]["orders"]):,} orders',
                 xlabel='Rows matched by the filter (%)')
        axis.set_ylim(bottom=0)
    axes[0].set_ylabel('Mean time (ms)')
    figure.tight_layout(rect=(0, 0, 1, 0.92))
    strategy_legend(figure, axes[0])
    save(figure, path)


def plot_index_costs(rows, path):
    """Index size and the time to insert 1,000 orders at the largest dataset size."""
    largest = max(int(r['orders']) for r in rows)
    rows = [r for r in rows if int(r['orders']) == largest]
    figure, axes = plt.subplots(1, 2, figsize=(9, 3.6))
    panels = (('index_size_mb', 'Secondary index size (MB)'),
              ('mean_insert_ms', 'Mean time to insert 1,000 orders (ms)'))
    for axis, (column, title) in zip(axes, panels):
        for offset, strategy in zip((-0.27, 0, 0.27), STRATEGY_STYLE):
            label, color, _ = STRATEGY_STYLE[strategy]
            values = [next(float(r[column]) for r in rows if r['database'] == database
                           and r['strategy'] == strategy) for database in DATABASES]
            bars = axis.bar([i + offset for i in range(2)], values, width=0.25,
                            color=color, label=label)
            axis.bar_label(bars, fmt='%.0f', padding=2, fontsize=8)
        axis.set_title(title)
        axis.margins(y=0.1)
        axis.set_xticks(range(2), DATABASES)
        axis.grid(axis='x', visible=False)
    figure.tight_layout(rect=(0, 0, 1, 0.92))
    strategy_legend(figure, axes[0])
    save(figure, path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', nargs='?', type=Path,
                        help='results folder of one run (default: the latest)')
    args = parser.parse_args()
    folder = args.folder or max((p for p in RESULTS_DIR.glob('*') if p.is_dir()), default=None)
    if folder is None:
        parser.error('no results found, run benchmark.py first')

    figures = folder / 'figures'
    figures.mkdir(exist_ok=True)
    queries = read_csv(folder / 'query_summary.csv')
    costs = read_csv(folder / 'index_costs.csv')
    plot_query_times(queries, figures / 'fig1_query_time_by_size.png')
    plot_speedup(queries, figures / 'fig2_speedup.png')
    plot_plan_choice(read_csv(folder / 'plan_choice_summary.csv'),
                     figures / 'fig3_plan_choice.png')
    plot_index_costs(costs, figures / 'fig4_index_costs.png')


if __name__ == '__main__':
    main()
