"""TPC-H-derived Q3 relational scaling experiment.

Preserves the original lineitem subsets and derives
referentially consistent orders and customer subsets.
Not an official TPC-H benchmark.
"""

import argparse
import csv
import json
import os
import platform
import uuid

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from statistics import mean, median, stdev
from time import perf_counter

import clickhouse_connect
import duckdb
import psycopg

from run_scaling import SIZES, row_digest


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "data/tpch_scaling.duckdb"

ENGINES = ("DuckDB", "ClickHouse", "PostgreSQL")

KEYS = {
    "customer": "c_custkey",
    "orders": "o_orderkey",
    "lineitem": "l_orderkey, l_linenumber",
}

EXPECTED_COUNTS = {
    1000: (255, 252),
    10000: (2516, 2371),
    100000: (24896, 13705),
    1000000: (249987, 19996),
}

EXPECTED_OUTPUT_ROWS = {
    1000: 2,
    10000: 10,
    100000: 10,
    1000000: 10,
}

CH_SETTINGS = {
    "max_threads": 1,
    "use_query_cache": 0,
    "use_uncompressed_cache": 0,
}


def build_q3(customer, orders, lineitem):
    return f"""
        SELECT
            l.l_orderkey,
            SUM(
                l.l_extendedprice * (1 - l.l_discount)
            ) AS revenue,
            o.o_orderdate,
            o.o_shippriority
        FROM {customer} c
        JOIN {orders} o
            ON c.c_custkey = o.o_custkey
        JOIN {lineitem} l
            ON o.o_orderkey = l.l_orderkey
        WHERE c.c_mktsegment = 'BUILDING'
          AND o.o_orderdate < DATE '1995-03-15'
          AND l.l_shipdate > DATE '1995-03-15'
        GROUP BY
            l.l_orderkey,
            o.o_orderdate,
            o.o_shippriority
        ORDER BY
            revenue DESC,
            o.o_orderdate,
            l.l_orderkey
        LIMIT 10
    """


def validate_q3(rows, expected, n, label):
    rows = [tuple(row) for row in rows]
    expected = [tuple(row) for row in expected]

    if len(rows) != EXPECTED_OUTPUT_ROWS[n]:
        raise AssertionError(
            f"{label}: unexpected result count"
        )

    if not all(
        isinstance(row[1], Decimal) for row in rows
    ):
        raise AssertionError(
            f"{label}: revenue is not exact decimal"
        )

    if rows != expected:
        raise AssertionError(
            f"{label}: Q3 results differ\n"
            f"Expected: {expected}\n"
            f"Actual: {rows}"
        )

    if len({row[0] for row in rows}) != len(rows):
        raise AssertionError(
            f"{label}: duplicate output keys"
        )

    if rows != sorted(
        rows,
        key=lambda row: (-row[1], row[2], row[0])
    ):
        raise AssertionError(
            f"{label}: incorrect result ordering"
        )


def write_json(path, value):
    path.write_text(
        json.dumps(value, indent=2, default=str) + "\n"
    )


def write_csv(path, rows):
    if not rows:
        raise ValueError(f"No records for {path}")

    with path.open("w", newline="") as file:
        writer = csv.DictWriter(
            file,
            fieldnames=list(rows[0]),
            lineterminator="\n",
        )
        writer.writeheader()
        writer.writerows(rows)


def cursor_rows(cursor, batch_size=10000):
    while True:
        batch = cursor.fetchmany(batch_size)

        if not batch:
            break

        yield from batch


def source_queries(n):
    lineitem = f"scale_lineitem_{n}"

    orders = f"""
        SELECT o.*
        FROM orders o
        WHERE o.o_orderkey IN (
            SELECT DISTINCT l_orderkey
            FROM {lineitem}
        )
    """

    customers = f"""
        SELECT c.*
        FROM customer c
        WHERE c.c_custkey IN (
            SELECT DISTINCT o_custkey
            FROM ({orders}) selected_orders
        )
    """

    return {
        "customer": customers,
        "orders": orders,
        "lineitem": f"SELECT * FROM {lineitem}",
    }


