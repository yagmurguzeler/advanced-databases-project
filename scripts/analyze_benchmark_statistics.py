"""Validate committed benchmark repetitions and calculate descriptive statistics."""
import csv
import itertools
import json
import math
import statistics as st
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SIZES = (1000, 10000, 100000, 1000000)
ENGINES = ('DuckDB', 'ClickHouse', 'PostgreSQL')
SCALING = 'scaling_20261211T130700_729251Z'
WRITES = 'writes_batch_index_20261211T131807_025472Z'
REPRO = '20261212T104700_697597Z'
PROJECTION = '20261212T105654_039887Z'
SOURCES = [
    ('original_scaling', f'results/{SCALING}_raw.csv', 'query', ('Q1','Q6'), ENGINES),
    ('original_writes', f'results/{WRITES}_raw.csv', 'operation', ('insert_100','update_100'), ENGINES + ('PostgreSQL indexed',)),
    ('reproduction', f'results/reproduction/{REPRO}/scaling_{REPRO}_raw.csv', 'query', ('Q1','Q6'), ENGINES),
    ('projection', f'results/projection/{PROJECTION}/raw.csv', 'projection', ('P1','P2','P4','P8','P16'), ENGINES),
]

def require(condition, message):
    if not condition:
        raise ValueError(message)

def read_csv(path):
    with path.open(newline='') as f:
        return list(csv.DictReader(f))

def write_csv(path, rows):
    with path.open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)

def analyze(spec):
    name, relative, field, workloads, engines = spec
    path = ROOT / relative
    groups = defaultdict(dict)
    for row in read_csv(path):
        key = (int(row['rows']), row[field], row['engine'])
        run = int(row['run'])
        seconds = float(row['seconds'])
        require(run in range(1,7) and run not in groups[key], f'{name}: invalid or duplicate run {key}')
        require(row['warmup'] == str(run == 1), f'{name}: incorrect warmup {key}')
        require(math.isfinite(seconds) and seconds > 0, f'{name}: invalid duration {key}')
        if name == 'projection':
            require(int(row['columns']) == int(row[field][1:]), 'Projection width mismatch')
        if name == 'original_writes':
            require(int(row['affected_rows']) == 100, 'Batch size mismatch')
        groups[key][run] = seconds
    expected = set(itertools.product(SIZES, workloads, engines))
    require(set(groups) == expected, f'{name}: configuration coverage mismatch')
    summary_path = path.with_name(path.name.replace('raw.csv','summary.csv'))
    summary = {}
    for row in read_csv(summary_path):
        key = (int(row['rows']), row[field], row['engine'])
        require(key not in summary, f'{name}: duplicate summary {key}')
        summary[key] = row
    require(set(summary) == expected, f'{name}: summary coverage mismatch')
    output = []
    for key in sorted(groups):
        runs = groups[key]
        require(set(runs) == set(range(1,7)), f'{name}: missing repetitions {key}')
        values = [runs[i] for i in range(2,7)]
        avg, sd = st.mean(values), st.stdev(values)
        saved = summary[key]
        require(int(saved['measured_runs']) == 5, f'{name}: summary repetition mismatch')
        # Projection summaries use a different field name
        # for the same sample standard deviation in seconds.
        sd_column = (
            'std_seconds'
            if name == 'projection'
            else 'stdev_seconds'
        )

        for col, val in [
            ('mean_seconds', avg),
            (sd_column, sd),
        ]:
            require(
                col in saved,
                f'{name}: missing summary column {col}'
            )
            require(
                math.isclose(
                    float(saved[col]),
                    val,
                    rel_tol=1e-8,
                    abs_tol=1e-12
                ),
                f'{name}: {col} mismatch {key}'
            )
        q1, _, q3 = st.quantiles(values, n=4, method='inclusive')
        output.append(dict(experiment=name, rows=key[0], workload=key[1], engine=key[2], measured_runs=5,
            mean_ms=avg*1000, stdev_ms=sd*1000, median_ms=st.median(values)*1000,
            min_ms=min(values)*1000, max_ms=max(values)*1000, q1_ms=q1*1000, q3_ms=q3*1000,
            iqr_ms=(q3-q1)*1000, cv_pct=100*sd/avg, warmup_ms=runs[1]*1000))
    for row in output:
        peers = [r for r in output if (r['rows'],r['workload']) == (row['rows'],row['workload'])]
        pg = next(r for r in peers if r['engine']=='PostgreSQL')
        row['mean_speedup_vs_pg'] = pg['mean_ms']/row['mean_ms']
        row['median_speedup_vs_pg'] = pg['median_ms']/row['median_ms']
        row['mean_rank'] = 1+sum(r['mean_ms'] < row['mean_ms'] for r in peers)
        row['median_rank'] = 1+sum(r['median_ms'] < row['median_ms'] for r in peers)
    print(f'{name}: PASS — {len(output)} configurations, {len(output)*5} measured observations')
    return output

def main():
    rows = [r for spec in SOURCES for r in analyze(spec)]
    original = {(r['rows'],r['workload'],r['engine']):r for r in rows if r['experiment']=='original_scaling'}
    comparison = []
    for r in rows:
        if r['experiment'] != 'reproduction':
            continue
        o = original[(r['rows'],r['workload'],r['engine'])]
        comparison.append(dict(rows=r['rows'],workload=r['workload'],engine=r['engine'],original_mean_ms=o['mean_ms'],reproduction_mean_ms=r['mean_ms'],change_pct=100*(r['mean_ms']/o['mean_ms']-1),original_rank=o['mean_rank'],reproduction_rank=r['mean_rank'],rank_matches=o['mean_rank']==r['mean_rank']))
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S_%fZ')
    out = ROOT / 'results' / 'statistics' / stamp
    out.mkdir(parents=True, exist_ok=False)
    write_csv(out/'descriptive_statistics.csv', rows)
    write_csv(out/'reproduction_comparison.csv', comparison)
    metadata = dict(status='complete', timestamp_utc=stamp, sources=[s[1] for s in SOURCES], configurations=len(rows), measured_observations=sum(r['measured_runs'] for r in rows), quartile_method='inclusive linear interpolation', cv_flag_threshold_pct=20, limitations='Descriptive only; five measured runs; no additional exclusions; environments not pooled.')
    (out/'metadata.json').write_text(json.dumps(metadata,indent=2)+'\n')
    for name,*_ in SOURCES:
        subset=[r for r in rows if r['experiment']==name]
        print(f'{name}: CV >=20%: {sum(r["cv_pct"]>=20 for r in subset)}/{len(subset)}; mean/median rank differences: {sum(r["mean_rank"]!=r["median_rank"] for r in subset)}')
    print(f'Reproduction matching mean ranks: {sum(r["rank_matches"] for r in comparison)}/{len(comparison)}')
    print(f'Results: {out.relative_to(ROOT)}')

if __name__ == '__main__':
    main()
