"""Educational TPC-H Q1/Q6 comparison, including client result fetching."""
import csv
from contextlib import ExitStack
import json
import math
import os
import platform
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from statistics import mean, stdev
from time import perf_counter

import clickhouse_connect
import duckdb
import psycopg

QUERIES = {
    'Q1': """
        SELECT l_returnflag, l_linestatus,
               sum(l_quantity) AS sum_qty,
               sum(l_extendedprice) AS sum_base_price,
               sum(l_extendedprice * (1 - l_discount)) AS sum_disc_price,
               sum(l_extendedprice * (1 - l_discount) * (1 + l_tax)) AS sum_charge,
               avg(l_quantity) AS avg_qty,
               avg(l_extendedprice) AS avg_price,
               avg(l_discount) AS avg_disc,
               count(*) AS count_order
        FROM {table}
        WHERE l_shipdate <= DATE '1998-09-02'
        GROUP BY l_returnflag, l_linestatus
        ORDER BY l_returnflag, l_linestatus
    """,
    'Q6': """
        SELECT sum(l_extendedprice * l_discount) AS revenue
        FROM {table}
        WHERE l_shipdate >= DATE '1994-01-01'
          AND l_shipdate < DATE '1995-01-01'
          AND l_discount BETWEEN 0.05 AND 0.07
          AND l_quantity < 24
    """,
}


def assert_equal(left, right, label):
    if len(left) != len(right):
        raise RuntimeError(f'{label}: result row counts differ')
    for row_a, row_b in zip(left, right):
        if len(row_a) != len(row_b):
            raise RuntimeError(f'{label}: result column counts differ')
        for a, b in zip(row_a, row_b):
            if isinstance(a, (int, float, Decimal)) and isinstance(b, (int, float, Decimal)):
                # SUM/COUNT should agree exactly. AVG can use different numeric
                # representations in the two engines, so allow small rounding.
                if isinstance(a, float) or isinstance(b, float):
                    equal = math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=1e-8)
                else:
                    equal = Decimal(a) == Decimal(b)
            else:
                equal = a == b
            if not equal:
                raise RuntimeError(f'{label}: result mismatch: {a!r} versus {b!r}')


