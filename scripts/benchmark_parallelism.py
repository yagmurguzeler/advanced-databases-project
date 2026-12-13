"""Controlled analytical query parallelism experiments.

Compare configured parallelism across DuckDB, ClickHouse
and PostgreSQL using identical relational datasets.

Configured parallelism does not imply identical actual
worker utilization or hardware resource allocation.
"""

import argparse
import hashlib
import itertools
import json
import math
import os
import platform
import tempfile
import time
import uuid

from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean, median, stdev
from time import perf_counter

import duckdb

from benchmark_joins import (
    ROOT,
    SOURCE,
    ENGINES,
    KEYS,
    CH_SETTINGS,
    build_q3,
    validate_q3,
    write_json,
    write_csv,
    connect_clickhouse,
    connect_postgresql,
    make_table_names,
    get_schema,
    configure_duckdb,
    create_duckdb_tables,
    validate_duckdb_tables,
    load_clickhouse_table,
    load_postgresql_table,
    validate_loaded_table,
    canonical_reference,
    validate_materialized_hashes,
    cleanup_tables,
)

from compare_three import (
    QUERIES,
    assert_equal,
)

from benchmark_clickhouse_sorting import parts


SIZES = (100000, 1000000)

PARALLELISM = (1, 2, 4, 8)

WORKLOADS = ("Q1", "Q6", "Q3")

REPEATS = 6

ORIGINAL_REFERENCE = (
    ROOT / "results"
    / "scaling_20261211T130700_729251Z_metadata.json"
)

JOIN_REFERENCE = (
    ROOT / "results" / "joins"
    / "20261213T000000_780600Z"
)

OUTPUT_ROOT = (
    ROOT / "results" / "parallelism"
)


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()



def build_queries(names):
    """Reuse the original analytical SQL definitions."""

    return {
        "Q1": QUERIES["Q1"].format(
            table=names["lineitem"]
        ),
        "Q6": QUERIES["Q6"].format(
            table=names["lineitem"]
        ),
        "Q3": build_q3(
            names["customer"],
            names["orders"],
            names["lineitem"],
        ),
    }


def clickhouse_settings(p):
    """Preserve existing settings except max_threads."""

    assert p in PARALLELISM

    return {
        **CH_SETTINGS,
        "max_threads": p,
    }


def configure_parallelism(con, pg, engine, p):
    """Apply session-level settings outside the timer."""

    assert engine in ENGINES
    assert p in PARALLELISM

    if engine == "DuckDB":

        con.execute(f"SET threads = {p}")

        actual = con.execute(
            "SELECT current_setting('threads')"
        ).fetchone()[0]

        assert int(actual) == p

    elif engine == "PostgreSQL":

        workers = p - 1

        pg.execute(
            f"SET max_parallel_workers_per_gather = {workers}"
        )

        actual = pg.execute(
            "SHOW max_parallel_workers_per_gather"
        ).fetchone()[0]

        assert int(actual) == workers

    elif engine == "ClickHouse":

        # ClickHouse settings are applied per query.
        assert clickhouse_settings(p)["max_threads"] == p


def execute_query(con, ch, pg, engine, query, p):
    """Execute a query and retrieve its complete result."""

    if engine == "DuckDB":
        return con.execute(query).fetchall()

    if engine == "ClickHouse":
        return ch.query(
            query,
            settings=clickhouse_settings(p),
        ).result_rows

    if engine == "PostgreSQL":
        return pg.execute(query).fetchall()

    raise ValueError(f"Unknown engine: {engine}")


def validate_result(rows, expected, workload, n, label):
    """Apply the existing workload-specific validation."""

    assert workload in WORKLOADS

    if workload == "Q3":

        validate_q3(
            rows,
            expected,
            n,
            label,
        )

    else:

        assert_equal(
            expected,
            rows,
            label,
        )


PARALLELISM_ORDERS = (
    (1, 2, 8, 4),
    (2, 4, 1, 8),
    (4, 8, 2, 1),
    (8, 1, 4, 2),
    (4, 8, 2, 1),
    (8, 1, 4, 2),
)


