"""Diagnose analytical query parallelism across three engines.

Diagnostic executions are separate from primary benchmark
measurements and use independently reconstructed datasets.

Configured parallelism does not establish actual worker
utilization or equivalent hardware resource allocation.
"""

import argparse
import csv
import json
import tempfile
import uuid

from datetime import datetime, timezone
from pathlib import Path

import duckdb

from benchmark_parallelism import (
    ROOT,
    SOURCE,
    SIZES,
    ENGINES,
    PARALLELISM,
    WORKLOADS,
    sha256,
    load_original_hashes,
    canonical_aggregate_results,
    validate_historical_relations,
    validate_historical_q3,
    build_queries,
    clickhouse_settings,
    configure_parallelism,
    execute_query,
    validate_result,
    wait_for_quiet_layout,
    require_stable_layout,
)

from benchmark_joins import (
    canonical_reference,
    configure_duckdb,
    create_duckdb_tables,
    validate_duckdb_tables,
    validate_materialized_hashes,
    make_table_names,
    connect_clickhouse,
    connect_postgresql,
    load_clickhouse_table,
    load_postgresql_table,
    validate_loaded_table,
    cleanup_tables,
    write_json,
    write_csv,
)

from capture_query_plans import (
    retrieve_clickhouse_log,
    walk_plan,
)

REFERENCE = (
    ROOT / "results" / "parallelism"
    / "20261213T115239_777119Z"
)

OUTPUT_ROOT = (
    ROOT / "results" / "parallelism_plans"
)


def load_reference():
    """Verify the definitive primary benchmark."""

    metadata = json.loads(
        (REFERENCE / "metadata.json").read_text()
    )

    assert metadata["status"] == "complete"
    assert metadata["sizes"] == list(SIZES)
    assert metadata["completed_sizes"] == list(SIZES)
    assert metadata["total_configurations"] == 72
    assert metadata["total_executions"] == 432
    assert metadata["measured_executions"] == 360

    for category in (
        "reference_sha256",
        "implementation_sha256",
    ):
        for filename, digest in (
            metadata[category].items()
        ):
            assert sha256(ROOT / filename) == digest, (
                filename
            )

    with (REFERENCE / "dataset_integrity.csv").open() as f:
        integrity = list(csv.DictReader(f))

    hashes = {
        (int(r["rows"]), r["table"]):
            r["canonical_sha256"]
        for r in integrity
    }

    assert len(hashes) == 6

    results = json.loads(
        (REFERENCE / "validated_results.json").read_text()
    )

    assert set(results) == {
        str(n) for n in SIZES
    }

    return metadata, hashes, results


def validate_primary_reference(
    n, hashes, expected, primary_hashes, primary_results
):
    """Compare reconstructed data with primary evidence."""

    for logical, digest in hashes.items():

        assert digest == primary_hashes[
            (n, logical)
        ]

    normalized = json.loads(
        json.dumps(expected, default=str)
    )

    assert normalized == primary_results[str(n)]

    print(
        "  Definitive benchmark equality: PASS",
        flush=True,
    )


def diagnostic_name(engine, n, workload, p):

    assert engine in ENGINES
    assert n in SIZES
    assert workload in WORKLOADS
    assert p in PARALLELISM

    return (
        f"{engine.lower()}_{n}_"
        f"{workload.lower()}_p{p}"
    )


def write_plan(path, rows):
    """Preserve native plan text."""

    path.write_text(
        "\n".join(
            str(row[-1]) for row in rows
        ) + "\n"
    )


