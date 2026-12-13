"""Capture physical execution evidence for adapted TPC-H Q3.

Reuses the validated relational benchmark infrastructure.
Diagnostic execution times are not primary benchmark timings.
"""

import argparse
import json
import platform
import uuid

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb

from benchmark_joins import (
    ROOT,
    SOURCE,
    SIZES,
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
    execute_q3,
    canonical_reference,
    validate_materialized_hashes,
    cleanup_tables,
)

from capture_query_plans import (
    write_text_plan,
    capture_duckdb,
    walk_plan,
    retrieve_clickhouse_log,
)

from benchmark_clickhouse_sorting import parts


REFERENCE = (
    ROOT / "results/joins"
    / "20261213T000000_780600Z"
)

ORIGINAL_REFERENCE = (
    ROOT / "results"
    / "scaling_20261211T130700_729251Z_metadata.json"
)

OUTPUT = ROOT / "results/join_plans"

EXPECTED_QUALIFYING = {
    1000: (8, 2),
    10000: (47, 21),
    100000: (506, 196),
    1000000: (5157, 1925),
}


def capture_ch_plans(ch, n, query, output):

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
            output / f"clickhouse_{n}_{label}.txt",
            result.result_rows,
        )


def capture_ch_runtime(ch, n, query, expected, output):

    tag = f"adb_join_plan_{n}_{uuid.uuid4().hex}"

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

    validate_q3(
        result, expected, n,
        "ClickHouse diagnostic"
    )

    record = retrieve_clickhouse_log(ch, tag)

    assert record["log_comment"] == tag
    assert record["result_rows"] == len(expected)
    assert record["query_cache_usage"] == "None"

    events = record["ProfileEvents"]

    write_json(
        output / f"clickhouse_{n}_query_log.json",
        record,
    )

    return {
        "rows": n,
        "query": "Q3",
        "query_id": record["query_id"],
        "query_duration_ms": record["query_duration_ms"],
        "read_rows": record["read_rows"],
        "read_bytes": record["read_bytes"],
        "result_rows": record["result_rows"],
        "memory_usage": record["memory_usage"],
        "peak_threads_usage": record["peak_threads_usage"],
        "query_cache_usage": record["query_cache_usage"],
        "referenced_column_count": len(record["columns"]),
        "referenced_columns": json.dumps(record["columns"]),
        "selected_rows": events.get("SelectedRows"),
        "selected_parts": events.get("SelectedParts"),
        "selected_parts_total": events.get("SelectedPartsTotal"),
        "selected_marks": events.get("SelectedMarks"),
        "selected_marks_total": events.get("SelectedMarksTotal"),
        "read_compressed_bytes": events.get("ReadCompressedBytes"),
        "validation": "PASS",
    }


def capture_pg_plans(pg, n, query, expected, output):

    text_plan = pg.execute(
        "EXPLAIN (ANALYZE, BUFFERS, VERBOSE, "
        f"SETTINGS, FORMAT TEXT) {query}"
    ).fetchall()

    write_text_plan(
        output / f"postgresql_{n}_analyze.txt",
        text_plan,
    )

    json_plan = pg.execute(
        "EXPLAIN (ANALYZE, BUFFERS, VERBOSE, "
        f"SETTINGS, FORMAT JSON) {query}"
    ).fetchone()[0]

    if isinstance(json_plan, str):
        json_plan = json.loads(json_plan)

    write_json(
        output / f"postgresql_{n}_analyze.json",
        json_plan,
    )

    document = json_plan[0]
    root = document["Plan"]

    assert root["Actual Rows"] == len(expected)

    return document