def execution_schedule(n, workload):
    """Deterministic counterbalanced configuration order."""

    assert n in SIZES
    assert workload in WORKLOADS

    shift = (
        SIZES.index(n)
        + WORKLOADS.index(workload)
    ) % len(PARALLELISM)

    mapping = {
        p: PARALLELISM[
            (i + shift) % len(PARALLELISM)
        ]
        for i, p in enumerate(PARALLELISM)
    }

    schedule = []

    for run, order in enumerate(
        PARALLELISM_ORDERS, start=1
    ):

        for p_position, original_p in enumerate(
            order, start=1
        ):

            p = mapping[original_p]

            offset = (
                run - 1
                + PARALLELISM.index(p)
                + shift
            ) % len(ENGINES)

            engine_order = (
                ENGINES[offset:]
                + ENGINES[:offset]
            )

            for e_position, engine in enumerate(
                engine_order, start=1
            ):

                schedule.append({
                    "rows": n,
                    "query": workload,
                    "run": run,
                    "parallelism": p,
                    "parallelism_position": p_position,
                    "engine": engine,
                    "execution_position": e_position,
                    "warmup": run == 1,
                })

    assert len(schedule) == (
        REPEATS
        * len(PARALLELISM)
        * len(ENGINES)
    )

    return schedule


def measure_workload(
    con, ch, pg, n, workload, query, expected
):
    """Measure all parallelism levels for one workload."""

    raw = []

    for record in execution_schedule(n, workload):

        engine = record["engine"]
        p = record["parallelism"]
        run = record["run"]

        configure_parallelism(
            con, pg, engine, p
        )

        start = perf_counter()

        rows = execute_query(
            con, ch, pg, engine, query, p
        )

        seconds = perf_counter() - start

        assert math.isfinite(seconds)
        assert seconds > 0

        label = (
            f"{engine}/{n}/{workload}/"
            f"parallelism={p}/run={run}"
        )

        validate_result(
            rows,
            expected,
            workload,
            n,
            label,
        )

        raw.append({
            **record,
            "seconds": seconds,
            "result_rows": len(rows),
            "validation": "PASS",
        })

    assert len(raw) == 72

    print(
        f"{n:,} / {workload}: "
        "72 timed executions validated",
        flush=True,
    )

    return raw


def summarize_measurements(raw):
    """Calculate descriptive statistics and speedups."""

    groups = defaultdict(list)

    for r in raw:

        assert r["validation"] == "PASS"

        if r["warmup"]:
            continue

        key = (
            r["rows"],
            r["query"],
            r["engine"],
            r["parallelism"],
        )

        groups[key].append(r["seconds"])

    summaries = []

    for key, values in sorted(groups.items()):

        n, workload, engine, p = key

        assert len(values) == REPEATS - 1

        average = mean(values)
        middle = median(values)
        spread = stdev(values)

        baseline = groups[
            (n, workload, engine, 1)
        ]

        mean_speedup = mean(baseline) / average

        median_speedup = median(baseline) / middle

        summaries.append({
            "rows": n,
            "query": workload,
            "engine": engine,
            "parallelism": p,
            "measured_runs": len(values),
            "mean_seconds": average,
            "median_seconds": middle,
            "stdev_seconds": spread,
            "min_seconds": min(values),
            "max_seconds": max(values),
            "cv_pct": 100 * spread / average,
            "mean_speedup": mean_speedup,
            "median_speedup": median_speedup,
            "mean_nominal_efficiency_pct":
                100 * mean_speedup / p,
            "median_nominal_efficiency_pct":
                100 * median_speedup / p,
        })

    return summaries


def load_original_hashes():
    """Load the retained original benchmark references."""

    original = json.loads(
        ORIGINAL_REFERENCE.read_text()
    )

    joins = json.loads(
        (JOIN_REFERENCE / "metadata.json").read_text()
    )

    assert original["status"] == "complete"
    assert joins["status"] == "complete"

    hashes = original["data_sha256"]

    assert hashes == joins["original_lineitem_sha256"]

    for n in SIZES:

        assert n in original["sizes"]
        assert n in joins["completed_sizes"]

        digest = hashes[str(n)]

        assert len(digest) == 64
        assert all(
            c in "0123456789abcdef"
            for c in digest
        )

    for workload in ("Q1", "Q6"):

        assert (
            original["queries"][workload]
            == QUERIES[workload]
        )

    return hashes


