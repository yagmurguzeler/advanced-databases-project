"""Persist small TPC-H data and copy lineitem to ClickHouse for Q1/Q6."""
import hashlib
import os
from pathlib import Path

import clickhouse_connect
import duckdb


def digest(rows):
    value = hashlib.sha256()
    for row in rows:
        value.update((repr(tuple(row)) + '\n').encode('utf-8'))
    return value.hexdigest()


def main():
    root = Path(__file__).resolve().parents[1]
    data = root / 'data'
    data.mkdir(exist_ok=True)
    extensions = root / '.duckdb_extensions'
    extensions.mkdir(exist_ok=True)
    client = clickhouse_connect.get_client(
        host=os.getenv('CLICKHOUSE_HOST', 'localhost'), port=8123,
        username=os.getenv('CLICKHOUSE_USER', 'benchmark'),
        password=os.getenv('CLICKHOUSE_PASSWORD', 'benchmark_local'),
        database='benchmark',
    )
    try:
        with duckdb.connect(str(data / 'tpch_sf001.duckdb')) as con:
            con.execute('SET threads = 2')
            exists = con.execute(
                "SELECT count(*) FROM information_schema.tables "
                "WHERE table_schema = 'main' AND table_name = 'lineitem'"
            ).fetchone()[0]
            if not exists:
                con.execute('SET extension_directory = ?', [str(extensions)])
                con.execute('INSTALL tpch')
                con.execute('LOAD tpch')
                con.execute('BEGIN')
                try:
                    con.execute('CALL dbgen(sf=0.01)')
                    con.execute('COMMIT')
                except Exception:
                    con.execute('ROLLBACK')
                    raise
            schema = con.execute('DESCRIBE lineitem').fetchall()
            mapping = {'BIGINT': 'Int64', 'INTEGER': 'Int32',
                       'VARCHAR': 'String', 'DATE': 'Date'}
            columns = []
            for name, kind, *_ in schema:
                if kind.startswith('DECIMAL('):
                    ch_type = kind.replace('DECIMAL', 'Decimal')
                elif kind in mapping:
                    ch_type = mapping[kind]
                else:
                    raise ValueError(f'Unsupported type: {kind}')
                columns.append(f'`{name}` {ch_type}')
            # CREATE without IF NOT EXISTS deliberately prevents duplicate loads.
            # Existing tables are never dropped or overwritten by this script.
            client.command(
                'CREATE TABLE lineitem_sf001 (' + ', '.join(columns) + ') '
                'ENGINE = MergeTree ORDER BY (l_orderkey, l_linenumber)'
            )
            cursor = con.execute('SELECT * FROM lineitem ORDER BY l_orderkey, l_linenumber')
            names = [item[0] for item in cursor.description]
            inserted = 0
            while True:
                batch = cursor.fetchmany(10000)
                if not batch:
                    break
                client.insert('lineitem_sf001', batch, column_names=names,
                              settings={'async_insert': 0})
                inserted += len(batch)
                print(f'Inserted {inserted} rows')
            expected_rows = con.execute(
                'SELECT * FROM lineitem ORDER BY l_orderkey, l_linenumber'
            ).fetchall()
            actual_rows = client.query(
                'SELECT * FROM lineitem_sf001 ORDER BY l_orderkey, l_linenumber',
                settings={'max_threads': 2, 'use_query_cache': 0},
            ).result_rows
            if len(expected_rows) != len(actual_rows) or digest(expected_rows) != digest(actual_rows):
                raise RuntimeError('Data validation failed; do not benchmark yet')
            print(f'OK: {inserted} identical lineitem rows in both databases')
            print(f'DuckDB file: {data / "tpch_sf001.duckdb"}')
            print('ClickHouse table: benchmark.lineitem_sf001')
            print('Only lineitem has been transferred; other tables are pending.')
    finally:
        client.close()


if __name__ == '__main__':
    main()