def capture_postgresql(
    con, ch, pg, n, workload, p,
    query, expected, output
):
    """Capture actual PostgreSQL parallel plan evidence."""

    engine = "PostgreSQL"

    configure_parallelism(
        con, pg, engine, p
    )

    name = diagnostic_name(
        engine, n, workload, p
    )

    result = execute_query(
        con, ch, pg, engine, query, p
    )

    validate_result(
        result, expected, workload, n, name
    )

    plan = pg.execute(
        "EXPLAIN (ANALYZE, BUFFERS, VERBOSE, "
        f"SETTINGS, FORMAT JSON) {query}"
    ).fetchone()[0]

    if isinstance(plan, str):
        plan = json.loads(plan)

    assert len(plan) == 1

    document = plan[0]
    root = document["Plan"]

    assert root["Actual Rows"] == len(expected)

    write_json(
        output / f"{name}_analyze.json",
        plan,
    )

    nodes = list(walk_plan(root))

    gathers = [
        node for node in nodes
        if node["Node Type"] in (
            "Gather", "Gather Merge"
        )
    ]

    planned = [
        node.get("Workers Planned", 0)
        for node in gathers
    ]

    launched = [
        node.get("Workers Launched", 0)
        for node in gathers
    ]

    for planned_count, launched_count in zip(
        planned, launched
    ):
        assert 0 <= launched_count <= planned_count
        assert planned_count <= p - 1

    if p == 1:
        assert not gathers

    parallel_nodes = [
        node for node in nodes
        if node.get("Parallel Aware", False)
    ]

    scans = [
        node for node in nodes
        if "Relation Name" in node
        and "Scan" in node["Node Type"]
    ]

    joins = [
        node for node in nodes
        if "Join Type" in node
    ]

    operators = [
        {
            "rows": n,
            "query": workload,
            "parallelism": p,
            "operator_index": i,
            "operator": node["Node Type"],
            "parallel_aware": node.get(
                "Parallel Aware", False
            ),
            "workers_planned": node.get(
                "Workers Planned"
            ),
            "workers_launched": node.get(
                "Workers Launched"
            ),
            "actual_rows_per_loop": node.get(
                "Actual Rows"
            ),
            "actual_loops": node.get(
                "Actual Loops"
            ),
            "actual_total_time_ms": node.get(
                "Actual Total Time"
            ),
            "worker_details": json.dumps(
                node.get("Workers", [])
            ),
        }
        for i, node in enumerate(nodes)
    ]

    summary = {
        "rows": n,
        "query": workload,
        "engine": engine,
        "parallelism": p,
        "configured_worker_limit": p - 1,
        "gather_count": len(gathers),
        "max_workers_planned": max(
            planned, default=0
        ),
        "max_workers_launched": max(
            launched, default=0
        ),
        "gather_workers_planned": json.dumps(
            planned
        ),
        "gather_workers_launched": json.dumps(
            launched
        ),
        "parallel_aware_operator_count":
            len(parallel_nodes),
        "parallel_aware_operators": json.dumps([
            node["Node Type"]
            for node in parallel_nodes
        ]),
        "scan_operators": json.dumps([
            node["Node Type"] for node in scans
        ]),
        "join_operators": json.dumps([
            node["Node Type"] for node in joins
        ]),
        "root_operator": root["Node Type"],
        "operator_count": len(nodes),
        "planning_time_ms": document.get(
            "Planning Time"
        ),
        "execution_time_ms": document.get(
            "Execution Time"
        ),
        "shared_hit_blocks": root.get(
            "Shared Hit Blocks", 0
        ),
        "shared_read_blocks": root.get(
            "Shared Read Blocks", 0
        ),
        "temp_read_blocks": root.get(
            "Temp Read Blocks", 0
        ),
        "temp_written_blocks": root.get(
            "Temp Written Blocks", 0
        ),
        "result_rows": root["Actual Rows"],
        "validation": "PASS",
    }

    return summary, operators