def extract_pg_operators(document, n, names):

    operators = []

    logical_names = {
        physical: logical
        for logical, physical in names.items()
    }

    def visit(node, path, parent):

        actual_rows = node.get("Actual Rows")
        loops = node.get("Actual Loops")

        total_rows = (
            actual_rows * loops
            if actual_rows is not None
            and loops is not None
            else None
        )

        operators.append({
            "rows": n,
            "operator_id": path,
            "parent_id": parent,
            "operator": node["Node Type"],
            "parent_relationship": node.get(
                "Parent Relationship", ""
            ),
            "join_type": node.get("Join Type", ""),
            "relation": logical_names.get(
                node.get("Relation Name"), ""
            ),
            "estimated_rows": node.get("Plan Rows"),
            "actual_rows_per_loop": actual_rows,
            "actual_loops": loops,
            "approx_total_output_rows": total_rows,
            "rows_removed_by_filter": node.get(
                "Rows Removed by Filter"
            ),
            "rows_removed_by_join_filter": node.get(
                "Rows Removed by Join Filter"
            ),
            "actual_startup_time_ms": node.get(
                "Actual Startup Time"
            ),
            "actual_total_time_ms": node.get(
                "Actual Total Time"
            ),
            "shared_hit_blocks": node.get(
                "Shared Hit Blocks", 0
            ),
            "shared_read_blocks": node.get(
                "Shared Read Blocks", 0
            ),
            "temp_read_blocks": node.get(
                "Temp Read Blocks", 0
            ),
            "temp_written_blocks": node.get(
                "Temp Written Blocks", 0
            ),
            "hash_condition": node.get("Hash Cond", ""),
            "join_filter": node.get("Join Filter", ""),
            "filter": node.get("Filter", ""),
            "sort_method": node.get("Sort Method", ""),
            "hash_buckets": node.get("Hash Buckets"),
            "hash_batches": node.get("Hash Batches"),
            "peak_memory_kb": node.get(
                "Peak Memory Usage"
            ),
        })

        for i, child in enumerate(node.get("Plans", [])):
            visit(child, f"{path}.{i}", path)

    visit(document["Plan"], "0", "")

    return operators


def summarize_pg(document, n):

    root = document["Plan"]
    nodes = list(walk_plan(root))

    joins = [
        node for node in nodes
        if "Join Type" in node
    ]

    scans = [
        node for node in nodes
        if "Relation Name" in node
        and "Scan" in node["Node Type"]
    ]

    hits = root.get("Shared Hit Blocks", 0)
    reads = root.get("Shared Read Blocks", 0)

    return {
        "rows": n,
        "query": "Q3",
        "root_operator": root["Node Type"],
        "operator_count": len(nodes),
        "join_count": len(joins),
        "join_operators": json.dumps([
            node["Node Type"] for node in joins
        ]),
        "scan_count": len(scans),
        "scan_operators": json.dumps([
            node["Node Type"] for node in scans
        ]),
        "shared_hit_blocks": hits,
        "shared_read_blocks": reads,
        "shared_total_blocks": hits + reads,
        "temp_read_blocks": root.get(
            "Temp Read Blocks", 0
        ),
        "temp_written_blocks": root.get(
            "Temp Written Blocks", 0
        ),
        "planning_time_ms": document.get(
            "Planning Time"
        ),
        "execution_time_ms": document.get(
            "Execution Time"
        ),
        "result_rows": root["Actual Rows"],
    }


def load_reference():
    import csv

    metadata = json.loads(
        (REFERENCE / "metadata.json").read_text()
    )

    assert metadata["status"] == "complete"
    assert metadata["completed_sizes"] == list(SIZES)

    original = json.loads(
        ORIGINAL_REFERENCE.read_text()
    )

    original_hashes = original["data_sha256"]

    with (REFERENCE / "dataset_integrity.csv").open() as f:
        records = list(csv.DictReader(f))

    hashes = {
        (int(r["rows"]), r["table"]):
            r["canonical_sha256"]
        for r in records
    }

    assert len(hashes) == 12

    results = json.loads(
        (REFERENCE / "validated_results.json").read_text()
    )

    assert set(results) == {str(n) for n in SIZES}

    return original_hashes, hashes, results


def validate_primary_reference(
    n, canonical_hashes, expected,
    primary_hashes, primary_results
):
    for logical, digest in canonical_hashes.items():
        assert digest == primary_hashes[(n, logical)]

    normalized = json.loads(
        json.dumps(expected, default=str)
    )

    assert normalized == primary_results[str(n)]

    print("  Primary benchmark equality: PASS")


