"""TPC-H-derived Q1/Q6 scaling experiment; not an official TPC-H benchmark.

Place beside compare_three.py in scripts/. Existing smoke tables are untouched.
"""
import argparse
import csv
import hashlib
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
from compare_three import QUERIES, assert_equal

SIZES = (1000, 10000, 100000, 1000000)
ORDER = 'l_orderkey, l_linenumber'


def row_digest(rows):
    value = hashlib.sha256()
    for row in rows:
        value.update((repr(tuple(row)) + '\n').encode('utf-8'))
    return value.hexdigest()


def prepare_source(con, root):
    con.execute('SET threads = 1')
    con.execute("SET memory_limit = '1GB'")
    found = con.execute("SELECT count(*) FROM information_schema.tables WHERE table_name = 'lineitem'").fetchone()[0]
    if not found:
        extensions = root / '.duckdb_extensions'
        extensions.mkdir(exist_ok=True)
        con.execute('SET extension_directory = ?', [str(extensions)])
        con.execute('INSTALL tpch')
        con.execute('LOAD tpch')
        print('Generating canonical TPC-H SF 0.2 data...', flush=True)
        con.execute('BEGIN')
        try:
            con.execute('CALL dbgen(sf=0.2)')
            con.execute('COMMIT')
        except Exception:
            con.execute('ROLLBACK')
            raise
    count = con.execute('SELECT count(*) FROM lineitem').fetchone()[0]
    if count < max(SIZES):
        raise RuntimeError(f'Source needs at least one million rows; found {count}')
    return count


def create_subset(con, n):
    # Deterministic nested prefixes, not representative random samples.
    table = f'scale_lineitem_{n}'
    con.execute(f'CREATE TABLE IF NOT EXISTS {table} AS SELECT * FROM lineitem ORDER BY {ORDER} LIMIT {n}')
    count = con.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
    if count != n:
        raise RuntimeError(f'Unexpected row count in {table}: {count}')
    con.execute(f'ANALYZE {table}')
    return table


def load_targets(con, ch, pg, table):
    schema = con.execute(f'DESCRIBE {table}').fetchall()
    mapping = {'BIGINT': 'Int64', 'INTEGER': 'Int32', 'VARCHAR': 'String', 'DATE': 'Date'}
    ch_columns, pg_columns = [], []
    for name, kind, *_ in schema:
        if kind.startswith('DECIMAL('):
            ch_type = kind.replace('DECIMAL', 'Decimal')
        elif kind in mapping:
            ch_type = mapping[kind]
        else:
            raise ValueError(f'Unsupported type {kind}')
        ch_columns.append(f'`{name}` {ch_type}')
        pg_columns.append(sql.SQL('{} {}').format(sql.Identifier(name), sql.SQL(kind)))
    ch_exists = bool(ch.query(f'EXISTS TABLE {table}').result_rows[0][0])
    pg_exists = pg.execute('SELECT to_regclass(%s)', [f'public.{table}']).fetchone()[0] is not None
    if not ch_exists:
        ch.command(f'CREATE TABLE {table} (' + ', '.join(ch_columns) + f') ENGINE = MergeTree ORDER BY ({ORDER})')
        cursor = con.execute(f'SELECT * FROM {table} ORDER BY {ORDER}')
        names = [col[0] for col in cursor.description]
        while True:
            batch = cursor.fetchmany(10000)
            if not batch:
                break
            ch.insert(table, batch, column_names=names, settings={'async_insert': 0})
    if not pg_exists:
        with pg.transaction():
            pg.execute(sql.SQL('CREATE TABLE {} ({})').format(sql.Identifier(table), sql.SQL(', ').join(pg_columns)))
            cursor = con.execute(f'SELECT * FROM {table} ORDER BY {ORDER}')
            with pg.cursor() as pg_cursor:
                with pg_cursor.copy(sql.SQL('COPY {} FROM STDIN').format(sql.Identifier(table))) as copy:
                    while True:
                        batch = cursor.fetchmany(10000)
                        if not batch:
                            break
                        for row in batch:
                            copy.write_row(row)
    pg.execute(sql.SQL('ANALYZE {}').format(sql.Identifier(table)))
    # Verify every record in bounded chunks (not merely row counts).
    # Each DB uses the same primary-key ordering, numeric scale and Python types.
    source_cursor = con.execute(f'SELECT * FROM {table} ORDER BY {ORDER}')
    def source_rows():
        while True:
            batch = source_cursor.fetchmany(10000)
            if not batch:
                return
            yield from batch
    expected = row_digest(source_rows())
    with ch.query_row_block_stream(f'SELECT * FROM {table} ORDER BY {ORDER}', settings={'max_threads': 1, 'use_query_cache': 0}) as stream:
        actual_ch = row_digest(row for block in stream for row in block)
    with pg.transaction():
        with pg.cursor(name='validate_scaling') as cursor:
            cursor.itersize = 10000
            cursor.execute(sql.SQL('SELECT * FROM {} ORDER BY l_orderkey, l_linenumber').format(sql.Identifier(table)))
            actual_pg = row_digest(cursor)
    if expected != actual_ch or expected != actual_pg:
        raise RuntimeError(f'{table}: data mismatch. Existing tables were not overwritten. Stop and investigate before retrying.')
    return expected


