"""Copy the existing canonical lineitem data into PostgreSQL atomically."""
import hashlib
import os
from pathlib import Path

import duckdb
import psycopg
from psycopg import sql


def digest(rows):
    value = hashlib.sha256()
    for row in rows:
        value.update((repr(tuple(row)) + '\n').encode('utf-8'))
    return value.hexdigest()


def main():
    root = Path(__file__).resolve().parents[1]
    database = root / 'data' / 'tpch_sf001.duckdb'
    if not database.is_file():
        raise SystemExit('DuckDB file missing. Run scripts/load_data.py first.')
    with duckdb.connect(str(database), read_only=True) as source:
        schema = source.execute('DESCRIBE lineitem').fetchall()
        allowed = {'BIGINT', 'INTEGER', 'VARCHAR', 'DATE'}
        columns = []
        for name, kind, *_ in schema:
            if kind not in allowed and not kind.startswith('DECIMAL('):
                raise ValueError(f'Unsupported column type: {kind}')
            columns.append(sql.SQL('{} {}').format(sql.Identifier(name), sql.SQL(kind)))
        with psycopg.connect(
            host=os.getenv('PGHOST', 'localhost'),
            port=int(os.getenv('PGPORT', '5433')),
            dbname=os.getenv('PGDATABASE', 'benchmark'),
            user=os.getenv('PGUSER', 'benchmark'),
            password=os.getenv('PGPASSWORD', 'benchmark_local'),
            connect_timeout=10,
        ) as target:
            # Table creation and loading share a transaction. Failure rolls back
            # both; an existing table is never overwritten or loaded twice.
            with target.cursor() as cursor:
                cursor.execute(sql.SQL('CREATE TABLE lineitem_sf001 ({})').format(
                    sql.SQL(', ').join(columns)
                ))
                source.execute('SELECT * FROM lineitem ORDER BY l_orderkey, l_linenumber')
                inserted = 0
                with cursor.copy('COPY lineitem_sf001 FROM STDIN') as copy:
                    while True:
                        batch = source.fetchmany(10000)
                        if not batch:
                            break
                        for row in batch:
                            copy.write_row(row)
                        inserted += len(batch)
                        print(f'Copied {inserted} rows')
                cursor.execute('ANALYZE lineitem_sf001')
                expected = source.execute(
                    'SELECT * FROM lineitem ORDER BY l_orderkey, l_linenumber'
                ).fetchall()
                cursor.execute('SELECT * FROM lineitem_sf001 ORDER BY l_orderkey, l_linenumber')
                actual = cursor.fetchall()
                if len(expected) != len(actual) or digest(expected) != digest(actual):
                    raise RuntimeError('Data mismatch: PostgreSQL load will be rolled back')
                cursor.execute('SELECT version()')
                version = cursor.fetchone()[0]
            # Commit happens on successful exit from the connection context.
        print(f'OK: {inserted} identical lineitem rows in DuckDB and PostgreSQL')
        print(f'PostgreSQL: {version}')
        print('Table: public.lineitem_sf001; load committed.')
        print('Initial baseline: heap table, no secondary indexes; ANALYZE completed.')


if __name__ == '__main__':
    main()