def capture_cardinalities(con, n, names):

    c = names["customer"]
    o = names["orders"]
    l = names["lineitem"]

    def scalar(query):
        return con.execute(query).fetchone()[0]

    customer_filtered = scalar(f"""
        SELECT COUNT(*) FROM {c}
        WHERE c_mktsegment = 'BUILDING'
    """)

    orders_filtered = scalar(f"""
        SELECT COUNT(*) FROM {o}
        WHERE o_orderdate < DATE '1995-03-15'
    """)

    lineitem_filtered = scalar(f"""
        SELECT COUNT(*) FROM {l}
        WHERE l_shipdate > DATE '1995-03-15'
    """)

    customer_orders = scalar(f"""
        SELECT COUNT(*)
        FROM {c} c
        JOIN {o} o ON c.c_custkey = o.o_custkey
        WHERE c.c_mktsegment = 'BUILDING'
          AND o.o_orderdate < DATE '1995-03-15'
    """)

    qualifying, groups = con.execute(f"""
        SELECT COUNT(*), COUNT(DISTINCT l.l_orderkey)
        FROM {c} c
        JOIN {o} o ON c.c_custkey = o.o_custkey
        JOIN {l} l ON o.o_orderkey = l.l_orderkey
        WHERE c.c_mktsegment = 'BUILDING'
          AND o.o_orderdate < DATE '1995-03-15'
          AND l.l_shipdate > DATE '1995-03-15'
    """).fetchone()

    assert (qualifying, groups) == EXPECTED_QUALIFYING[n]

    return {
        "rows": n,
        "filtered_customers": customer_filtered,
        "filtered_orders": orders_filtered,
        "filtered_lineitems": lineitem_filtered,
        "filtered_customer_orders_join": customer_orders,
        "qualifying_lineitems": qualifying,
        "qualifying_order_groups": groups,
        "qualifying_lineitem_pct": 100 * qualifying / n,
        "validation": "PASS",
    }


def capture_part_layout(ch, n, names, stage):

    snapshots = []

    for logical, table in names.items():

        records = parts(ch, table)

        assert records, f"No active parts for {table}"

        snapshots.append({
            "rows": n,
            "relation": logical,
            "physical_table": table,
            "stage": stage,
            "active_parts": len(records),
            "total_part_rows": sum(
                r["rows"] for r in records
            ),
            "total_marks": sum(
                r["marks"] for r in records
            ),
            "bytes_on_disk": sum(
                r["bytes_on_disk"] for r in records
            ),
            "data_compressed_bytes": sum(
                r["data_compressed_bytes"] for r in records
            ),
            "data_uncompressed_bytes": sum(
                r["data_uncompressed_bytes"] for r in records
            ),
            "parts": records,
        })

    return snapshots


def compare_part_layouts(before, after, counts):

    assert len(before) == len(after) == 3

    comparisons = []

    for a, b in zip(before, after):

        logical = a["relation"]

        assert logical == b["relation"]
        assert a["total_part_rows"] == counts[logical]
        assert b["total_part_rows"] == counts[logical]

        stable = a["parts"] == b["parts"]

        comparisons.append({
            "rows": a["rows"],
            "relation": logical,
            "parts_before": a["active_parts"],
            "parts_after": b["active_parts"],
            "marks_before": a["total_marks"],
            "marks_after": b["total_marks"],
            "bytes_before": a["bytes_on_disk"],
            "bytes_after": b["bytes_on_disk"],
            "layout_stable": stable,
        })

        print(
            f"  {logical}: "
            f"{'stable' if stable else 'changed'} layout"
        )

    return comparisons