def canonical_aggregate_results(source, n):
    """Compute Q1 and Q6 on the original lineitem prefix."""

    assert n in SIZES

    table = f"scale_lineitem_{n}"

    actual = source.execute(
        f"SELECT count(*) FROM {table}"
    ).fetchone()[0]

    assert actual == n

    source.execute("SET threads = 1")

    results = {}

    for workload in ("Q1", "Q6"):

        query = QUERIES[workload].format(
            table=table
        )

        rows = source.execute(query).fetchall()

        assert rows, workload

        results[workload] = rows

    assert len(results["Q6"]) == 1
    assert len(results["Q6"][0]) == 1

    return results



def validate_historical_relations(n, canonical_hashes):
    """Compare all relational digests with Phase 9."""

    import csv

    with (
        JOIN_REFERENCE / "dataset_integrity.csv"
    ).open(newline="") as file:

        records = list(csv.DictReader(file))

    selected = [
        r for r in records
        if int(r["rows"]) == n
    ]

    assert len(selected) == 3

    historical = {}

    for r in selected:

        logical = r["table"]

        assert logical not in historical
        assert r["validation"] == "PASS"

        expected_count = int(r["expected_rows"])

        for field in (
            "duckdb_rows",
            "clickhouse_rows",
            "postgresql_rows",
        ):
            assert int(r[field]) == expected_count

        historical[logical] = r["canonical_sha256"]

        for field in (
            "duckdb_sha256",
            "clickhouse_sha256",
            "postgresql_sha256",
        ):

            assert r[field] == historical[logical]

    assert set(historical) == set(canonical_hashes)

    assert historical == canonical_hashes

    print(
        f"{n:,}: all historical relational digests PASS",
        flush=True,
    )


def validate_historical_q3(n, expected):
    """Compare canonical Q3 output with Phase 9."""

    historical = json.loads(
        (JOIN_REFERENCE / "validated_results.json")
        .read_text()
    )

    actual = json.loads(
        json.dumps(expected, default=str)
    )

    assert actual == historical[str(n)], (
        f"{n:,}: historical Q3 result mismatch"
    )

    print(
        f"{n:,}: historical Q3 result PASS",
        flush=True,
    )


def active_experimental_merges(ch, names):
    """Inspect merges affecting only experimental tables."""

    experimental = set(names.values())

    records = ch.query("""
        SELECT database, table, elapsed, progress
        FROM system.merges
        WHERE database = currentDatabase()
    """).result_rows

    return [
        {
            "database": database,
            "table": table,
            "elapsed": elapsed,
            "progress": progress,
        }
        for database, table, elapsed, progress in records
        if table in experimental
    ]


def wait_for_quiet_layout(
    ch, names, timeout_seconds=120
):
    """Require a stable layout before measurements."""

    from time import monotonic, sleep

    deadline = monotonic() + timeout_seconds

    previous = None
    consecutive = 0

    while monotonic() < deadline:

        merges = active_experimental_merges(
            ch, names
        )

        current = {
            logical: parts(ch, table)
            for logical, table in names.items()
        }

        assert all(current.values())

        if not merges and current == previous:

            consecutive += 1

        else:

            consecutive = 0

        if consecutive >= 3:

            print(
                "  ClickHouse quiet layout: PASS",
                flush=True,
            )

            return current

        previous = current

        sleep(1)

    raise RuntimeError(
        "ClickHouse experimental layout did not "
        "stabilize before timeout"
    )


def require_stable_layout(ch, names, initial, label):
    """Reject measurements if physical layout changed."""

    merges_before = active_experimental_merges(
        ch, names
    )

    current = {
        logical: parts(ch, table)
        for logical, table in names.items()
    }

    merges_after = active_experimental_merges(
        ch, names
    )

    if merges_before or merges_after:

        raise RuntimeError(
            f"{label}: experimental merges detected"
        )

    for logical in names:

        if current[logical] != initial[logical]:

            raise RuntimeError(
                f"{label}: {logical} physical layout changed"
            )

    print(
        f"  {label}: physical layout stability PASS",
        flush=True,
    )

    return current