def connect_clickhouse():
    return clickhouse_connect.get_client(
        host=os.getenv("CLICKHOUSE_HOST", "localhost"),
        port=8123,
        username=os.getenv("CLICKHOUSE_USER", "benchmark"),
        password=os.getenv(
            "CLICKHOUSE_PASSWORD", "benchmark_local"
        ),
        database="benchmark",
    )


def connect_postgresql():
    pg = psycopg.connect(
        host=os.getenv("PGHOST", "localhost"),
        port=int(os.getenv("PGPORT", "5433")),
        dbname=os.getenv("PGDATABASE", "benchmark"),
        user=os.getenv("PGUSER", "benchmark"),
        password=os.getenv(
            "PGPASSWORD", "benchmark_local"
        ),
        connect_timeout=10,
        autocommit=True,
        prepare_threshold=None,
    )

    pg.execute("SET max_parallel_workers_per_gather = 0")
    pg.execute("SET jit = off")

    return pg


def clickhouse_type(kind):
    mapping = {
        "BIGINT": "Int64",
        "INTEGER": "Int32",
        "VARCHAR": "String",
        "DATE": "Date",
    }

    if kind.startswith("DECIMAL("):
        return kind.replace("DECIMAL", "Decimal")

    if kind not in mapping:
        raise ValueError(f"Unsupported data type: {kind}")

    return mapping[kind]


def make_table_names():
    prefix = f"adb_join_{uuid.uuid4().hex[:16]}"

    return {
        table: f"{prefix}_{table}"
        for table in KEYS
    }


def get_schema(con, table):
    return [
        (name, kind)
        for name, kind, *_ in con.execute(
            f"DESCRIBE {table}"
        ).fetchall()
    ]


def configure_duckdb(con):
    con.execute("SET threads = 1")
    con.execute("SET memory_limit = '1GB'")


def create_duckdb_tables(con, n, names):
    con.execute(
        f"""
        CREATE TABLE {names['lineitem']} AS
        SELECT *
        FROM canonical.main.scale_lineitem_{n}
        ORDER BY l_orderkey, l_linenumber
        """
    )

    con.execute(
        f"""
        CREATE TABLE {names['orders']} AS
        SELECT o.*
        FROM canonical.main.orders o
        WHERE o.o_orderkey IN (
            SELECT DISTINCT l_orderkey
            FROM {names['lineitem']}
        )
        ORDER BY o_orderkey
        """
    )

    con.execute(
        f"""
        CREATE TABLE {names['customer']} AS
        SELECT c.*
        FROM canonical.main.customer c
        WHERE c.c_custkey IN (
            SELECT DISTINCT o_custkey
            FROM {names['orders']}
        )
        ORDER BY c_custkey
        """
    )

    for table in names.values():
        con.execute(f"ANALYZE {table}")

    con.execute("CHECKPOINT")


def expected_table_counts(n):
    orders, customers = EXPECTED_COUNTS[n]

    return {
        "customer": customers,
        "orders": orders,
        "lineitem": n,
    }


def validate_duckdb_tables(con, n, names):
    expected = expected_table_counts(n)

    for logical, table in names.items():
        count = con.execute(
            f"SELECT COUNT(*) FROM {table}"
        ).fetchone()[0]

        assert count == expected[logical], (
            logical, count, expected[logical]
        )

    joined = con.execute(
        f"""
        SELECT COUNT(*)
        FROM {names['lineitem']} l
        JOIN {names['orders']} o
            ON l.l_orderkey = o.o_orderkey
        JOIN {names['customer']} c
            ON o.o_custkey = c.c_custkey
        """
    ).fetchone()[0]

    assert joined == n

    return expected