def capture_scale(
    source, ch, pg, n, original_hashes,
    primary_hashes, primary_results,
    work_dir, output
):
    names = make_table_names()

    created_ch = []
    created_pg = []

    integrity = []
    schemas = {}

    print(f"\n===== {n:,} LINEITEMS =====", flush=True)

    canonical_hashes, expected = canonical_reference(
        source, n, original_hashes
    )

    validate_primary_reference(
        n, canonical_hashes, expected,
        primary_hashes, primary_results,
    )

    db_path = work_dir / f"join_plans_{n}.duckdb"

    try:
        with duckdb.connect(str(db_path)) as con:

            configure_duckdb(con)

            source_path = str(SOURCE).replace("'", "''")

            con.execute(
                f"ATTACH '{source_path}' "
                "AS canonical (READ_ONLY)"
            )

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
                    f"  {logical}: integrity PASS",
                    flush=True,
                )

            query = build_q3(
                names["customer"],
                names["orders"],
                names["lineitem"],
            )

            cardinalities = capture_cardinalities(
                con, n, names
            )

            for engine in (
                "DuckDB", "ClickHouse", "PostgreSQL"
            ):
                actual = execute_q3(
                    con, ch, pg, engine, query
                )

                validate_q3(
                    actual, expected, n, engine
                )

                print(f"  {engine}: exact Q3 PASS")

            before = capture_part_layout(
                ch, n, names, "before"
            )

            print("Capturing DuckDB plans...", flush=True)

            capture_duckdb(
                con, f"duckdb_{n}", query, output
            )

            print("Capturing ClickHouse plans...", flush=True)

            capture_ch_plans(
                ch, n, query, output
            )

            ch_runtime = capture_ch_runtime(
                ch, n, query, expected, output
            )

            print("Capturing PostgreSQL plans...", flush=True)

            pg_document = capture_pg_plans(
                pg, n, query, expected, output
            )

            pg_operators = extract_pg_operators(
                pg_document, n, names
            )

            pg_runtime = summarize_pg(
                pg_document, n
            )

            after = capture_part_layout(
                ch, n, names, "after"
            )

            layouts = compare_part_layouts(
                before, after, counts
            )

            return {
                "integrity": integrity,
                "schemas": schemas,
                "reference": expected,
                "query": query,
                "cardinalities": cardinalities,
                "clickhouse_runtime": ch_runtime,
                "postgresql_runtime": pg_runtime,
                "postgresql_operators": pg_operators,
                "part_snapshots": before + after,
                "part_comparisons": layouts,
            }

    finally:
        cleanup_tables(
            ch, pg, created_ch, created_pg
        )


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

    output = OUTPUT / stamp
    output.mkdir(parents=True, exist_ok=False)

    metadata = {
        "status": "incomplete",
        "timestamp_utc": stamp,
        "sizes": sizes,
        "completed_sizes": [],
        "query": "Adapted TPC-H Q3",
        "primary_benchmark": str(
            REFERENCE.relative_to(ROOT)
        ),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "diagnostic_only": True,
        "primary_timings_replaced": False,
        "settings": {
            "duckdb_threads": 1,
            "duckdb_memory_limit": "1GB",
            "clickhouse": CH_SETTINGS,
            "postgresql_parallel_workers": 0,
            "postgresql_jit": "off",
        },
        "limitations": [
            "Reconstructed experimental tables.",
            "ClickHouse physical layouts may differ "
            "from the primary benchmark.",
            "PostgreSQL text and JSON plans use "
            "separate executions.",
            "Diagnostic execution times are not "
            "primary benchmark measurements.",
            "ClickHouse read counters cover all "
            "participating relations.",
            "PostgreSQL parent buffer counters "
            "include descendant activity.",
        ],
    }

    metadata_path = output / "metadata.json"
    write_json(metadata_path, metadata)

    accumulated = {
        "integrity": [],
        "cardinalities": [],
        "clickhouse_runtime": [],
        "postgresql_runtime": [],
        "postgresql_operators": [],
        "part_snapshots": [],
        "part_comparisons": [],
    }

    schemas = {}
    references = {}
    queries = []

    ch = None

    try:
        original_hashes, primary_hashes, primary_results = (
            load_reference()
        )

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
                    prefix="adb_join_plans_",
                    dir=str(ROOT / "data"),
                ) as temp:

                    for n in sizes:

                        result = capture_scale(
                            source, ch, pg, n,
                            original_hashes,
                            primary_hashes,
                            primary_results,
                            Path(temp), output,
                        )

                        for key in accumulated:
                            value = result[key]

                            if isinstance(value, list):
                                accumulated[key].extend(value)
                            else:
                                accumulated[key].append(value)

                        schemas[str(n)] = result["schemas"]
                        references[str(n)] = result["reference"]

                        queries.append(
                            f"-- {n:,} lineitems\n"
                            + result["query"].strip()
                            + ";\n"
                        )

                        for key, filename in (
                            ("integrity", "dataset_integrity.csv"),
                            ("cardinalities", "cardinalities.csv"),
                            ("clickhouse_runtime", "clickhouse_runtime.csv"),
                            ("postgresql_runtime", "postgresql_runtime.csv"),
                            ("postgresql_operators", "postgresql_operators.csv"),
                            ("part_comparisons", "clickhouse_layouts.csv"),
                        ):
                            write_csv(
                                output / filename,
                                accumulated[key],
                            )

                        write_json(
                            output / "clickhouse_parts.json",
                            accumulated["part_snapshots"],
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

        assert len(accumulated["integrity"]) == 3 * len(sizes)
        assert len(accumulated["cardinalities"]) == len(sizes)
        assert len(accumulated["clickhouse_runtime"]) == len(sizes)
        assert len(accumulated["postgresql_runtime"]) == len(sizes)
        assert len(accumulated["part_snapshots"]) == 6 * len(sizes)
        assert len(accumulated["part_comparisons"]) == 3 * len(sizes)

        metadata["plan_files"] = 6 * len(sizes)

        metadata["postgresql_operator_records"] = len(
            accumulated["postgresql_operators"]
        )

        metadata["layout_changes"] = sum(
            not r["layout_stable"]
            for r in accumulated["part_comparisons"]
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

    print("\nALL JOIN DIAGNOSTIC CHECKS PASSED.")
    print(f"Results saved in: {output}")


if __name__ == "__main__":
    main()