def benchmark_scale(
    source, ch, pg, n, original_hashes, work_dir
):
    """Prepare, validate and benchmark one dataset size."""

    names = make_table_names()

    created_ch = []
    created_pg = []

    integrity = []
    schemas = {}
    raw = []
    layouts = []

    print(
        f"\\n===== {n:,} LINEITEMS =====",
        flush=True,
    )

    canonical_hashes, q3_expected = (
        canonical_reference(
            source,
            n,
            original_hashes,
        )
    )

    validate_historical_relations(
        n,
        canonical_hashes,
    )

    validate_historical_q3(
        n,
        q3_expected,
    )

    expected = canonical_aggregate_results(
        source, n
    )

    expected["Q3"] = q3_expected

    db_path = work_dir / f"parallel_{n}.duckdb"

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

            create_duckdb_tables(
                con, n, names
            )

            con.execute("DETACH canonical")

            counts = validate_duckdb_tables(
                con, n, names
            )

            validate_materialized_hashes(
                con,
                names,
                canonical_hashes,
            )

            for logical, table in names.items():

                print(
                    f"Loading {logical}: "
                    f"{counts[logical]:,} rows",
                    flush=True,
                )

                ch_ddl = load_clickhouse_table(
                    con,
                    ch,
                    table,
                    logical,
                    created_ch,
                )

                pg_ddl = load_postgresql_table(
                    con,
                    pg,
                    table,
                    logical,
                    created_pg,
                )

                schemas[logical] = {
                    "physical_table": table,
                    "duckdb": get_schema(con, table),
                    "clickhouse_ddl": ch_ddl,
                    "postgresql_ddl": pg_ddl,
                }

                record = validate_loaded_table(
                    con,
                    ch,
                    pg,
                    table,
                    logical,
                    counts[logical],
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

            queries = build_queries(names)

            initial = wait_for_quiet_layout(
                ch, names
            )

            for logical in names:

                assert sum(
                    r["rows"]
                    for r in initial[logical]
                ) == counts[logical]

            layouts.append({
                "rows": n,
                "stage": "before_measurements",
                "parts": initial,
            })

            for workload in WORKLOADS:

                print(
                    f"Measuring {workload}...",
                    flush=True,
                )

                require_stable_layout(
                    ch,
                    names,
                    initial,
                    f"Before {workload}",
                )

                raw.extend(
                    measure_workload(
                        con,
                        ch,
                        pg,
                        n,
                        workload,
                        queries[workload],
                        expected[workload],
                    )
                )

                snapshot = require_stable_layout(
                    ch,
                    names,
                    initial,
                    f"After {workload}",
                )

                layouts.append({
                    "rows": n,
                    "stage": f"after_{workload}",
                    "parts": snapshot,
                })

            summary = summarize_measurements(raw)

            assert len(raw) == 216
            assert len(summary) == 36
            assert len(integrity) == 3
            assert len(layouts) == 4

            return {
                "raw": raw,
                "summary": summary,
                "integrity": integrity,
                "schemas": schemas,
                "references": expected,
                "queries": queries,
                "layouts": layouts,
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
            ch,
            pg,
            created_ch,
            created_pg,
        )


def capture_configuration(source, ch, pg):
    """Record effective database configuration."""

    duckdb_settings = dict(source.execute("""
        SELECT name, value
        FROM duckdb_settings()
        WHERE name IN (
            'threads',
            'memory_limit',
            'external_threads',
            'preserve_insertion_order'
        )
        ORDER BY name
    """).fetchall())

    postgresql_settings = {
        name: {
            "value": value,
            "unit": unit,
            "source": setting_source,
        }
        for name, value, unit, setting_source
        in pg.execute("""
            SELECT name, setting, unit, source
            FROM pg_settings
            WHERE name IN (
                'max_worker_processes',
                'max_parallel_workers',
                'max_parallel_workers_per_gather',
                'parallel_leader_participation',
                'parallel_setup_cost',
                'parallel_tuple_cost',
                'min_parallel_table_scan_size',
                'min_parallel_index_scan_size',
                'enable_parallel_hash',
                'debug_parallel_query',
                'work_mem',
                'shared_buffers',
                'jit'
            )
            ORDER BY name
        """).fetchall()
    }

    clickhouse_settings_snapshot = {
        name: {
            "value": value,
            "changed": changed,
        }
        for name, value, changed in ch.query("""
            SELECT name, value, changed
            FROM system.settings
            WHERE name IN (
                'max_threads',
                'max_memory_usage',
                'max_block_size',
                'max_streams_to_max_threads_ratio',
                'merge_tree_min_rows_for_concurrent_read',
                'merge_tree_min_bytes_for_concurrent_read',
                'join_algorithm',
                'use_query_cache',
                'use_uncompressed_cache',
                'log_queries',
                'log_profile_events'
            )
            ORDER BY name
        """).result_rows
    }

    assert int(
        postgresql_settings[
            "max_parallel_workers"
        ]["value"]
    ) >= max(PARALLELISM) - 1

    assert int(
        postgresql_settings[
            "max_worker_processes"
        ]["value"]
    ) >= max(PARALLELISM) - 1

    assert postgresql_settings[
        "parallel_leader_participation"
    ]["value"] == "on"

    assert postgresql_settings[
        "debug_parallel_query"
    ]["value"] == "off"

    assert postgresql_settings[
        "jit"
    ]["value"] == "off"

    return {
        "DuckDB": duckdb_settings,
        "PostgreSQL": postgresql_settings,
        "ClickHouse": clickhouse_settings_snapshot,
    }


def capture_background_activity(ch, pg):
    """Record observable database background activity."""

    return {
        "clickhouse_merges": ch.query("""
            SELECT database, table, elapsed, progress
            FROM system.merges
        """).result_rows,

        "clickhouse_mutations": ch.query("""
            SELECT database, table, mutation_id
            FROM system.mutations
            WHERE is_done = 0
        """).result_rows,

        "clickhouse_other_queries": ch.query("""
            SELECT count(*)
            FROM system.processes
            WHERE query_id != currentQueryID()
        """).result_rows[0][0],

        "postgresql_backends": pg.execute("""
            SELECT backend_type, state, count(*)
            FROM pg_stat_activity
            GROUP BY backend_type, state
            ORDER BY backend_type, state
        """).fetchall(),
    }


def main():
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

    output = OUTPUT_ROOT / stamp
    output.mkdir(parents=True, exist_ok=False)

    reference_files = [
        ORIGINAL_REFERENCE,
        JOIN_REFERENCE / "metadata.json",
        JOIN_REFERENCE / "dataset_integrity.csv",
        JOIN_REFERENCE / "validated_results.json",
    ]

    implementation_files = [
        Path(__file__).resolve(),
        ROOT / "scripts" / "benchmark_joins.py",
        ROOT / "scripts" / "benchmark_clickhouse_sorting.py",
        ROOT / "scripts" / "compare_three.py",
        ROOT / "scripts" / "run_scaling.py",
    ]

    metadata = {
        "status": "incomplete",
        "timestamp_utc": stamp,
        "sizes": sizes,
        "completed_sizes": [],
        "workloads": list(WORKLOADS),
        "engines": list(ENGINES),
        "parallelism": list(PARALLELISM),
        "official_tpch_benchmark": False,
        "source": str(SOURCE.relative_to(ROOT)),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "host_logical_cpus": os.cpu_count(),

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
                "part_policy": (
                    "Natural parts; no forced OPTIMIZE FINAL"
                ),
            },
            "PostgreSQL": "Heap without indexes",
        },

        "settings": {
            "duckdb_memory_limit": "1GB",
            "duckdb_threads": list(PARALLELISM),
            "clickhouse_settings": {
                str(p): clickhouse_settings(p)
                for p in PARALLELISM
            },
            "postgresql_workers_per_gather": {
                str(p): p - 1
                for p in PARALLELISM
            },
            "postgresql_jit": "off",
            "postgresql_prepare_threshold": None,
            "postgresql_planner_costs_modified": False,
        },

        "measurement": {
            "repetitions": REPEATS,
            "warmup_runs": 1,
            "measured_runs": REPEATS - 1,
            "timer": "perf_counter",
            "parallelism_order": PARALLELISM_ORDERS,
            "engine_order": "Rotated per configuration",
            "includes": (
                "Client query execution and full result retrieval"
            ),
            "excludes": (
                "Session configuration, loading, validation, "
                "cleanup and execution-plan instrumentation"
            ),
        },

        "validation": {
            "dataset": (
                "Complete ordered SHA-256 digests "
                "against historical canonical relations"
            ),
            "Q1_Q6": "Original assert_equal comparator",
            "Q3": "Exact validated decimal result equality",
            "layout": (
                "Stable ClickHouse active parts required "
                "before and after each workload"
            ),
        },

        "statistics": {
            "baseline": "Same-run nominal parallelism 1",
            "speedup": "Baseline latency / configured latency",
            "nominal_efficiency_pct": "100 * speedup / p",
            "additional_exclusions": False,
        },

        "limitations": [
            "Not an official TPC-H benchmark.",
            "Configured parallelism is not actual utilization.",
            "PostgreSQL may choose fewer workers.",
            "ClickHouse may use fewer or additional threads.",
            "Different client transports and deployments.",
            "Memory budgets are not equivalent.",
            "Warm data caches are permitted.",
            "Five measured repetitions are descriptive.",
            "Boundary orders may be partially represented.",
            "PostgreSQL analytical baseline is unindexed.",
            "Background activity cannot be completely excluded.",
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
    layouts = []
    queries = []

    ch = None

    try:

        metadata["reference_sha256"] = {
            str(p.relative_to(ROOT)): sha256(p)
            for p in reference_files
        }

        metadata["implementation_sha256"] = {
            str(p.relative_to(ROOT)): sha256(p)
            for p in implementation_files
        }

        original_hashes = load_original_hashes()

        metadata["original_lineitem_sha256"] = {
            str(n): original_hashes[str(n)]
            for n in sizes
        }

        ch = connect_clickhouse()

        with connect_postgresql() as pg:

            with duckdb.connect(
                str(SOURCE),
                read_only=True,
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

                configuration = capture_configuration(
                    source, ch, pg
                )

                write_json(
                    output / "configuration.json",
                    configuration,
                )

                activity_before = capture_background_activity(
                    ch, pg
                )

                write_json(
                    output / "background_activity.json",
                    {"before": activity_before},
                )

                write_json(metadata_path, metadata)

                with tempfile.TemporaryDirectory(
                    prefix="adb_parallel_",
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
                        layouts.extend(result["layouts"])

                        cardinalities.append(
                            result["cardinalities"]
                        )

                        schemas[str(n)] = result["schemas"]

                        references[str(n)] = (
                            result["references"]
                        )

                        for workload, query in (
                            result["queries"].items()
                        ):

                            queries.append(
                                f"-- {n:,} lineitems / "
                                f"{workload}\n"
                                + query.strip()
                                + ";\n"
                            )

                        write_csv(
                            output / "raw.csv",
                            raw,
                        )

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

                        write_json(
                            output / "physical_layouts.json",
                            layouts,
                        )

                        (output / "queries.sql").write_text(
                            "\n".join(queries),
                            encoding="utf-8",
                        )

                        metadata["completed_sizes"].append(n)

                        write_json(metadata_path, metadata)

                activity_after = capture_background_activity(
                    ch, pg
                )

                write_json(
                    output / "background_activity.json",
                    {
                        "before": activity_before,
                        "after": activity_after,
                    },
                )

        configurations = (
            len(sizes)
            * len(WORKLOADS)
            * len(ENGINES)
            * len(PARALLELISM)
        )

        assert len(raw) == configurations * REPEATS
        assert len(summary) == configurations
        assert len(integrity) == len(sizes) * 3
        assert len(layouts) == len(sizes) * 4

        warmups = sum(r["warmup"] for r in raw)

        assert warmups == configurations

        assert all(
            r["validation"] == "PASS"
            for r in raw
        )

        metadata["total_configurations"] = configurations
        metadata["total_executions"] = len(raw)
        metadata["warmup_executions"] = warmups
        metadata["measured_executions"] = len(raw) - warmups
        metadata["status"] = "complete"

    except BaseException as exc:

        metadata["status"] = "incomplete"
        metadata["error"] = repr(exc)

        raise

    finally:

        try:
            if ch is not None:
                ch.close()

        except BaseException as exc:
            metadata["status"] = "incomplete"
            metadata["close_error"] = repr(exc)
            raise

        finally:
            write_json(metadata_path, metadata)

    print("\n===== FINAL EXPERIMENT COVERAGE =====")
    print("Configurations:", configurations)
    print("Timed executions:", len(raw))
    print("Warmups:", warmups)
    print("Retained measurements:", len(raw) - warmups)

    print("\nALL PARALLELISM BENCHMARK CHECKS PASSED.")
    print(f"Results saved in: {output}")


if __name__ == "__main__":
    main()