def load_clickhouse_table(
    con, ch, table, logical, created
):
    schema = get_schema(con, table)

    columns = ", ".join(
        f"`{name}` {clickhouse_type(kind)}"
        for name, kind in schema
    )

    ddl = (
        f"CREATE TABLE {table} ({columns}) "
        f"ENGINE = MergeTree "
        f"ORDER BY ({KEYS[logical]}) "
        f"SETTINGS index_granularity = 8192"
    )

    ch.command(ddl)
    created.append(table)

    cursor = con.execute(
        f"SELECT * FROM {table} "
        f"ORDER BY {KEYS[logical]}"
    )

    column_names = [name for name, _ in schema]

    while True:
        batch = cursor.fetchmany(10000)

        if not batch:
            break

        ch.insert(
            table,
            batch,
            column_names=column_names,
            settings={"async_insert": 0},
        )

    return ddl


def load_postgresql_table(
    con, pg, table, logical, created
):
    from psycopg import sql

    schema = get_schema(con, table)

    columns = sql.SQL(", ").join(
        sql.SQL("{} {}").format(
            sql.Identifier(name),
            sql.SQL(kind),
        )
        for name, kind in schema
    )

    ddl = sql.SQL(
        "CREATE TABLE {} ({})"
    ).format(
        sql.Identifier(table),
        columns,
    )

    with pg.transaction():
        pg.execute(ddl)

        cursor = con.execute(
            f"SELECT * FROM {table} "
            f"ORDER BY {KEYS[logical]}"
        )

        with pg.cursor() as pg_cursor:
            statement = sql.SQL(
                "COPY {} FROM STDIN"
            ).format(sql.Identifier(table))

            with pg_cursor.copy(statement) as copy:
                for row in cursor_rows(cursor):
                    copy.write_row(row)

    created.append(table)

    pg.execute(
        sql.SQL("ANALYZE {}").format(
            sql.Identifier(table)
        )
    )

    return ddl.as_string(pg)


def validate_loaded_table(
    con, ch, pg, table, logical, expected_count
):
    query = (
        f"SELECT * FROM {table} "
        f"ORDER BY {KEYS[logical]}"
    )

    counts = {
        "DuckDB": con.execute(
            f"SELECT COUNT(*) FROM {table}"
        ).fetchone()[0],

        "ClickHouse": ch.query(
            f"SELECT COUNT(*) FROM {table}",
            settings=CH_SETTINGS,
        ).result_rows[0][0],

        "PostgreSQL": pg.execute(
            f"SELECT COUNT(*) FROM {table}"
        ).fetchone()[0],
    }

    assert all(
        count == expected_count
        for count in counts.values()
    ), counts

    duckdb_hash = row_digest(
        cursor_rows(con.execute(query))
    )

    with ch.query_row_block_stream(
        query,
        settings=CH_SETTINGS,
    ) as stream:
        clickhouse_hash = row_digest(
            row
            for block in stream
            for row in block
        )

    with pg.transaction():
        with pg.cursor(name="validate_join") as cursor:
            cursor.itersize = 10000
            cursor.execute(query)
            postgresql_hash = row_digest(cursor)

    assert (
        duckdb_hash
        == clickhouse_hash
        == postgresql_hash
    ), f"{logical}: cross-engine digest mismatch"

    return {
        "table": logical,
        "expected_rows": expected_count,
        "duckdb_rows": counts["DuckDB"],
        "clickhouse_rows": counts["ClickHouse"],
        "postgresql_rows": counts["PostgreSQL"],
        "duckdb_sha256": duckdb_hash,
        "clickhouse_sha256": clickhouse_hash,
        "postgresql_sha256": postgresql_hash,
        "validation": "PASS",
    }


def execute_q3(con, ch, pg, engine, query):
    if engine == "DuckDB":
        return con.execute(query).fetchall()

    if engine == "ClickHouse":
        return ch.query(
            query,
            settings=CH_SETTINGS,
        ).result_rows

    if engine == "PostgreSQL":
        return pg.execute(query).fetchall()

    raise ValueError(f"Unknown engine: {engine}")


