"""Benchmark analytical queries with increasing column projection widths.

Uses the existing TPC-H-derived lineitem subsets.

Queries return one aggregate row to minimize result-transfer overhead.
Increasing projection width also increases aggregation work, so this
experiment measures analytical projection performance rather than pure I/O.
"""

import argparse
import csv
import json
import os
import platform
import statistics
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter

import clickhouse_connect
import duckdb
import psycopg

from compare_three import assert_equal


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "data/tpch_scaling.duckdb"
OUTPUT = ROOT / "results/projection"

REFERENCE = ROOT / (
    "results/scaling_20261211T130700_729251Z_metadata.json"
)

SIZES = (1000, 10000, 100000, 1000000)
WIDTHS = (1, 2, 4, 8, 16)
ENGINES = ("DuckDB", "ClickHouse", "PostgreSQL")

REPETITIONS = 6

COLUMNS = [
    ("l_extendedprice", "SUM(l_extendedprice)"),
    ("l_quantity", "SUM(l_quantity)"),
    ("l_discount", "SUM(l_discount)"),
    ("l_tax", "SUM(l_tax)"),
    ("l_orderkey", "SUM(l_orderkey)"),
    ("l_partkey", "SUM(l_partkey)"),
    ("l_suppkey", "SUM(l_suppkey)"),
    ("l_linenumber", "SUM(l_linenumber)"),

    ("l_shipdate",
     "SUM(EXTRACT(YEAR FROM l_shipdate))"),

    ("l_commitdate",
     "SUM(EXTRACT(YEAR FROM l_commitdate))"),

    ("l_receiptdate",
     "SUM(EXTRACT(YEAR FROM l_receiptdate))"),

    ("l_returnflag", "SUM(LENGTH(l_returnflag))"),
    ("l_linestatus", "SUM(LENGTH(l_linestatus))"),
    ("l_shipinstruct", "SUM(LENGTH(l_shipinstruct))"),
    ("l_shipmode", "SUM(LENGTH(l_shipmode))"),
    ("l_comment", "SUM(LENGTH(l_comment))"),
]

CH_SETTINGS = {
    "max_threads": 1,
    "use_query_cache": 0,
}


def write_csv(path, rows):
    if not rows:
        raise ValueError(f"No records for {path}")

    with path.open("w", newline="") as f:
        writer = csv.DictWriter(
            f, fieldnames=list(rows[0])
        )
        writer.writeheader()
        writer.writerows(rows)


def rotate(values, offset):
    offset %= len(values)
    return values[offset:] + values[:offset]


def build_query(table, width):
    if width not in WIDTHS:
        raise ValueError(f"Unsupported width: {width}")

    expressions = ", ".join(
        f"{expression} AS a{i}"
        for i, (_, expression)
        in enumerate(COLUMNS[:width])
    )

    return f"SELECT {expressions} FROM {table}"


def execute_query(engine, query, ddb, ch, pg):
    start = perf_counter()

    if engine == "DuckDB":
        result = ddb.execute(query).fetchall()

    elif engine == "ClickHouse":
        result = ch.query(
            query,
            settings=CH_SETTINGS,
        ).result_rows

    elif engine == "PostgreSQL":
        result = pg.execute(query).fetchall()

    else:
        raise ValueError(f"Unknown engine: {engine}")

    elapsed = perf_counter() - start

    return result, elapsed


def validate_counts(table, n, ddb, ch, pg):
    query = f"SELECT count(*) FROM {table}"

    counts = {
        "DuckDB": ddb.execute(query).fetchone()[0],

        "ClickHouse": ch.query(
            query,
            settings=CH_SETTINGS,
        ).result_rows[0][0],

        "PostgreSQL": pg.execute(query).fetchone()[0],
    }

    assert all(value == n for value in counts.values()), (
        f"Unexpected row counts: {counts}"
    )

    return counts


