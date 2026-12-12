"""Capture execution plans and runtime diagnostics for analytical queries."""

import csv
import json
import os
import platform
import time
import uuid

from datetime import datetime, timezone
from pathlib import Path

import clickhouse_connect
import duckdb
import psycopg

from compare_three import QUERIES, assert_equal
from benchmark_projection import build_query


ROOT = Path(__file__).resolve().parents[1]

SOURCE = ROOT / "data/tpch_scaling.duckdb"
OUTPUT = ROOT / "results/query_plans"

REFERENCE = (
    ROOT / "results"
    / "scaling_20261211T130700_729251Z_metadata.json"
)

PROJECTION_REFERENCE = (
    ROOT / "results/projection"
    / "20261212T105654_039887Z"
)

ROWS = 1000000
TABLE = f"scale_lineitem_{ROWS}"

WIDTHS = (1, 2, 4, 8, 16)

CH_SETTINGS = {
    "max_threads": 1,
    "use_query_cache": 0,
}

FILTERS = {
    "F_KEY": {
        "predicate": "l_orderkey <= 10052",
        "expected_count": 10005,
        "selectivity_pct": 1.0005,
    },
    "F_DATE": {
        "predicate": "l_shipdate <= DATE '1992-03-17'",
        "expected_count": 10208,
        "selectivity_pct": 1.0208,
    },
}


def write_json(path, value):
    path.write_text(
        json.dumps(
            value,
            indent=2,
            default=str,
        ) + "\n"
    )


def write_csv(path, rows):
    if not rows:
        raise RuntimeError(f"No records for {path}")

    with path.open("w", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=list(rows[0]),
        )

        writer.writeheader()
        writer.writerows(rows)


def write_text_plan(path, rows):
    text = "\n".join(
        "\n".join(str(value) for value in row)
        for row in rows
    )

    if not text.strip():
        raise RuntimeError(f"Empty plan: {path}")

    path.write_text(text + "\n")


def make_queries():
    queries = {
        name: template.format(table=TABLE).strip()
        for name, template in QUERIES.items()
    }

    for width in WIDTHS:
        queries[f"P{width}"] = build_query(
            TABLE, width
        )

    for name, info in FILTERS.items():
        queries[name] = (
            "SELECT COUNT(*) AS matching_rows, "
            "SUM(l_extendedprice) AS revenue "
            f"FROM {TABLE} "
            f"WHERE {info['predicate']}"
        )

    return queries


def capture_duckdb(ddb, name, query, output):

    for label, command in (
        ("explain", "EXPLAIN"),
        ("analyze", "EXPLAIN ANALYZE"),
    ):
        rows = ddb.execute(
            f"{command} {query}"
        ).fetchall()

        write_text_plan(
            output / f"{name}_{label}.txt",
            rows,
        )


def capture_clickhouse(ch, name, query, output):

    commands = {
        "plan": (
            "EXPLAIN PLAN indexes = 1, "
            "actions = 1, header = 1"
        ),
        "pipeline": "EXPLAIN PIPELINE",
    }

    for label, command in commands.items():

        result = ch.query(
            f"{command} {query}",
            settings=CH_SETTINGS,
        )

        write_text_plan(
            output / f"{name}_{label}.txt",
            result.result_rows,
        )


def walk_plan(node):

    yield node

    for child in node.get("Plans", []):
        yield from walk_plan(child)