def measure_q3(con, ch, pg, n, query, expected):
    raw = []
    summary = []

    timings = {
        engine: [] for engine in ENGINES
    }

    for run in range(6):
        offset = run % len(ENGINES)

        execution_order = (
            ENGINES[offset:] + ENGINES[:offset]
        )

        for position, engine in enumerate(
            execution_order, start=1
        ):
            start = perf_counter()

            rows = execute_q3(
                con, ch, pg, engine, query
            )

            seconds = perf_counter() - start

            validate_q3(
                rows,
                expected,
                n,
                f"{engine}/{n}/run {run + 1}",
            )

            assert seconds > 0

            timings[engine].append(seconds)

            raw.append({
                "rows": n,
                "query": "Q3",
                "engine": engine,
                "run": run + 1,
                "execution_position": position,
                "warmup": run == 0,
                "seconds": seconds,
                "result_rows": len(rows),
                "validation": "PASS",
            })

    for engine in ENGINES:
        measured = timings[engine][1:]

        assert len(measured) == 5

        average = mean(measured)
        spread = stdev(measured)

        summary.append({
            "rows": n,
            "query": "Q3",
            "engine": engine,
            "measured_runs": len(measured),
            "mean_seconds": average,
            "median_seconds": median(measured),
            "stdev_seconds": spread,
            "min_seconds": min(measured),
            "max_seconds": max(measured),
            "cv_pct": 100 * spread / average,
        })

        print(
            f"  {engine}: "
            f"{average * 1000:.3f} ms "
            f"(SD {spread * 1000:.3f} ms, "
            f"CV {100 * spread / average:.2f}%)",
            flush=True,
        )

    return raw, summary


def canonical_reference(source, n, original_hashes):
    queries = source_queries(n)
    expected_counts = expected_table_counts(n)

    hashes = {}

    for logical, query in queries.items():
        count = source.execute(
            f"SELECT COUNT(*) FROM ({query}) src"
        ).fetchone()[0]

        assert count == expected_counts[logical]

        ordered = (
            f"SELECT * FROM ({query}) src "
            f"ORDER BY {KEYS[logical]}"
        )

        hashes[logical] = row_digest(
            cursor_rows(source.execute(ordered))
        )

    assert (
        hashes["lineitem"] == original_hashes[str(n)]
    ), "Original lineitem digest mismatch"

    expected = source.execute(
        build_q3(
            "customer",
            "orders",
            f"scale_lineitem_{n}",
        )
    ).fetchall()

    validate_q3(
        expected, expected, n, "Canonical reference"
    )

    return hashes, expected


def validate_materialized_hashes(
    con, names, canonical_hashes
):
    for logical, table in names.items():
        query = (
            f"SELECT * FROM {table} "
            f"ORDER BY {KEYS[logical]}"
        )

        actual = row_digest(
            cursor_rows(con.execute(query))
        )

        assert actual == canonical_hashes[logical], (
            f"{logical}: materialized digest mismatch"
        )

        print(
            f"  {logical}: canonical digest PASS",
            flush=True,
        )


def cleanup_tables(ch, pg, created_ch, created_pg):
    from psycopg import sql

    errors = []

    for table in reversed(created_ch):
        try:
            ch.command(
                f"DROP TABLE IF EXISTS {table} SYNC"
            )
        except Exception as exc:
            errors.append(
                f"ClickHouse {table}: {exc}"
            )

    for table in reversed(created_pg):
        try:
            pg.execute(
                sql.SQL(
                    "DROP TABLE IF EXISTS {}"
                ).format(sql.Identifier(table))
            )
        except Exception as exc:
            errors.append(
                f"PostgreSQL {table}: {exc}"
            )

    if errors:
        raise RuntimeError(
            "Cleanup failed:\n" + "\n".join(errors)
        )

    print("  Experimental table cleanup: PASS")