def measure(n, ddb, ch, pg):
    table = f"scale_lineitem_{n}"

    counts = validate_counts(table, n, ddb, ch, pg)

    print(f"\n===== {n:,} ROWS =====", flush=True)
    print("Row counts:", counts, flush=True)

    raw = []
    references = {}

    queries = {
        width: build_query(table, width)
        for width in WIDTHS
    }

    for run in range(1, REPETITIONS + 1):

        projection_order = rotate(WIDTHS, run - 1)

        for position, width in enumerate(
            projection_order, start=1
        ):

            query = queries[width]

            engine_order = rotate(
                ENGINES,
                run - 1 + position - 1,
            )

            results = {}

            for engine_position, engine in enumerate(
                engine_order, start=1
            ):

                result, elapsed = execute_query(
                    engine, query, ddb, ch, pg
                )

                assert len(result) == 1
                assert len(result[0]) == width

                results[engine] = result

                raw.append({
                    "rows": n,
                    "projection": f"P{width}",
                    "columns": width,
                    "engine": engine,
                    "run": run,
                    "warmup": run == 1,
                    "projection_position": position,
                    "engine_position": engine_position,
                    "seconds": elapsed,
                })

            dresult = results["DuckDB"]

            assert_equal(
                dresult,
                results["ClickHouse"],
                f"{n}/P{width}/run{run}: ClickHouse",
            )

            assert_equal(
                dresult,
                results["PostgreSQL"],
                f"{n}/P{width}/run{run}: PostgreSQL",
            )

            if width in references:
                assert_equal(
                    dresult,
                    references[width],
                    f"{n}/P{width}/run{run}: repeat",
                )
            else:
                references[width] = dresult

        print(
            f"Run {run}/{REPETITIONS}: "
            "all projections validated",
            flush=True,
        )

    # Check that all wider queries preserve the aggregates
    # computed by the preceding narrower projection.
    for smaller, larger in zip(WIDTHS, WIDTHS[1:]):

        prefix = references[larger][0][:smaller]

        assert_equal(
            [prefix],
            references[smaller],
            f"{n}: P{smaller} vs P{larger} prefix",
        )

    validated_results = {
        f"P{width}": [
            str(value)
            for value in references[width][0]
        ]
        for width in WIDTHS
    }

    return raw, validated_results