def capture_postgresql(pg, name, query, output):

    text_plan = pg.execute(
        "EXPLAIN (ANALYZE, BUFFERS, VERBOSE, "
        f"SETTINGS, FORMAT TEXT) {query}"
    ).fetchall()

    write_text_plan(
        output / f"{name}_analyze.txt",
        text_plan,
    )

    json_plan = pg.execute(
        "EXPLAIN (ANALYZE, BUFFERS, VERBOSE, "
        f"SETTINGS, FORMAT JSON) {query}"
    ).fetchone()[0]

    if isinstance(json_plan, str):
        json_plan = json.loads(json_plan)

    write_json(
        output / f"{name}_analyze.json",
        json_plan,
    )

    document = json_plan[0]
    root = document["Plan"]

    scans = [
        node
        for node in walk_plan(root)
        if node.get("Relation Name") == TABLE
        and "Scan" in node.get("Node Type", "")
    ]

    if len(scans) != 1:
        raise RuntimeError(
            f"{name}: expected one table scan, "
            f"found {len(scans)}"
        )

    scan = scans[0]

    hits = scan.get("Shared Hit Blocks", 0)
    reads = scan.get("Shared Read Blocks", 0)

    actual_rows = scan.get("Actual Rows", 0)
    removed_rows = scan.get(
        "Rows Removed by Filter", 0
    )

    loops = scan.get("Actual Loops", 0)

    return {
        "query": name,
        "dataset_rows": ROWS,
        "root_operator": root["Node Type"],
        "scan_operator": scan["Node Type"],
        "actual_scan_output_rows": actual_rows,
        "rows_removed_by_filter": removed_rows,
        "scan_loops": loops,
        "estimated_rows_examined": (
            (actual_rows + removed_rows) * loops
        ),
        "shared_hit_blocks": hits,
        "shared_read_blocks": reads,
        "shared_total_blocks": hits + reads,
        "shared_dirtied_blocks": scan.get(
            "Shared Dirtied Blocks", 0
        ),
        "shared_written_blocks": scan.get(
            "Shared Written Blocks", 0
        ),
        "scan_actual_total_time_ms": scan.get(
            "Actual Total Time"
        ),
        "planning_time_ms": document.get(
            "Planning Time"
        ),
        "execution_time_ms": document.get(
            "Execution Time"
        ),
        "result_rows": root.get("Actual Rows"),
        "filter": scan.get("Filter", ""),
    }


def execute_tagged_clickhouse(ch, name, query, stamp):

    tag = (
        f"adb_execution_{stamp}_{name}_"
        f"{uuid.uuid4().hex}"
    )

    settings = {
        **CH_SETTINGS,
        "log_queries": 1,
        "log_profile_events": 1,
        "log_comment": tag,
    }

    result = ch.query(
        query,
        settings=settings,
    ).result_rows

    return tag, result


def retrieve_clickhouse_log(ch, tag):

    query = """
        SELECT
            query_id,
            log_comment,
            query_duration_ms,
            read_rows,
            read_bytes,
            result_rows,
            result_bytes,
            memory_usage,
            columns,
            peak_threads_usage,
            query_cache_usage,
            ProfileEvents
        FROM system.query_log
        WHERE type = 'QueryFinish'
          AND log_comment = {tag:String}
          AND query_kind = 'Select'
          AND is_initial_query = 1
    """

    for attempt in range(30):

        result = ch.query(
            query,
            parameters={"tag": tag},
        )

        rows = result.result_rows

        if rows:
            if len(rows) != 1:
                raise RuntimeError(
                    f"Non-unique query log entry: {tag}"
                )

            return dict(
                zip(result.column_names, rows[0])
            )

        time.sleep(2)

    raise RuntimeError(
        f"Query log entry not available: {tag}"
    )


def summarize_clickhouse(name, record):

    events = record["ProfileEvents"]

    return {
        "query": name,
        "dataset_rows": ROWS,
        "query_id": record["query_id"],
        "log_comment": record["log_comment"],
        "query_duration_ms": record[
            "query_duration_ms"
        ],
        "read_rows": record["read_rows"],
        "read_bytes": record["read_bytes"],
        "result_rows": record["result_rows"],
        "result_bytes": record["result_bytes"],
        "memory_usage": record["memory_usage"],
        "peak_threads_usage": record[
            "peak_threads_usage"
        ],
        "query_cache_usage": record[
            "query_cache_usage"
        ],
        "referenced_column_count": len(
            record["columns"]
        ),
        "referenced_columns": json.dumps(
            record["columns"]
        ),
        "selected_rows": events.get(
            "SelectedRows"
        ),
        "selected_parts": events.get(
            "SelectedParts"
        ),
        "selected_parts_total": events.get(
            "SelectedPartsTotal"
        ),
        "selected_marks": events.get(
            "SelectedMarks"
        ),
        "selected_marks_total": events.get(
            "SelectedMarksTotal"
        ),
        "read_compressed_bytes": events.get(
            "ReadCompressedBytes"
        ),
        "file_descriptor_read_bytes": events.get(
            "ReadBufferFromFileDescriptorReadBytes"
        ),
        "page_cache_hit_bytes": events.get(
            "ThreadPoolReaderPageCacheHitBytes"
        ),
    }


