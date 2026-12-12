"""Compare batch SQL inserts and indexed/unindexed PostgreSQL updates.

Uses scale_lineitem_* tables created by run_scaling.py. Never mutates them.
ClickHouse update method: ALTER TABLE UPDATE, waiting for local completion.
"""
import argparse
import csv
import json
import os
import platform
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean, stdev
from time import perf_counter

import clickhouse_connect
import duckdb
import psycopg
from psycopg import sql
from compare_three import assert_equal

SIZES = (1000, 10000, 100000, 1000000)
ENGINES = ('DuckDB', 'ClickHouse', 'PostgreSQL', 'PostgreSQL indexed')
ORDER = 'l_orderkey, l_linenumber'
BATCH = 100
COMMENT = 'benchmark_updated'


def predicate(rows):
    # Keys come exclusively from the generated numeric columns, never user SQL.
    return '(l_orderkey, l_linenumber) IN (' + ','.join(
        f'({int(row[0])},{int(row[3])})' for row in rows) + ')'


def run_one(engine, con, ch, pg, base, scratch, operation, held_out, selected, pg_index=False):
    created = False
    try:
        # Reset and full-table copy are outside the timed interval. Each trial
        # has the same logical initial data, but native physical layouts differ.
        if engine == 'DuckDB':
            con.execute(f'CREATE TABLE {scratch} AS SELECT * FROM {base}')
        elif engine == 'ClickHouse':
            ch.command(f'CREATE TABLE {scratch} AS {base}')
        else:
            pg.execute(f'CREATE TABLE {scratch} AS SELECT * FROM {base}')
        created = True
        if engine == 'ClickHouse':
            ch.command(f'INSERT INTO {scratch} SELECT * FROM {base}', settings={'async_insert': 0, 'max_threads': 1})
        elif engine == 'PostgreSQL':
            if pg_index:
                pg.execute(f'CREATE INDEX ON {scratch} (l_orderkey, l_linenumber)')
            pg.execute(f'ANALYZE {scratch}')
        rows = held_out if operation == 'insert_100' else selected
        condition = predicate(rows)
        names = [col[0] for col in con.execute(f'DESCRIBE {base}').fetchall()]
        # Do client metadata work outside the timer for all engines.
        insert_context = None
        if engine == 'ClickHouse' and operation == 'insert_100':
            insert_context = ch.create_insert_context(table=scratch, column_names=names,
                                                      data=rows, settings={'async_insert': 0})
        # Construct SQL and flatten the existing Python data outside timing.
        insert_sql, parameters = None, None
        if operation == 'insert_100' and engine in ('DuckDB', 'PostgreSQL'):
            marker = '?' if engine == 'DuckDB' else '%s'
            group = '(' + ','.join(marker for _ in names) + ')'
            insert_sql = f'INSERT INTO {scratch} VALUES ' + ','.join(group for _ in rows)
            parameters = [value for row in rows for value in row]
        start = perf_counter()
        if operation == 'insert_100':
            if engine == 'DuckDB':
                # Explicit commit is timed, as is PostgreSQL's autocommit INSERT.
                con.execute('BEGIN')
                try:
                    con.execute(insert_sql, parameters)
                    con.execute('COMMIT')
                except Exception:
                    con.execute('ROLLBACK')
                    raise
            elif engine == 'ClickHouse':
                ch.insert(context=insert_context)
            else:
                pg.execute(insert_sql, parameters)
        elif engine == 'ClickHouse':
            ch.command(f"ALTER TABLE {scratch} UPDATE l_comment = '{COMMENT}' WHERE {condition}",
                       settings={'mutations_sync': 1})
        elif engine == 'DuckDB':
            con.execute(f"UPDATE {scratch} SET l_comment = '{COMMENT}' WHERE {condition}")
        else:
            pg.execute(f"UPDATE {scratch} SET l_comment = '{COMMENT}' WHERE {condition}")
        elapsed = perf_counter() - start
        # Validate outside timing: total row count and every affected row.
        query = f'SELECT * FROM {scratch} WHERE {condition} ORDER BY {ORDER}'
        count_query = f'SELECT count(*) FROM {scratch}'
        if engine == 'DuckDB':
            actual = con.execute(query).fetchall()
            count = con.execute(count_query).fetchone()[0]
        elif engine == 'ClickHouse':
            actual = ch.query(query, settings={'use_query_cache': 0}).result_rows
            count = ch.query(count_query, settings={'use_query_cache': 0}).result_rows[0][0]
        else:
            actual = pg.execute(query).fetchall()
            count = pg.execute(count_query).fetchone()[0]
        expected = [tuple(row) for row in rows]
        if operation == 'update_100':
            index = names.index('l_comment')
            expected = [tuple(COMMENT if i == index else value for i, value in enumerate(row)) for row in rows]
        assert_equal(expected, actual, engine + ' ' + operation)
        base_count = con.execute(f'SELECT count(*) FROM {base}').fetchone()[0]
        if count != base_count + (BATCH if operation == 'insert_100' else 0):
            raise RuntimeError(f'{engine}: unexpected row count after write')
        return elapsed
    finally:
        # Drop only a table successfully created by this trial. Existing source
        # and smoke tables are never dropped, overwritten or updated.
        if created:
            if engine == 'DuckDB':
                con.execute(f'DROP TABLE {scratch}')
            elif engine == 'ClickHouse':
                ch.command(f'DROP TABLE {scratch} SYNC')
            else:
                pg.execute(f'DROP TABLE {scratch}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rows', nargs='+', type=int, choices=SIZES, default=list(SIZES))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    database = root / 'data' / 'tpch_scaling.duckdb'
    if not database.is_file():
        raise SystemExit('Run scripts/run_scaling.py first.')
    target = root / 'results'
    target.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S_%fZ')
    meta_path = target / f'writes_batch_index_{stamp}_metadata.json'
    meta = {'status': 'incomplete', 'timestamp_utc': stamp,
            'sizes': sorted(set(args.rows)), 'affected_rows': BATCH,
            'insert': '100 real held-out rows after the 1M prefix. One parameterized multi-row INSERT for DuckDB and PostgreSQL, native batch for ClickHouse. SQL construction and ClickHouse metadata lookup excluded.',
            'postgresql_variants': 'Heap without secondary index versus B-tree on (l_orderkey,l_linenumber). Index construction excluded; index maintenance during inserts included.',
            'update': 'Set l_comment on the first 100 primary-key-ordered rows. PostgreSQL and DuckDB UPDATE, ClickHouse ALTER TABLE UPDATE with mutations_sync=1.',
            'timing': 'Client wall time through acknowledged completion including PostgreSQL/DuckDB commit and ClickHouse local mutation completion. Six fresh trials, first excluded.',
            'excluded': 'Scratch copy, SQL construction, parameter flattening, index construction, client metadata lookup, validation and cleanup.',
            'caveats': 'SQL multi-row insertion versus ClickHouse native batch, layouts, durability defaults and transport affect times. PostgreSQL indexed is an additional configuration, not a fourth engine. Legacy ClickHouse mutation path only, not a comparison of all available update methods. Single query thread does not cap all background mutation/merge workers.',
            'settings': {'duckdb_threads': 1, 'clickhouse_max_threads': 1, 'clickhouse_async_insert': 0, 'postgres_parallel_workers_per_gather': 0, 'postgres_jit': 'off', 'postgres_prepare_threshold': None},
            'python': platform.python_version(), 'platform': platform.platform()}
    meta_path.write_text(json.dumps(meta, indent=2))
    ch = clickhouse_connect.get_client(host=os.getenv('CLICKHOUSE_HOST', 'localhost'), port=8123,
        username=os.getenv('CLICKHOUSE_USER', 'benchmark'), password=os.getenv('CLICKHOUSE_PASSWORD', 'benchmark_local'),
        database='benchmark', settings={'max_threads': 1}, send_receive_timeout=300)
    try:
        with psycopg.connect(host=os.getenv('PGHOST', 'localhost'), port=int(os.getenv('PGPORT', '5433')),
            dbname=os.getenv('PGDATABASE', 'benchmark'), user=os.getenv('PGUSER', 'benchmark'),
            password=os.getenv('PGPASSWORD', 'benchmark_local'), connect_timeout=10,
            autocommit=True, prepare_threshold=None) as pg, duckdb.connect(str(database)) as con:
            con.execute('SET threads = 1')
            con.execute("SET memory_limit = '1GB'")
            pg.execute('SET max_parallel_workers_per_gather = 0')
            pg.execute('SET jit = off')
            meta['versions'] = {'duckdb': duckdb.__version__, 'clickhouse': ch.query('SELECT version()').result_rows[0][0], 'postgresql': pg.execute('SELECT version()').fetchone()[0]}
            held_out = con.execute(f'SELECT * FROM lineitem ORDER BY {ORDER} LIMIT {BATCH} OFFSET 1000000').fetchall()
            if len(held_out) != BATCH:
                raise RuntimeError('Canonical source has too few held-out rows')
            with (target / f'writes_batch_index_{stamp}_raw.csv').open('w', newline='') as rf, (target / f'writes_batch_index_{stamp}_summary.csv').open('w', newline='') as sf:
                raw, summary = csv.writer(rf), csv.writer(sf)
                raw.writerow(['rows', 'operation', 'engine', 'run', 'warmup', 'affected_rows', 'seconds'])
                summary.writerow(['rows', 'operation', 'engine', 'measured_runs', 'affected_rows', 'mean_seconds', 'stdev_seconds'])
                for n in meta['sizes']:
                    base = f'scale_lineitem_{n}'
                    counts = [con.execute(f'SELECT count(*) FROM {base}').fetchone()[0], ch.query(f'SELECT count(*) FROM {base}').result_rows[0][0], pg.execute(f'SELECT count(*) FROM {base}').fetchone()[0]]
                    if counts != [n, n, n]:
                        raise RuntimeError(f'Source counts differ: {counts}')
                    selected = con.execute(f'SELECT * FROM {base} ORDER BY {ORDER} LIMIT {BATCH}').fetchall()
                    if len(selected) != BATCH:
                        raise RuntimeError('Not enough update targets')
                    for operation in ('insert_100', 'update_100'):
                        times = {engine: [] for engine in ENGINES}
                        print(f'{n:,} rows / {operation}: running six trials...', flush=True)
                        for run in range(6):
                            offset = run % len(ENGINES)
                            for engine in ENGINES[offset:] + ENGINES[:offset]:
                                scratch = f'write_trial_{stamp.lower()}_{n}_{operation}_{run}'
                                is_indexed = engine == 'PostgreSQL indexed'
                                actual_engine = 'PostgreSQL' if is_indexed else engine
                                seconds = run_one(actual_engine, con, ch, pg, base, scratch, operation, held_out, selected, pg_index=is_indexed)
                                times[engine].append(seconds)
                                raw.writerow([n, operation, engine, run + 1, run == 0, BATCH, seconds])
                            rf.flush()
                        for engine in ENGINES:
                            average, spread = mean(times[engine][1:]), stdev(times[engine][1:])
                            summary.writerow([n, operation, engine, 5, BATCH, average, spread])
                            print(f'  {engine}: {average * 1000:.3f} ms (stdev {spread * 1000:.3f})', flush=True)
                        sf.flush()
                        print('  Affected rows and total counts verified.', flush=True)
            meta['status'] = 'complete'
            print(f'Finished. Write results saved in {target}', flush=True)
    finally:
        meta_path.write_text(json.dumps(meta, indent=2))
        ch.close()


if __name__ == '__main__':
    main()