def benchmark_scale(
    source, ch, pg, n, original_hashes, work_dir
):
    names = make_table_names()

    created_ch = []
    created_pg = []

    integrity = []
    schemas = {}

    print(
        f"\n===== {n:,} LINEITEMS =====",
        flush=True,
    )

    canonical_hashes, expected = canonical_reference(
        source, n, original_hashes
    )

    db_path = work_dir / f"joins_{n}.duckdb"

    try:
        with duckdb.connect(str(db_path)) as con:
            configure_duckdb(con)

            source_path = str(SOURCE).replace(
                "'", "''"
            )

            con.execute(
                f"ATTACH '{source_path}' "
                "AS canonical (READ_ONLY)"
            )

            print("Creating DuckDB relational tables...")

            create_duckdb_tables(con, n, names)

            con.execute("DETACH canonical")

            counts = validate_duckdb_tables(
                con, n, names
            )

            validate_materialized_hashes(
                con, names, canonical_hashes
            )

            for logical, table in names.items():
                print(
                    f"Loading {logical}: "
                    f"{counts[logical]:,} rows",
                    flush=True,
                )

                ch_ddl = load_clickhouse_table(
                    con, ch, table, logical, created_ch
                )

                pg_ddl = load_postgresql_table(
                    con, pg, table, logical, created_pg
                )

                schemas[logical] = {
                    "physical_table": table,
                    "duckdb": get_schema(con, table),
                    "clickhouse_ddl": ch_ddl,
                    "postgresql_ddl": pg_ddl,
                }

                record = validate_loaded_table(
                    con, ch, pg, table,
                    logical, counts[logical],
                )

                assert (
                    record["duckdb_sha256"]
                    == canonical_hashes[logical]
                )

                integrity.append({
                    "rows": n,
                    **record,
                    "canonical_sha256":
                        canonical_hashes[logical],
                })

                print(
                    f"  {logical}: "
                    "cross-engine integrity PASS",
                    flush=True,
                )

            query = build_q3(
                names["customer"],
                names["orders"],
                names["lineitem"],
            )

            print("Measuring Q3...", flush=True)

            raw, summary = measure_q3(
                con, ch, pg, n, query, expected
            )

            return {
                "raw": raw,
                "summary": summary,
                "integrity": integrity,
                "schemas": schemas,
                "reference": expected,
                "query": query,
                "cardinalities": {
                    "rows": n,
                    "customer_rows": counts["customer"],
                    "orders_rows": counts["orders"],
                    "lineitem_rows": counts["lineitem"],
                    "total_rows": sum(counts.values()),
                },
            }

    finally:
        cleanup_tables(
            ch, pg, created_ch, created_pg
        )


