"""Controlled MergeTree sorting-key comparison; original tables untouched."""
import argparse
import csv
import json
import os
import platform
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean, stdev, median

import clickhouse_connect
import duckdb
from compare_three import QUERIES, assert_equal
from run_scaling import SIZES, ORDER, row_digest
from benchmark_projection import build_query

ROOT = Path(__file__).resolve().parents[1]
KEYS = {'order_key': ORDER, 'ship_date': 'l_shipdate, l_orderkey, l_linenumber'}
SETTINGS = {'max_threads': 1, 'use_query_cache': 0, 'use_uncompressed_cache': 0}
REFERENCE = ROOT / 'results/scaling_20261211T130700_729251Z_metadata.json'


def dump(path, value):
    path.write_text(json.dumps(value, indent=2, default=str) + '\n')


def write_csv(path, rows):
    with path.open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def records(ch, query, settings=None):
    result = ch.query(query, settings=settings or SETTINGS)
    return [dict(zip(result.column_names, row)) for row in result.result_rows]


def parts(ch, table):
    return records(ch, f"""SELECT name, part_type, rows, marks, bytes_on_disk,
        data_compressed_bytes, data_uncompressed_bytes FROM system.parts
        WHERE database = 'benchmark' AND table = '{table}' AND active ORDER BY name""")


def digest(ch, table):
    with ch.query_row_block_stream(f'SELECT * FROM {table} ORDER BY {ORDER}', settings=SETTINGS) as stream:
        return row_digest(row for block in stream for row in block)


