"""Plot the latest complete scaling run; place in the project scripts folder."""
import argparse
import csv
import json
import math
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

ENGINES = ('DuckDB', 'ClickHouse', 'PostgreSQL')
COLORS = {'DuckDB': '#2563eb', 'ClickHouse': '#d97706', 'PostgreSQL': '#0f766e'}
SIZES = (1000, 10000, 100000, 1000000)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, help='Scaling summary CSV')
    parser.add_argument('--output-dir', type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    if args.input:
        source = args.input
    else:
        source = None
        for candidate in sorted((root / 'results').glob('scaling_*_summary.csv'), reverse=True):
            meta = candidate.with_name(candidate.name.replace('_summary.csv', '_metadata.json'))
            if meta.is_file() and json.loads(meta.read_text()).get('status') == 'complete':
                source = candidate
                break
        if source is None:
            raise SystemExit('No complete scaling run found. Run scripts/run_scaling.py first.')
    with source.open(newline='') as handle:
        raw = list(csv.DictReader(handle))
    data = {}
    for row in raw:
        key = (row['query'], row['engine'], int(row['rows']))
        if key in data:
            raise ValueError(f'Duplicate measurement: {key}')
        avg, sd = float(row['mean_seconds']) * 1000, float(row['stdev_seconds']) * 1000
        if not math.isfinite(avg) or not math.isfinite(sd) or avg <= 0 or sd < 0:
            raise ValueError(f'Invalid measurement: {key}')
        data[key] = (avg, sd)
    expected = {(q, e, n) for q in ('Q1', 'Q6') for e in ENGINES for n in SIZES}
    if set(data) != expected:
        raise ValueError('Expected Q1 and Q6 for all three engines at all four sizes.')
    out = args.output_dir or root / 'results' / source.stem.replace('_summary', '_charts')
    out.mkdir(parents=True, exist_ok=True)
    plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 11,
                         'axes.spines.top': False, 'axes.spines.right': False})
    for query in ('Q1', 'Q6'):
        fig, ax = plt.subplots(figsize=(9, 6))
        for engine in ENGINES:
            values = [data[query, engine, n][0] for n in SIZES]
            spreads = [data[query, engine, n][1] for n in SIZES]
            ax.errorbar(SIZES, values, yerr=spreads, marker='o', linewidth=2,
                        capsize=4, color=COLORS[engine], label=engine)
        ax.set_xscale('log')
        ax.set_xticks(SIZES, ['1K', '10K', '100K', '1M'])
        ax.set_ylim(bottom=0)
        ax.set_xlabel('Lineitem rows (logarithmic spacing)')
        ax.set_ylabel('Mean client elapsed time (ms)')
        ax.set_title(f'{query}: execution time as data grows', loc='left', fontweight='bold', pad=16)
        ax.grid(axis='y', alpha=0.2)
        ax.legend(frameon=False)
        fig.text(0.13, 0.045, 'Five measured runs after one warm-up. Error bars: sample standard deviation.\nSingle-thread query settings. Client transport and Docker overhead included.', fontsize=9, color='#475569')
        fig.subplots_adjust(bottom=0.23, top=0.87)
        fig.savefig(out / f'{query.lower()}_scaling.png', dpi=200)
        fig.savefig(out / f'{query.lower()}_scaling.pdf')
        plt.close(fig)
    # Record exactly which existing results were plotted.
    (out / 'source.txt').write_text(source.name + '\nNo values were altered. Seconds converted to milliseconds.\n')
    print(f'Created Q1 and Q6 charts (PNG and PDF) in {out}')


if __name__ == '__main__':
    main()