def capture_clickhouse(
    con, ch, pg, n, workload, p,
    query, expected, output
):
    """Capture ClickHouse pipeline and runtime evidence."""

    engine = "ClickHouse"

    configure_parallelism(
        con, pg, engine, p
    )

    name = diagnostic_name(
        engine, n, workload, p
    )

    settings = clickhouse_settings(p)

    pipeline = ch.query(
        f"EXPLAIN PIPELINE {query}",
        settings=settings,
    ).result_rows

    assert pipeline

    write_plan(
        output / f"{name}_pipeline.txt",
        pipeline,
    )

    tag = (
        f"adb_parallel_plan_{n}_{workload}_"
        f"{p}_{uuid.uuid4().hex}"
    )

    result = ch.query(
        query,
        settings={
            **settings,
            "log_queries": 1,
            "log_profile_events": 1,
            "log_comment": tag,
        },
    ).result_rows

    validate_result(
        result, expected, workload, n, name
    )

    record = retrieve_clickhouse_log(
        ch, tag
    )

    assert record["log_comment"] == tag
    assert record["result_rows"] == len(expected)
    assert record["query_cache_usage"] == "None"

    write_json(
        output / f"{name}_query_log.json",
        record,
    )

    events = record["ProfileEvents"]

    return {
        "rows": n,
        "query": workload,
        "engine": engine,
        "parallelism": p,
        "configured_max_threads": p,
        "peak_threads_usage": record[
            "peak_threads_usage"
        ],
        "query_id": record["query_id"],
        "query_duration_ms": record[
            "query_duration_ms"
        ],
        "read_rows": record["read_rows"],
        "read_bytes": record["read_bytes"],
        "memory_usage": record["memory_usage"],
        "result_rows": record["result_rows"],
        "query_cache_usage": record[
            "query_cache_usage"
        ],
        "selected_rows": events.get(
            "SelectedRows"
        ),
        "selected_parts": events.get(
            "SelectedParts"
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
        "user_time_microseconds": events.get(
            "UserTimeMicroseconds"
        ),
        "system_time_microseconds": events.get(
            "SystemTimeMicroseconds"
        ),
        "validation": "PASS",
    }


def capture_duckdb(
    con, ch, pg, n, workload, p,
    query, expected, output
):
    """Capture DuckDB operator and profiling evidence."""

    engine = "DuckDB"

    configure_parallelism(
        con, pg, engine, p
    )

    name = diagnostic_name(
        engine, n, workload, p
    )

    plan = con.execute(
        f"EXPLAIN ANALYZE {query}"
    ).fetchall()

    assert plan

    write_plan(
        output / f"{name}_analyze.txt",
        plan,
    )

    profile_path = (
        output / f"{name}_profile.json"
    ).resolve()

    escaped_path = str(profile_path).replace(
        "'", "''"
    )

    assert not profile_path.exists()

    con.execute(
        f"SET profiling_output = '{escaped_path}'"
    )

    try:

        con.execute(
            "SET enable_profiling = 'json'"
        )

        result = con.execute(query).fetchall()

    finally:

        con.execute(
            "PRAGMA disable_profiling"
        )

    validate_result(
        result, expected, workload, n, name
    )

    assert profile_path.exists()

    profile = json.loads(
        profile_path.read_text()
    )

    assert profile["rows_returned"] == len(expected)
    assert profile["latency"] > 0
    assert profile["cpu_time"] >= 0
    assert profile["children"]

    operators = []

    def visit(node, path, parent):

        operators.append({
            "rows": n,
            "query": workload,
            "parallelism": p,
            "operator_id": path,
            "parent_id": parent,
            "operator": node.get(
                "operator_name", ""
            ).strip(),
            "operator_type": node.get(
                "operator_type"
            ),
            "operator_cardinality": node.get(
                "operator_cardinality"
            ),
            "operator_rows_scanned": node.get(
                "operator_rows_scanned"
            ),
            "operator_timing_seconds": node.get(
                "operator_timing"
            ),
            "cpu_time_seconds": node.get(
                "cpu_time"
            ),
            "cumulative_rows_scanned": node.get(
                "cumulative_rows_scanned"
            ),
            "result_set_size": node.get(
                "result_set_size"
            ),
            "extra_info": json.dumps(
                node.get("extra_info", {})
            ),
        })

        for i, child in enumerate(
            node.get("children", [])
        ):

            visit(
                child,
                f"{path}.{i}",
                path,
            )

    for i, child in enumerate(
        profile["children"]
    ):

        visit(child, str(i), "")

    assert operators

    scans = [
        r for r in operators
        if "SCAN" in r["operator_type"]
    ]

    summary = {
        "rows": n,
        "query": workload,
        "engine": engine,
        "parallelism": p,
        "configured_threads": p,
        "actual_threads": None,
        "actual_threads_available": False,
        "latency_seconds": profile["latency"],
        "cpu_time_seconds": profile["cpu_time"],
        "blocked_thread_time_seconds":
            profile.get("blocked_thread_time"),
        "system_peak_buffer_memory":
            profile.get("system_peak_buffer_memory"),
        "system_peak_temp_dir_size":
            profile.get("system_peak_temp_dir_size"),
        "total_bytes_read":
            profile.get("total_bytes_read"),
        "total_bytes_written":
            profile.get("total_bytes_written"),
        "cumulative_rows_scanned":
            profile.get("cumulative_rows_scanned"),
        "cumulative_cardinality":
            profile.get("cumulative_cardinality"),
        "operator_count": len(operators),
        "scan_count": len(scans),
        "scan_operators": json.dumps([
            r["operator"] for r in scans
        ]),
        "result_rows": profile["rows_returned"],
        "validation": "PASS",
    }

    return summary, operators


def capture_duckdb_row_groups(con, n, names):

    records = []

    for logical, table in names.items():

        row_groups = con.execute("""
            SELECT DISTINCT row_group_id
            FROM pragma_storage_info(?)
            ORDER BY row_group_id
        """, [table]).fetchall()

        assert row_groups

        records.append({
            "rows": n,
            "relation": logical,
            "physical_table": table,
            "row_group_count": len(row_groups),
            "row_group_ids": json.dumps([
                row[0] for row in row_groups
            ]),
        })

    return records


def capture_scale(
    source, ch, pg, n, original_hashes,
    primary_hashes, primary_results,
    work_dir, output
):

    names = make_table_names()

    created_ch = []
    created_pg = []

    integrity = []
    layouts = []
    ddb_runtime = []
    ddb_operators = []
    ch_runtime = []
    pg_runtime = []
    pg_operators = []

    print(
        f"\n===== DIAGNOSTICS: {n:,} LINEITEMS =====",
        flush=True,
    )

    hashes, q3_expected = canonical_reference(
        source, n, original_hashes
    )

    validate_historical_relations(n, hashes)

    validate_historical_q3(n, q3_expected)

    expected = canonical_aggregate_results(
        source, n
    )

    expected["Q3"] = q3_expected

    validate_primary_reference(
        n, hashes, expected,
        primary_hashes, primary_results,
    )

    db_path = work_dir / f"diagnostics_{n}.duckdb"

    try:

        with duckdb.connect(str(db_path)) as con:

            configure_duckdb(con)

            # Restore serial PostgreSQL setup settings.
            configure_parallelism(
                con, pg, "PostgreSQL", 1
            )

            source_path = str(SOURCE).replace(
                "'", "''"
            )

            con.execute(
                f"ATTACH '{source_path}' "
                "AS canonical (READ_ONLY)"
            )

            create_duckdb_tables(
                con, n, names
            )

            con.execute("DETACH canonical")

            counts = validate_duckdb_tables(
                con, n, names
            )

            validate_materialized_hashes(
                con, names, hashes
            )

            for logical, table in names.items():

                print(
                    f"Loading {logical}: "
                    f"{counts[logical]:,} rows",
                    flush=True,
                )

                load_clickhouse_table(
                    con, ch, table,
                    logical, created_ch,
                )

                load_postgresql_table(
                    con, pg, table,
                    logical, created_pg,
                )

                record = validate_loaded_table(
                    con, ch, pg, table,
                    logical, counts[logical],
                )

                assert (
                    record["duckdb_sha256"]
                    == hashes[logical]
                )

                integrity.append({
                    "rows": n,
                    **record,
                    "canonical_sha256":
                        hashes[logical],
                })

            row_groups = capture_duckdb_row_groups(
                con, n, names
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
                "stage": "before_diagnostics",
                "parts": initial,
            })

            for workload in WORKLOADS:

                require_stable_layout(
                    ch, names, initial,
                    f"Before {workload}",
                )

                query = queries[workload]
                reference = expected[workload]

                for p in PARALLELISM:

                    print(
                        f"{n:,} / {workload} / p={p}",
                        flush=True,
                    )

                    summary, operators = (
                        capture_duckdb(
                            con, ch, pg, n,
                            workload, p, query,
                            reference, output,
                        )
                    )

                    ddb_runtime.append(summary)
                    ddb_operators.extend(operators)

                    print("  DuckDB: PASS")

                    ch_runtime.append(
                        capture_clickhouse(
                            con, ch, pg, n,
                            workload, p, query,
                            reference, output,
                        )
                    )

                    print("  ClickHouse: PASS")

                    summary, operators = (
                        capture_postgresql(
                            con, ch, pg, n,
                            workload, p, query,
                            reference, output,
                        )
                    )

                    pg_runtime.append(summary)
                    pg_operators.extend(operators)

                    print("  PostgreSQL: PASS")

                snapshot = require_stable_layout(
                    ch, names, initial,
                    f"After {workload}",
                )

                layouts.append({
                    "rows": n,
                    "stage": f"after_{workload}",
                    "parts": snapshot,
                })

            assert len(ddb_runtime) == 12
            assert len(ch_runtime) == 12
            assert len(pg_runtime) == 12
            assert len(integrity) == 3
            assert len(row_groups) == 3
            assert len(layouts) == 4

            return {
                "integrity": integrity,
                "layouts": layouts,
                "row_groups": row_groups,
                "duckdb_runtime": ddb_runtime,
                "duckdb_operators": ddb_operators,
                "clickhouse_runtime": ch_runtime,
                "postgresql_runtime": pg_runtime,
                "postgresql_operators": pg_operators,
                "references": expected,
                "queries": queries,
            }

    finally:

        cleanup_tables(
            ch, pg,
            created_ch, created_pg,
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

    output = OUTPUT_ROOT / stamp

    output.mkdir(
        parents=True,
        exist_ok=False,
    )

    metadata_path = output / "metadata.json"

    metadata = {
        "status": "incomplete",
        "timestamp_utc": stamp,
        "sizes": sizes,
        "completed_sizes": [],
        "workloads": list(WORKLOADS),
        "engines": list(ENGINES),
        "parallelism": list(PARALLELISM),
        "diagnostic_only": True,
        "primary_timings_replaced": False,
        "primary_reference": str(
            REFERENCE.relative_to(ROOT)
        ),
        "physical_tables_reconstructed": True,
        "reference_sha256": {},
        "implementation_sha256": {},
        "limitations": [
            "Diagnostic executions are separate "
            "from primary timing measurements.",
            "Physical tables are reconstructed.",
            "ClickHouse natural part layouts may "
            "differ from the primary benchmark.",
            "Configured parallelism does not "
            "establish actual resource utilization.",
            "DuckDB actual active thread count "
            "is unavailable in the tested profile.",
            "PostgreSQL maximum launched workers "
            "is a per-Gather statistic.",
            "ClickHouse peak threads may include "
            "additional execution threads.",
            "Instrumentation adds overhead.",
            "Single diagnostic observations are "
            "not statistical timing estimates.",
        ],
    }

    write_json(metadata_path, metadata)

    csv_outputs = {
        "integrity": "dataset_integrity.csv",
        "row_groups": "duckdb_row_groups.csv",
        "duckdb_runtime": "duckdb_runtime.csv",
        "duckdb_operators": "duckdb_operators.csv",
        "clickhouse_runtime": "clickhouse_runtime.csv",
        "postgresql_runtime": "postgresql_runtime.csv",
        "postgresql_operators":
            "postgresql_operators.csv",
    }

    accumulated = {
        key: [] for key in csv_outputs
    }

    layouts = []
    references = {}
    queries = []

    ch = None

    try:

        primary, primary_hashes, primary_results = (
            load_reference()
        )

        original_hashes = load_original_hashes()

        for filename in (
            "metadata.json",
            "raw.csv",
            "summary.csv",
            "dataset_integrity.csv",
            "dataset_cardinalities.csv",
            "validated_results.json",
            "physical_layouts.json",
            "configuration.json",
            "queries.sql",
            "schemas.json",
            "background_activity.json",
        ):

            path = REFERENCE / filename

            metadata["reference_sha256"][
                str(path.relative_to(ROOT))
            ] = sha256(path)

        implementations = set(
            primary["implementation_sha256"]
        )

        implementations.update({
            "scripts/capture_parallelism_plans.py",
            "scripts/capture_query_plans.py",
        })

        for filename in sorted(implementations):

            metadata["implementation_sha256"][
                filename
            ] = sha256(ROOT / filename)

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

                assert (
                    metadata["versions"]
                    == primary["versions"]
                )

                write_json(
                    metadata_path, metadata
                )

                with tempfile.TemporaryDirectory(
                    prefix="adb_parallel_plans_",
                    dir=str(ROOT / "data"),
                ) as temp:

                    for n in sizes:

                        result = capture_scale(
                            source, ch, pg, n,
                            original_hashes,
                            primary_hashes,
                            primary_results,
                            Path(temp),
                            output,
                        )

                        for key, filename in (
                            csv_outputs.items()
                        ):

                            accumulated[key].extend(
                                result[key]
                            )

                            write_csv(
                                output / filename,
                                accumulated[key],
                            )

                        layouts.extend(
                            result["layouts"]
                        )

                        references[str(n)] = (
                            result["references"]
                        )

                        for workload, query in (
                            result["queries"].items()
                        ):

                            queries.append(
                                f"-- {n} / {workload}\n"
                                + query.strip()
                                + ";\n"
                            )

                        write_json(
                            output / "physical_layouts.json",
                            layouts,
                        )

                        write_json(
                            output / "validated_results.json",
                            references,
                        )

                        (output / "queries.sql").write_text(
                            "\n".join(queries)
                        )

                        metadata["completed_sizes"].append(n)

                        write_json(
                            metadata_path, metadata
                        )

        configurations = len(sizes) * 3 * 3 * 4

        for key in (
            "duckdb_runtime",
            "clickhouse_runtime",
            "postgresql_runtime",
        ):

            assert len(accumulated[key]) == (
                configurations // 3
            )

        assert len(accumulated["integrity"]) == (
            len(sizes) * 3
        )

        assert len(accumulated["row_groups"]) == (
            len(sizes) * 3
        )

        assert len(layouts) == len(sizes) * 4

        plan_files = (
            list(output.glob("*_analyze.txt"))
            + list(output.glob("*_analyze.json"))
            + list(output.glob("*_profile.json"))
            + list(output.glob("*_pipeline.txt"))
            + list(output.glob("*_query_log.json"))
        )

        assert len(plan_files) == len(sizes) * 60

        metadata["diagnostic_configurations"] = (
            configurations
        )

        metadata["plan_and_profile_files"] = (
            len(plan_files)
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

    print("\n===== DIAGNOSTIC COVERAGE =====")
    print("Configurations:", configurations)
    print("Plan/profile files:", len(plan_files))

    print("\nALL PARALLELISM DIAGNOSTICS PASSED.")
    print(f"Results saved in: {output}")


if __name__ == "__main__":
    main()