def diagnostic(ch, query):
    tag = 'adb_sort_' + uuid.uuid4().hex
    result = ch.query(query, settings={**SETTINGS, 'log_comment': tag}).result_rows
    for _ in range(60):
        logs = records(ch, f"""SELECT query_id, query_duration_ms, read_rows, read_bytes,
            memory_usage, ProfileEvents, peak_threads_usage, query_cache_usage
            FROM system.query_log WHERE type = 'QueryFinish' AND log_comment = '{tag}'
            ORDER BY event_time_microseconds DESC LIMIT 1""")
        if logs:
            return result, logs[0]
        time.sleep(0.5)
    raise RuntimeError(f'Query log unavailable: {tag}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rows', nargs='+', type=int, choices=SIZES, default=list(SIZES))
    parser.add_argument(
        '--fixed-granularity',
        action='store_true',
        help='Disable adaptive byte-based index granularity.',
    )
    args = parser.parse_args()
    sizes = sorted(set(args.rows))
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S_%fZ')
    experiment = (
        'clickhouse_sorting_fixed'
        if args.fixed_granularity
        else 'clickhouse_sorting'
    )
    output = ROOT / 'results' / experiment / stamp
    output.mkdir(parents=True)
    ref = json.loads(REFERENCE.read_text())
    meta = dict(status='incomplete', sizes=sizes, sorting_keys=KEYS, settings=SETTINGS,
                reference=str(REFERENCE.relative_to(ROOT)), python=platform.python_version(),
                platform=platform.platform(), preparation='Identical 10000-row input batches; OPTIMIZE FINAL on scratch tables only; one active part required.',
                measurement='Client wall time; six runs, first excluded; diagnostics separate; warm caches allowed.', datasets={})
    meta['fixed_granularity'] = args.fixed_granularity
    meta['granularity_overrides'] = (
        {
            'index_granularity': 8192,
            'index_granularity_bytes': 0,
        }
        if args.fixed_granularity
        else {}
    )
    dump(output / 'metadata.json', meta)
    raw, summary, storage, diagnostics = [], [], [], []
    ch = clickhouse_connect.get_client(host=os.getenv('CLICKHOUSE_HOST','localhost'), port=8123,
        username=os.getenv('CLICKHOUSE_USER','benchmark'), password=os.getenv('CLICKHOUSE_PASSWORD','benchmark_local'), database='benchmark')
    try:
        meta['clickhouse_version'] = ch.query('SELECT version()').result_rows[0][0]
        with duckdb.connect(str(ROOT/'data/tpch_scaling.duckdb'), read_only=True) as db:
            db.execute('SET threads=1')
            db.execute("SET memory_limit='1GB'")
            for n in sizes:
                base = f'scale_lineitem_{n}'
                tables = {k: f'adb_sort_{uuid.uuid4().hex}_{k}' for k in KEYS}
                created = []
                try:
                    ddl = ch.query(f'SHOW CREATE TABLE {base}').result_rows[0][0]
                    prefix = f'CREATE TABLE benchmark.{base}'
                    old_order = f'ORDER BY ({ORDER})'
                    if not ddl.startswith(prefix) or ddl.count(old_order) != 1:
                        raise RuntimeError(f'Unexpected base DDL: {ddl}')
                    for k, table in tables.items():
                        statement = ddl.replace(prefix, f'CREATE TABLE benchmark.{table}', 1).replace(old_order, f'ORDER BY ({KEYS[k]})', 1)
                        if args.fixed_granularity:
                            import re

                            statement, replacements = re.subn(
                                r'\bindex_granularity\s*=\s*8192\b',
                                'index_granularity = 8192, '
                                'index_granularity_bytes = 0',
                                statement,
                            )

                            if replacements != 1:
                                raise RuntimeError(
                                    f'Unexpected granularity DDL: {statement}'
                                )

                        ch.command(statement)
                        created.append(table)
                        (output/f'{n}_{k}_create.sql').write_text(statement+';\n')
                    cursor = db.execute(f'SELECT * FROM {base} ORDER BY {ORDER}')
                    names = [c[0] for c in cursor.description]
                    while True:
                        batch = cursor.fetchmany(10000)
                        if not batch:
                            break
                        for table in tables.values():
                            ch.insert(table, batch, column_names=names, settings={'async_insert':0})
                    for table in tables.values():
                        ch.command(f'OPTIMIZE TABLE {table} FINAL', settings={'optimize_throw_if_noop':0})
                    before = {k: parts(ch,t) for k,t in tables.items()}
                    for k, table in tables.items():
                        p = before[k]
                        if len(p)!=1 or p[0]['rows']!=n:
                            raise RuntimeError(f'Expected one complete part: {p}')
                        if digest(ch,table)!=ref['data_sha256'][str(n)]:
                            raise RuntimeError(f'Digest mismatch: {table}')
                        storage.append({
                            "rows": n,
                            "configuration": k,
                            **{field: value for field, value in p[0].items()
                               if field != "rows"},
                        })
                    if before['order_key'][0]['part_type'] != before['ship_date'][0]['part_type']:
                        raise RuntimeError('Part formats differ')
                    key, date = db.execute(f'SELECT quantile_disc(l_orderkey, 0.01), quantile_disc(l_shipdate, 0.01) FROM {base}').fetchone()
                    if n==1000000:
                        key, date = 10052, '1992-03-17'
                    templates = {**QUERIES, 'P1':build_query('{table}',1),
                        'F_KEY':f'SELECT COUNT(*) AS matching_rows, SUM(l_extendedprice) AS revenue FROM {{table}} WHERE l_orderkey <= {int(key)}',
                        'F_DATE':f"SELECT COUNT(*) AS matching_rows, SUM(l_extendedprice) AS revenue FROM {{table}} WHERE l_shipdate <= DATE '{date}'"}
                    expected = {q:db.execute(t.format(table=base)).fetchall() for q,t in templates.items()}
                    meta['datasets'][str(n)] = dict(sha256=ref['data_sha256'][str(n)], thresholds={'orderkey':key,'shipdate':str(date)}, queries=templates, expected=expected, parts_before=before)
                    for run in range(1,7):
                        workloads = list(templates)
                        offset=(run-1)%len(workloads)
                        for pos,q in enumerate(workloads[offset:]+workloads[:offset]):
                            variants=list(KEYS)
                            if (run+pos)%2: variants.reverse()
                            for k in variants:
                                query=templates[q].format(table=tables[k])
                                start=time.perf_counter()
                                result=ch.query(query,settings=SETTINGS).result_rows
                                elapsed=time.perf_counter()-start
                                assert_equal(expected[q],result,f'{n}/{q}/{k}/{run}')
                                raw.append(dict(rows=n,query=q,configuration=k,run=run,warmup=run==1,seconds=elapsed))
                    for q, template in templates.items():
                        for k,table in tables.items():
                            times=[r['seconds'] for r in raw if r['rows']==n and r['query']==q and r['configuration']==k and not r['warmup']]
                            summary.append(dict(rows=n,query=q,configuration=k,measured_runs=len(times),mean_seconds=mean(times),stdev_seconds=stdev(times),median_seconds=median(times)))
                            query=template.format(table=table)
                            plan=ch.query('EXPLAIN PLAN indexes=1 '+query,settings=SETTINGS).result_rows
                            (output/f'{n}_{q}_{k}_plan.txt').write_text('\n'.join(str(r[0]) for r in plan)+'\n')
                            result, log=diagnostic(ch,query)
                            assert_equal(expected[q],result,f'{n}/{q}/{k}/diagnostic')
                            events=log.pop('ProfileEvents')
                            dump(output/f'{n}_{q}_{k}_log.json',dict(log=log,ProfileEvents=events))
                            if log['peak_threads_usage']!=1:
                                raise RuntimeError(f'Unexpected diagnostic thread count: {log}')
                            diagnostics.append(dict(rows=n,query=q,configuration=k,**log,
                                selected_parts=events.get('SelectedParts',0), selected_parts_total=events.get('SelectedPartsTotal',0),
                                selected_marks=events.get('SelectedMarks',0), selected_marks_total=events.get('SelectedMarksTotal',0),
                                read_compressed_bytes=events.get('ReadCompressedBytes',0)))
                            print(f'{n:>10,} {q:6} {k:10} {mean(times)*1000:9.3f} ms | read {log["read_rows"]:,} | PASS',flush=True)
                    if args.fixed_granularity:
                        totals = {
                            int(r['selected_marks_total'])
                            for r in diagnostics
                            if r['rows'] == n
                        }

                        expected_granules = (n + 8191) // 8192

                        if totals != {expected_granules}:
                            raise RuntimeError(
                                f'Fixed granularity verification failed: '
                                f'expected {expected_granules}, got {totals}'
                            )

                    after={k:parts(ch,t) for k,t in tables.items()}
                    if before!=after:
                        raise RuntimeError('Active part layout changed during measurement')
                    meta['datasets'][str(n)]['parts_after']=after
                finally:
                    for table in created:
                        ch.command(f'DROP TABLE {table} SYNC')
                for name,rows in [('raw',raw),('summary',summary),('storage',storage),('diagnostics',diagnostics)]:
                    write_csv(output/f'{name}.csv',rows)
                dump(output/'metadata.json',meta)
        meta['status']='complete'
    finally:
        dump(output/'metadata.json',meta)
        ch.close()
    print(f'Results: {output.relative_to(ROOT)}')


if __name__=='__main__':
    main()
