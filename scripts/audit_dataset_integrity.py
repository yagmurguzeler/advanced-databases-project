"""Read-only verification of the committed TPC-H-derived benchmark inputs."""
import csv
import json
import os
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path

import clickhouse_connect
import duckdb
import psycopg
from run_scaling import row_digest, SIZES, ORDER
from compare_three import QUERIES, assert_equal

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / 'results/scaling_20261211T130700_729251Z_metadata.json'


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def batches(cursor):
    while True:
        rows = cursor.fetchmany(10000)
        if not rows:
            return
        yield from rows


def main():
    reference = json.loads(REFERENCE.read_text())
    require(reference['status'] == 'complete', 'Incomplete reference')
    require(reference['queries'] == QUERIES, 'Query definitions changed')
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S_%fZ')
    output = ROOT / 'results/methodology_audit' / ('dataset_' + stamp)
    settings = {'max_threads': 1, 'use_query_cache': 0, 'readonly': 1}
    evidence = []
    with ExitStack() as stack:
        con = stack.enter_context(duckdb.connect(str(ROOT / 'data/tpch_scaling.duckdb'), read_only=True))
        con.execute('SET threads = 1')
        con.execute("SET memory_limit = '1GB'")
        pg = stack.enter_context(psycopg.connect(host=os.getenv('PGHOST','localhost'), port=int(os.getenv('PGPORT','5433')), dbname=os.getenv('PGDATABASE','benchmark'), user=os.getenv('PGUSER','benchmark'), password=os.getenv('PGPASSWORD','benchmark_local'), autocommit=True, prepare_threshold=None, connect_timeout=10))
        pg.execute('SET default_transaction_read_only = on')
        pg.execute('SET max_parallel_workers_per_gather = 0')
        pg.execute('SET jit = off')
        ch = clickhouse_connect.get_client(host=os.getenv('CLICKHOUSE_HOST','localhost'), port=8123, username=os.getenv('CLICKHOUSE_USER','benchmark'), password=os.getenv('CLICKHOUSE_PASSWORD','benchmark_local'), database='benchmark')
        stack.callback(ch.close)
        count = con.execute('SELECT count(*) FROM lineitem').fetchone()[0]
        duplicates = con.execute('SELECT count(*) FROM (SELECT l_orderkey,l_linenumber FROM lineitem GROUP BY l_orderkey,l_linenumber HAVING count(*) > 1) AS d').fetchone()[0]
        require(count == reference['source_lineitem_rows'] == 1199969, 'Source count mismatch')
        require(duplicates == 0, 'Duplicate source keys')
        for n in SIZES:
            table = f'scale_lineitem_{n}'
            query = f'SELECT * FROM {table} ORDER BY {ORDER}'
            hashes = {'reference': reference['data_sha256'][str(n)], 'canonical': row_digest(batches(con.execute(f'SELECT * FROM lineitem ORDER BY {ORDER} LIMIT {n}'))), 'DuckDB': row_digest(batches(con.execute(query)))}
            with ch.query_row_block_stream(query, settings=settings) as stream:
                hashes['ClickHouse'] = row_digest(row for block in stream for row in block)
            with pg.transaction():
                with pg.cursor(name='audit_rows') as cursor:
                    cursor.itersize = 10000
                    cursor.execute(query)
                    hashes['PostgreSQL'] = row_digest(cursor)
            require(len(set(hashes.values())) == 1, f'{n}: checksum mismatch')
            q = f'''SELECT count(*), count(DISTINCT l_orderkey), min(l_shipdate), max(l_shipdate), sum(l_quantity), sum(l_discount), sum(CASE WHEN l_shipdate <= DATE '1998-09-02' THEN 1 ELSE 0 END), sum(CASE WHEN l_shipdate >= DATE '1994-01-01' AND l_shipdate < DATE '1995-01-01' AND l_discount BETWEEN 0.05 AND 0.07 AND l_quantity < 24 THEN 1 ELSE 0 END) FROM {table}'''
            d = con.execute(q).fetchall()
            assert_equal(d, ch.query(q, settings=settings).result_rows, f'{n}: CH distribution')
            assert_equal(d, pg.execute(q).fetchall(), f'{n}: PG distribution')
            total, orders, first, last, qty, disc, q1, q6 = d[0]
            require(total == n, 'Subset count mismatch')
            evidence.append(dict(rows=n, **{f'sha256_{k}':v for k,v in hashes.items()}, distinct_orders=orders, min_shipdate=str(first), max_shipdate=str(last), avg_quantity=float(qty/n), avg_discount=float(disc/n), q1_matches=q1, q6_matches=q6, q1_selectivity_pct=100*q1/n, q6_selectivity_pct=100*q6/n))
            print(f'{n:,}: PASS — five matching digests and three matching distributions', flush=True)
    output.mkdir(parents=True, exist_ok=False)
    with (output/'dataset_integrity.csv').open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(evidence[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(evidence)
    (output/'metadata.json').write_text(json.dumps(dict(status='complete', timestamp_utc=stamp, reference=str(REFERENCE.relative_to(ROOT)), source_rows=count, duplicate_key_groups=duplicates, sizes=list(SIZES), limitations='Live audit of existing source and subsets; does not independently regenerate TPC-H data. Ordered Python row representation matches original checksum implementation.'), indent=2)+'\n')
    print(f'ALL CHECKS PASSED. Results: {output.relative_to(ROOT)}')


if __name__ == '__main__':
    main()