def main():

    if not SOURCE.is_file():
        raise RuntimeError(
            "Missing scaling database. "
            "Run scripts/run_scaling.py first."
        )

    reference = json.loads(
        REFERENCE.read_text()
    )

    projection_metadata = json.loads(
        (PROJECTION_REFERENCE / "metadata.json")
        .read_text()
    )

    assert reference["status"] == "complete"
    assert projection_metadata["status"] == "complete"

    queries = make_queries()

    for name in QUERIES:
        assert queries[name] == (
            reference["queries"][name]
            .format(table=TABLE)
            .strip()
        )

    for width in WIDTHS:

        name = f"P{width}"

        expected = (
            projection_metadata["queries"][name]
            ["sql_template"]
            .format(rows=ROWS)
        )

        assert queries[name] == expected

    stamp = datetime.now(timezone.utc).strftime(
        "%Y%m%dT%H%M%S_%fZ"
    )

    output = OUTPUT / stamp

    output.mkdir(parents=True, exist_ok=False)

    for engine in (
        "duckdb", "clickhouse", "postgresql"
    ):
        (output / engine).mkdir()

    metadata = {
        "status": "incomplete",
        "timestamp_utc": stamp,
        "dataset_rows": ROWS,
        "table": TABLE,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "processor": platform.processor(),
        "reference_metadata": str(
            REFERENCE.relative_to(ROOT)
        ),
        "projection_reference": str(
            PROJECTION_REFERENCE.relative_to(ROOT)
        ),
        "reference_data_sha256": (
            reference["data_sha256"][str(ROWS)]
        ),
        "queries": queries,
        "filters": FILTERS,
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
                "read_only": True,
            },
        },
        "methodology": [
            "Single diagnostic execution per captured plan.",
            "Nine workloads at one million rows.",
            "Cross-engine aggregate validation.",
            "ClickHouse runtime logs matched by unique comments.",
            "PostgreSQL runtime summary derived from JSON plans.",
            "Missing profile events are not replaced with zero.",
        ],
        "limitations": [
            "Not a repeated latency benchmark.",
            "EXPLAIN ANALYZE introduces instrumentation overhead.",
            "PostgreSQL text and JSON plans are separate executions.",
            "ClickHouse static plans and runtime logs are separate executions.",
            "Logical read bytes are not physical disk bytes.",
            "PostgreSQL buffer accesses are not physical disk reads.",
            "Filter predicates differ in data type and distribution.",
            "Existing validated tables reused; full digests not recomputed.",
            "Background merges may change ClickHouse part layout.",
        ],
        "completed_queries": [],
    }

    write_json(
        output / "metadata.json",
        metadata,
    )

    (output / "queries.sql").write_text(
        "\n\n".join(
            f"-- {name}\n{query};"
            for name, query in queries.items()
        ) + "\n"
    )

    ch = clickhouse_connect.get_client(
        host=os.getenv(
            "CLICKHOUSE_HOST", "localhost"
        ),
        port=int(os.getenv(
            "CLICKHOUSE_PORT", "8123"
        )),
        username=os.getenv(
            "CLICKHOUSE_USER", "benchmark"
        ),
        password=os.getenv(
            "CLICKHOUSE_PASSWORD", "benchmark_local"
        ),
        database=os.getenv(
            "CLICKHOUSE_DATABASE", "benchmark"
        ),
    )

    ch_runtime = []
    pg_runtime = []
    profile_events = {}
    raw_logs = {}
    validated = {}
    pending_logs = {}

    try:

        with duckdb.connect(
            str(SOURCE),
            read_only=True,
        ) as ddb, psycopg.connect(
            host=os.getenv("PGHOST", "localhost"),
            port=int(os.getenv("PGPORT", "5433")),
            dbname=os.getenv(
                "PGDATABASE", "benchmark"
            ),
            user=os.getenv("PGUSER", "benchmark"),
            password=os.getenv(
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

            pg.execute(
                "SET default_transaction_read_only = on"
            )

            metadata["versions"] = {
                "duckdb": duckdb.__version__,
                "clickhouse": ch.query(
                    "SELECT version()"
                ).result_rows[0][0],
                "postgresql": pg.execute(
                    "SELECT version()"
                ).fetchone()[0],
            }

            metadata["postgresql_block_size"] = int(
                pg.execute(
                    "SHOW block_size"
                ).fetchone()[0]
            )

            counts = {
                "DuckDB": ddb.execute(
                    f"SELECT COUNT(*) FROM {TABLE}"
                ).fetchone()[0],
                "ClickHouse": ch.query(
                    f"SELECT COUNT(*) FROM {TABLE}",
                    settings=CH_SETTINGS,
                ).result_rows[0][0],
                "PostgreSQL": pg.execute(
                    f"SELECT COUNT(*) FROM {TABLE}"
                ).fetchone()[0],
            }

            assert all(
                count == ROWS
                for count in counts.values()
            ), counts

            metadata["validated_row_counts"] = counts

            indexes = pg.execute("""
                SELECT COUNT(*)
                FROM pg_index
                WHERE indrelid = %s::regclass
            """, (TABLE,)).fetchone()[0]

            assert indexes == 0, (
                "Unexpected PostgreSQL indexes"
            )

            metadata["postgresql_indexes"] = indexes

            write_json(
                output / "metadata.json",
                metadata,
            )

            print("Dataset row counts: PASS")
            print("PostgreSQL unindexed baseline: PASS")
            print("Original query definitions: PASS")

            for name, query in queries.items():

                print(f"\n===== {name} =====")

                capture_duckdb(
                    ddb, name, query,
                    output / "duckdb",
                )

                print("DuckDB plans captured")

                capture_clickhouse(
                    ch, name, query,
                    output / "clickhouse",
                )

                print("ClickHouse plans captured")

                pg_record = capture_postgresql(
                    pg, name, query,
                    output / "postgresql",
                )

                pg_runtime.append(pg_record)

                print("PostgreSQL plans captured")

                dresult = ddb.execute(
                    query
                ).fetchall()

                presult = pg.execute(
                    query
                ).fetchall()

                tag, cresult = (
                    execute_tagged_clickhouse(
                        ch, name, query, stamp
                    )
                )

                assert_equal(
                    dresult, cresult,
                    f"{name}: DuckDB vs ClickHouse",
                )

                assert_equal(
                    dresult, presult,
                    f"{name}: DuckDB vs PostgreSQL",
                )

                if name in FILTERS:

                    assert dresult[0][0] == (
                        FILTERS[name]["expected_count"]
                    )

                validated[name] = dresult

                pending_logs[name] = {
                    "tag": tag,
                    "expected_result_rows": len(
                        dresult
                    ),
                }

                print("Cross-engine results: PASS")
                print("Result:", dresult)

            print("\n===== CLICKHOUSE QUERY LOGS =====")

            for name, pending in pending_logs.items():

                record = retrieve_clickhouse_log(
                    ch, pending["tag"]
                )

                assert record["log_comment"] == (
                    pending["tag"]
                )

                assert record["result_rows"] == (
                    pending["expected_result_rows"]
                )

                assert str(
                    record["query_cache_usage"]
                ) == "None"

                if name.startswith("P"):

                    width = int(name[1:])

                    assert record["read_rows"] == ROWS

                    assert len(
                        record["columns"]
                    ) == width

                profile_events[name] = record[
                    "ProfileEvents"
                ]

                raw_logs[name] = record

                runtime = summarize_clickhouse(
                    name, record
                )

                ch_runtime.append(runtime)

                metadata["completed_queries"].append(
                    name
                )

                print(
                    f"{name:<8} "
                    f"rows={runtime['read_rows']:>10,} "
                    f"bytes={runtime['read_bytes']:>12,} "
                    f"marks={runtime['selected_marks']}"
                    f"/{runtime['selected_marks_total']}"
                )

        assert len(ch_runtime) == len(queries)
        assert len(pg_runtime) == len(queries)

        assert len({
            row["query_id"]
            for row in ch_runtime
        }) == len(queries)

        write_csv(
            output / "clickhouse_runtime.csv",
            ch_runtime,
        )

        write_csv(
            output / "postgresql_runtime.csv",
            pg_runtime,
        )

        write_json(
            output / "clickhouse_profile_events.json",
            profile_events,
        )

        write_json(
            output / "clickhouse_query_logs.json",
            raw_logs,
        )

        write_json(
            output / "validated_results.json",
            validated,
        )

        metadata["status"] = "complete"
        metadata["query_count"] = len(queries)

        write_json(
            output / "metadata.json",
            metadata,
        )

        print("\nALL EXECUTION DIAGNOSTICS COMPLETED.")
        print(f"Results: {output}")

    finally:
        ch.close()


if __name__ == "__main__":
    main()