def measure(con, ch, pg, table, n, raw_writer, summary_writer):
    engines = ('DuckDB', 'ClickHouse', 'PostgreSQL')
    for name, template in QUERIES.items():
        query = template.format(table=table)
        timings = {engine: [] for engine in engines}
        reference = None
        for run in range(6):
            offset = run % 3
            results = {}
            for engine in engines[offset:] + engines[:offset]:
                start = perf_counter()
                if engine == 'DuckDB':
                    result = con.execute(query).fetchall()
                elif engine == 'ClickHouse':
                    result = ch.query(query, settings={'max_threads': 1, 'use_query_cache': 0}).result_rows
                else:
                    result = pg.execute(query).fetchall()
                seconds = perf_counter() - start
                timings[engine].append(seconds)
                results[engine] = result
                raw_writer.writerow([n, name, engine, run + 1, run == 0, seconds])
            assert_equal(results['DuckDB'], results['ClickHouse'], name)
            assert_equal(results['DuckDB'], results['PostgreSQL'], name)
            if reference is not None:
                assert_equal(reference, results['DuckDB'], name + ' repeat')
            reference = results['DuckDB']
        print(f'{n:,} rows / {name}: results match', flush=True)
        for engine in engines:
            average, spread = mean(timings[engine][1:]), stdev(timings[engine][1:])
            summary_writer.writerow([n, name, engine, 5, average, spread])
            print(f'  {engine}: {average * 1000:.3f} ms (stdev {spread * 1000:.3f})', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rows', nargs='+', type=int, choices=SIZES, default=list(SIZES))
    args = parser.parse_args()
    sizes = sorted(set(args.rows))
    root = Path(__file__).resolve().parents[1]
    (root / 'data').mkdir(exist_ok=True)
    target = root / 'results'
    target.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S_%fZ')
    metadata_path = target / f'scaling_{stamp}_metadata.json'
    metadata = {'status': 'incomplete', 'timestamp_utc': stamp, 'sizes': sizes,
                'sampling': 'Nested first N lineitem rows ordered by l_orderkey, l_linenumber, from TPC-H SF 0.2. Adapted workload, not official TPC-H.',
                'measurement': 'Client wall time including execute and fetching all results. One warm-up excluded, five measured repetitions; warm data caches allowed.',
                'settings': {'duckdb_threads': 1, 'clickhouse_max_threads': 1, 'clickhouse_use_query_cache': 0, 'postgres_parallel_workers_per_gather': 0, 'postgres_jit': 'off', 'postgres_prepare_threshold': None},
                'layouts': 'ClickHouse MergeTree ordered by orderkey/linenumber; PostgreSQL heap without secondary indexes; DuckDB native columnar. Not identical physical designs.',
                'limitations': 'Different embedded/HTTP/TCP transport and Docker overhead remain. Validation warms caches. Run without other heavy work. No cold-cache or official TPC-H claims.',
                'python': platform.python_version(), 'platform': platform.platform(), 'queries': QUERIES,
                'data_sha256': {}}
    metadata_path.write_text(json.dumps(metadata, indent=2))
    ch = clickhouse_connect.get_client(host=os.getenv('CLICKHOUSE_HOST', 'localhost'), port=8123, username=os.getenv('CLICKHOUSE_USER', 'benchmark'), password=os.getenv('CLICKHOUSE_PASSWORD', 'benchmark_local'), database='benchmark')
    try:
        with psycopg.connect(host=os.getenv('PGHOST', 'localhost'), port=int(os.getenv('PGPORT', '5433')), dbname=os.getenv('PGDATABASE', 'benchmark'), user=os.getenv('PGUSER', 'benchmark'), password=os.getenv('PGPASSWORD', 'benchmark_local'), connect_timeout=10, autocommit=True, prepare_threshold=None) as pg:
            pg.execute('SET max_parallel_workers_per_gather = 0')
            pg.execute('SET jit = off')
            with duckdb.connect(str(root / 'data' / 'tpch_scaling.duckdb')) as con:
                metadata['source_lineitem_rows'] = prepare_source(con, root)
                metadata['versions'] = {'duckdb': duckdb.__version__, 'clickhouse': ch.query('SELECT version()').result_rows[0][0], 'postgresql': pg.execute('SELECT version()').fetchone()[0]}
                with (target / f'scaling_{stamp}_raw.csv').open('w', newline='') as raw_file, (target / f'scaling_{stamp}_summary.csv').open('w', newline='') as summary_file:
                    raw, summary = csv.writer(raw_file), csv.writer(summary_file)
                    raw.writerow(['rows', 'query', 'engine', 'run', 'warmup', 'seconds'])
                    summary.writerow(['rows', 'query', 'engine', 'measured_runs', 'mean_seconds', 'stdev_seconds'])
                    for n in sizes:
                        print(f'Preparing and verifying {n:,} rows...', flush=True)
                        table = create_subset(con, n)
                        metadata['data_sha256'][str(n)] = load_targets(con, ch, pg, table)
                        measure(con, ch, pg, table, n, raw, summary)
                        raw_file.flush()
                        summary_file.flush()
                        metadata_path.write_text(json.dumps(metadata, indent=2))
        metadata['status'] = 'complete'
        print(f'Finished. Results saved in {target}', flush=True)
    finally:
        metadata_path.write_text(json.dumps(metadata, indent=2))
        ch.close()


if __name__ == '__main__':
    main()