def summarize(raw, sizes):
    summary = []

    for n in sizes:
        for width in WIDTHS:
            for engine in ENGINES:

                selected = [
                    row for row in raw
                    if row["rows"] == n
                    and row["columns"] == width
                    and row["engine"] == engine
                ]

                assert len(selected) == REPETITIONS

                assert sorted(
                    row["run"] for row in selected
                ) == list(range(1, REPETITIONS + 1))

                assert sum(
                    row["warmup"] for row in selected
                ) == 1

                times = [
                    row["seconds"]
                    for row in selected
                    if not row["warmup"]
                ]

                assert len(times) == REPETITIONS - 1
                assert all(t > 0 for t in times)

                mean = statistics.mean(times)
                sd = statistics.stdev(times)

                summary.append({
                    "rows": n,
                    "projection": f"P{width}",
                    "columns": width,
                    "engine": engine,
                    "measured_runs": len(times),
                    "mean_seconds": mean,
                    "median_seconds": statistics.median(times),
                    "std_seconds": sd,
                    "min_seconds": min(times),
                    "max_seconds": max(times),
                    "cv_pct": 100 * sd / mean,
                })

    lookup = {
        (r["rows"], r["columns"], r["engine"]): r
        for r in summary
    }

    for row in summary:
        n = row["rows"]
        width = row["columns"]
        engine = row["engine"]

        baseline = lookup[n, width, "PostgreSQL"]
        narrow = lookup[n, 1, engine]

        row["speedup_vs_postgresql"] = (
            baseline["mean_seconds"]
            / row["mean_seconds"]
        )

        row["latency_ratio_vs_p1"] = (
            row["mean_seconds"]
            / narrow["mean_seconds"]
        )

    return summary


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--rows",
        type=int,
        nargs="+",
        choices=SIZES,
        help="Optional subset of dataset sizes.",
    )

    args = parser.parse_args()

    sizes = (
        tuple(sorted(set(args.rows)))
        if args.rows else SIZES
    )

    assert SOURCE.is_file(), (
        "Run scripts/run_scaling.py first."
    )

    reference = json.loads(REFERENCE.read_text())
    assert reference["status"] == "complete"

    stamp = datetime.now(timezone.utc).strftime(
        "%Y%m%dT%H%M%S_%fZ"
    )

    output = OUTPUT / stamp
    output.mkdir(parents=True, exist_ok=False)

    metadata = {
        "status": "incomplete",
        "timestamp_utc": stamp,
        "sizes": list(sizes),
        "widths": list(WIDTHS),
        "engines": list(ENGINES),
        "repetitions": REPETITIONS,
        "warmup_run": 1,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "processor": platform.processor(),
        "reference_metadata": str(
            REFERENCE.relative_to(ROOT)
        ),
        "reference_data_sha256": {
            str(n): reference["data_sha256"][str(n)]
            for n in sizes
        },
        "queries": {
            f"P{width}": {
                "columns": [
                    name
                    for name, _ in COLUMNS[:width]
                ],
                "sql_template": build_query(
                    "scale_lineitem_{rows}", width
                ),
            }
            for width in WIDTHS
        },
        "settings": {
            "duckdb": {
                "threads": 1,
                "memory_limit": "1GB",
                "read_only": True,
            },
            "clickhouse": CH_SETTINGS,
            "postgresql": {
                "max_parallel_workers_per_gather": 0,
                "jit": "off",
                "prepare_threshold": None,
            },
        },
        "methodology": [
            "Existing validated TPC-H-derived subsets.",
            "One aggregate result row per query.",
            "Nested projections of 1, 2, 4, 8 and 16 columns.",
            "Six repetitions per configuration.",
            "First repetition excluded from summary.",
            "Projection and engine orders rotated.",
            "Client wall-clock time through result retrieval.",
            "Cross-engine correctness checked after each run.",
            "Repeat consistency and nested prefixes validated.",
        ],
        "limitations": [
            "Increasing projection width increases aggregation work.",
            "Columns differ in type, compression and distribution.",
            "Date extraction and string length add computation.",
            "Warm-cache experiment; cold-cache I/O not isolated.",
            "Embedded DuckDB versus client/server deployments.",
            "Background database tasks are not fully controlled.",
            "Previously checksum-validated tables are reused; "
            "this experiment rechecks row counts and aggregates, "
            "not complete table digests.",
        ],
    }

    meta_path = output / "metadata.json"

    def save_metadata():
        meta_path.write_text(
            json.dumps(metadata, indent=2) + "\n"
        )

    save_metadata()

    all_raw = []
    validated = {}

    ch = clickhouse_connect.get_client(
        host=os.environ.get(
            "CLICKHOUSE_HOST", "localhost"
        ),
        port=int(os.environ.get(
            "CLICKHOUSE_PORT", "8123"
        )),
        username=os.environ.get(
            "CLICKHOUSE_USER", "benchmark"
        ),
        password=os.environ.get(
            "CLICKHOUSE_PASSWORD", "benchmark_local"
        ),
        database=os.environ.get(
            "CLICKHOUSE_DATABASE", "benchmark"
        ),
    )

    try:
        with duckdb.connect(
            str(SOURCE),
            read_only=True,
        ) as ddb, psycopg.connect(
            host=os.environ.get("PGHOST", "localhost"),
            port=int(os.environ.get("PGPORT", "5433")),
            dbname=os.environ.get("PGDATABASE", "benchmark"),
            user=os.environ.get("PGUSER", "benchmark"),
            password=os.environ.get(
                "PGPASSWORD", "benchmark_local"
            ),
            autocommit=True,
            prepare_threshold=None,
        ) as pg:

            ddb.execute("SET threads = 1")
            ddb.execute("SET memory_limit = '1GB'")

            pg.execute(
                "SET max_parallel_workers_per_gather = 0"
            )

            pg.execute("SET jit = off")

            metadata["versions"] = {
                "duckdb": duckdb.__version__,
                "clickhouse": ch.query(
                    "SELECT version()"
                ).result_rows[0][0],
                "postgresql": pg.execute(
                    "SELECT version()"
                ).fetchone()[0],
            }

            save_metadata()

            for n in sizes:
                raw, results = measure(n, ddb, ch, pg)

                all_raw.extend(raw)
                validated[str(n)] = results

                write_csv(output / "raw.csv", all_raw)

                (output / "validated_results.json").write_text(
                    json.dumps(validated, indent=2) + "\n"
                )

                metadata["completed_sizes"] = [
                    int(size) for size in validated
                ]

                save_metadata()

    finally:
        ch.close()

    expected_raw = (
        len(sizes)
        * len(WIDTHS)
        * len(ENGINES)
        * REPETITIONS
    )

    assert len(all_raw) == expected_raw

    summary = summarize(all_raw, sizes)

    assert len(summary) == (
        len(sizes) * len(WIDTHS) * len(ENGINES)
    )

    write_csv(output / "summary.csv", summary)

    metadata["raw_observations"] = len(all_raw)
    metadata["summary_observations"] = len(summary)
    metadata["status"] = "complete"

    save_metadata()

    print("\n===== PROJECTION SUMMARY =====")

    for row in summary:
        print(
            f"{row['rows']:>10,} "
            f"{row['projection']:<4} "
            f"{row['engine']:<12} "
            f"mean={row['mean_seconds'] * 1000:>9.3f} ms "
            f"sd={row['std_seconds'] * 1000:>8.3f} ms "
            f"CV={row['cv_pct']:>6.2f}%"
        )

    print(f"\nResults saved to: {output}")


if __name__ == "__main__":
    main()