def main():
    root = Path(__file__).resolve().parents[1]
    database = root / 'data' / 'tpch_sf001.duckdb'
    if not database.is_file():
        raise SystemExit('Run scripts/load_data.py first: DuckDB data file is missing.')
    target = root / 'results'
    target.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S_%fZ')
    client = clickhouse_connect.get_client(
        host=os.getenv('CLICKHOUSE_HOST', 'localhost'), port=8123,
        username=os.getenv('CLICKHOUSE_USER', 'benchmark'),
        password=os.getenv('CLICKHOUSE_PASSWORD', 'benchmark_local'),
        database='benchmark',
    )
    settings = {'max_threads': 2, 'use_query_cache': 0}
    raw, summary = [], []
    try:
        with ExitStack() as stack:
            con = stack.enter_context(duckdb.connect(str(database), read_only=True))
            pg = stack.enter_context(psycopg.connect(
                host=os.getenv('PGHOST', 'localhost'),
                port=int(os.getenv('PGPORT', '5433')),
                dbname=os.getenv('PGDATABASE', 'benchmark'),
                user=os.getenv('PGUSER', 'benchmark'),
                password=os.getenv('PGPASSWORD', 'benchmark_local'),
                connect_timeout=10, autocommit=True, prepare_threshold=None,
            ))
            # Keep the initial PostgreSQL baseline serial: at most two workers
            # on other engines is not equivalent to identical parallelism.
            pg.execute('SET max_parallel_workers_per_gather = 0')
            pg.execute('SET jit = off')
            pg.execute('SET default_transaction_read_only = on')
            con.execute('SET threads = 2')
            counts = [con.execute('SELECT count(*) FROM lineitem').fetchone()[0],
                      client.query('SELECT count(*) FROM lineitem_sf001').result_rows[0][0]]
            counts.append(pg.execute('SELECT count(*) FROM lineitem_sf001').fetchone()[0])
            if len(set(counts)) != 1 or counts[0] == 0:
                raise RuntimeError(f'Dataset row counts do not match: {counts}')
            for name, template in QUERIES.items():
                engine_names = ('DuckDB', 'ClickHouse', 'PostgreSQL')
                results = {engine: [] for engine in engine_names}
                reference = None
                for run in range(6):
                    # Rotate engines so each occupies every position twice.
                    offset = run % len(engine_names)
                    engines = engine_names[offset:] + engine_names[:offset]
                    outputs = {}
                    for engine in engines:
                        table = 'lineitem' if engine == 'DuckDB' else 'lineitem_sf001'
                        sql = template.format(table=table)
                        start = perf_counter()
                        if engine == 'DuckDB':
                            rows = con.execute(sql).fetchall()
                        elif engine == 'ClickHouse':
                            rows = client.query(sql, settings=settings).result_rows
                        else:
                            rows = pg.execute(sql).fetchall()
                        seconds = perf_counter() - start
                        outputs[engine] = rows
                        results[engine].append(seconds)
                        raw.append([engine, name, counts[0], run + 1, run == 0, seconds])
                    assert_equal(outputs['DuckDB'], outputs['ClickHouse'], name)
                    assert_equal(outputs['DuckDB'], outputs['PostgreSQL'], name)
                    if reference is not None:
                        assert_equal(reference, outputs['DuckDB'], name + ' repeat')
                    reference = outputs['DuckDB']
                print(f'{name}: results match')
                for engine in engine_names:
                    measured = results[engine][1:]
                    avg, spread = mean(measured), stdev(measured)
                    summary.append([engine, name, counts[0], len(measured), avg, spread])
                    print(f'  {engine}: mean {avg * 1000:.3f} ms; stdev {spread * 1000:.3f} ms')
            metadata = {
                'timestamp_utc': stamp, 'duckdb_version': duckdb.__version__,
                'clickhouse_version': client.query('SELECT version()').result_rows[0][0],
                'postgresql_version': pg.execute('SELECT version()').fetchone()[0],
                'postgresql_settings': {'max_parallel_workers_per_gather': 0, 'jit': 'off', 'prepare_threshold': None},
                'postgresql_layout': 'Heap table, no secondary indexes; ANALYZE after loading',
                'python': platform.python_version(), 'platform': platform.platform(),
                'lineitem_rows': counts[0], 'duckdb_and_clickhouse_max_threads': 2, 'scale_factor': 0.01,
                'clickhouse_query_settings': settings,
                'policy': 'Six executions per engine/query; first excluded. Warm data caches allowed.',
                'measurement': 'Client wall time including execute and fetching all results.',
                'limitation': 'DuckDB embedded versus ClickHouse HTTP and PostgreSQL TCP through Docker; includes transport overhead. PostgreSQL parallel workers disabled; thread budgets are not equivalent. Small smoke workload, not a general speed ranking.',
                'queries': {name: sql.strip() for name, sql in QUERIES.items()},
            }
        for suffix, header, rows in (
            ('raw', ['engine', 'query', 'lineitem_rows', 'run', 'warmup', 'seconds'], raw),
            ('summary', ['engine', 'query', 'lineitem_rows', 'measured_runs', 'mean_seconds', 'stdev_seconds'], summary),
        ):
            path = target / f'comparison_three_{stamp}_{suffix}.csv'
            with path.open('w', newline='') as handle:
                writer = csv.writer(handle)
                writer.writerow(header)
                writer.writerows(rows)
            print(f'Saved {path}')
        (target / f'comparison_three_{stamp}_metadata.json').write_text(
            json.dumps(metadata, indent=2), encoding='utf-8'
        )
        print('Initial comparison only: client transport, Docker and engine configuration affect timings.')
    finally:
        client.close()


if __name__ == '__main__':
    main()