def main():
    from tempfile import TemporaryDirectory

    parser = argparse.ArgumentParser(
        description=__doc__
    )

    parser.add_argument(
        "--rows",
        nargs="+",
        type=int,
        choices=SIZES,
        default=list(SIZES),
    )

    args = parser.parse_args()
    sizes = sorted(set(args.rows))

    stamp = datetime.now(timezone.utc).strftime(
        "%Y%m%dT%H%M%S_%fZ"
    )

    output = ROOT / "results" / "joins" / stamp
    output.mkdir(parents=True, exist_ok=False)

    reference_path = (
        ROOT / "results"
        / "scaling_20261211T130700_729251Z_metadata.json"
    )

    metadata = {
        "status": "incomplete",
        "timestamp_utc": stamp,
        "sizes": sizes,
        "completed_sizes": [],
        "query": "Adapted TPC-H Q3",
        "official_tpch_benchmark": False,
        "source": str(SOURCE.relative_to(ROOT)),
        "reference_metadata": str(
            reference_path.relative_to(ROOT)
        ),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "sampling": (
            "Original deterministic lineitem prefixes; "
            "orders and customers restricted to "
            "referenced keys."
        ),
        "layouts": {
            "DuckDB": "Disk-backed sorted CTAS tables",
            "ClickHouse": {
                "engine": "MergeTree",
                "sorting_keys": KEYS,
                "index_granularity": 8192,
            },
            "PostgreSQL": "Heap without indexes",
        },
        "settings": {
            "duckdb_threads": 1,
            "duckdb_memory_limit": "1GB",
            "clickhouse": CH_SETTINGS,
            "postgresql_parallel_workers": 0,
            "postgresql_jit": "off",
            "postgresql_prepare_threshold": None,
        },
        "measurement": {
            "repetitions": 6,
            "warmup_runs": 1,
            "measured_runs": 5,
            "timer": "perf_counter",
            "engine_order": "Rotated each repetition",
            "includes": "Query execution and result retrieval",
            "excludes": (
                "Loading, validation, cleanup and "
                "execution-plan instrumentation"
            ),
        },
        "validation": (
            "Full ordered SHA-256 digests, row counts "
            "and exact decimal Q3 result equality."
        ),
        "limitations": [
            "Not an official TPC-H benchmark.",
            "Lineitem prefixes are not random samples.",
            "Boundary orders may be partially represented.",
            "Warm data caches are permitted.",
            "Different client transports and deployments.",
            "Memory budgets are not equivalent.",
            "ClickHouse background merges may occur.",
            "Five measured repetitions are descriptive.",
            "PostgreSQL analytical baseline is unindexed.",
        ],
    }

    metadata_path = output / "metadata.json"
    write_json(metadata_path, metadata)

    raw = []
    summary = []
    integrity = []
    cardinalities = []
    schemas = {}
    references = {}
    queries = []

    ch = None

    try:
        original = json.loads(
            reference_path.read_text()
        )

        original_hashes = original["data_sha256"]

        metadata["original_lineitem_sha256"] = {
            str(n): original_hashes[str(n)]
            for n in sizes
        }

        ch = connect_clickhouse()

        with connect_postgresql() as pg:
            with duckdb.connect(
                str(SOURCE), read_only=True
            ) as source:

                configure_duckdb(source)

                metadata["versions"] = {
                    "DuckDB": duckdb.__version__,
                    "ClickHouse": ch.query(
                        "SELECT version()"
                    ).result_rows[0][0],
                    "PostgreSQL": pg.execute(
                        "SELECT version()"
                    ).fetchone()[0],
                }

                write_json(metadata_path, metadata)

                with TemporaryDirectory(
                    prefix="adb_joins_",
                    dir=str(ROOT / "data"),
                ) as temp:

                    for n in sizes:
                        result = benchmark_scale(
                            source,
                            ch,
                            pg,
                            n,
                            original_hashes,
                            Path(temp),
                        )

                        raw.extend(result["raw"])
                        summary.extend(result["summary"])
                        integrity.extend(result["integrity"])

                        cardinalities.append(
                            result["cardinalities"]
                        )

                        schemas[str(n)] = result["schemas"]
                        references[str(n)] = result["reference"]

                        queries.append(
                            f"-- {n:,} lineitems\n"
                            + result["query"].strip()
                            + ";\n"
                        )

                        write_csv(output / "raw.csv", raw)

                        write_csv(
                            output / "summary.csv",
                            summary,
                        )

                        write_csv(
                            output / "dataset_integrity.csv",
                            integrity,
                        )

                        write_csv(
                            output / "dataset_cardinalities.csv",
                            cardinalities,
                        )

                        write_json(
                            output / "schemas.json",
                            schemas,
                        )

                        write_json(
                            output / "validated_results.json",
                            references,
                        )

                        (output / "queries.sql").write_text(
                            "\n".join(queries)
                        )

                        metadata["completed_sizes"].append(n)
                        write_json(metadata_path, metadata)

        assert len(raw) == len(sizes) * 3 * 6
        assert len(summary) == len(sizes) * 3
        assert len(integrity) == len(sizes) * 3

        metadata["total_executions"] = len(raw)

        metadata["warmup_executions"] = sum(
            row["warmup"] for row in raw
        )

        metadata["measured_executions"] = sum(
            not row["warmup"] for row in raw
        )

        metadata["status"] = "complete"

    except BaseException as exc:
        metadata["status"] = "incomplete"
        metadata["error"] = repr(exc)
        raise

    finally:
        try:
            if ch is not None:
                ch.close()
        finally:
            write_json(metadata_path, metadata)

    print("\nALL JOIN BENCHMARK CHECKS PASSED.")
    print(f"Results saved in: {output}")


if __name__ == "__main__":
    main()
