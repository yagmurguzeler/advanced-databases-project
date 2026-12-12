"""Capture PostgreSQL indexed/unindexed UPDATE execution diagnostics."""

import argparse
import csv
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import duckdb
import psycopg

from benchmark_writes_fair import (
    BATCH,
    COMMENT,
    ORDER,
    SIZES,
    predicate,
)
from compare_three import assert_equal


ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / "data" / "tpch_scaling.duckdb"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def walk_plan(node):
    yield node

    for child in node.get("Plans", []):
        yield from walk_plan(child)


def relation_sizes(pg, table):
    row = pg.execute(
        """
        SELECT
            pg_relation_size(%s::regclass),
            pg_indexes_size(%s::regclass),
            pg_total_relation_size(%s::regclass)
        """,
        (table, table, table),
    ).fetchone()

    return {
        "heap_bytes": row[0],
        "index_bytes": row[1],
        "total_bytes": row[2],
    }


def capture_one(pg, con, n, indexed, output):
    base = f"scale_lineitem_{n}"
    variant = "indexed" if indexed else "unindexed"

    scratch = f"upd_diag_{uuid4().hex[:16]}"
    label = f"{n}_{variant}"

    created = False

    selected = con.execute(
        f"SELECT * FROM {base} "
        f"ORDER BY {ORDER} LIMIT {BATCH}"
    ).fetchall()

    names = [
        row[0]
        for row in con.execute(
            f"DESCRIBE {base}"
        ).fetchall()
    ]

    require(len(selected) == BATCH, "Missing update targets")

    condition = predicate(selected)

    expected = [
        tuple(
            COMMENT if name == "l_comment" else value
            for name, value in zip(names, row)
        )
        for row in selected
    ]

    try:
        pg.execute(
            f"CREATE TABLE {scratch} AS "
            f"SELECT * FROM {base}"
        )
        created = True

        if indexed:
            pg.execute(
                f"CREATE INDEX ON {scratch} "
                "(l_orderkey, l_linenumber)"
            )

        pg.execute(f"ANALYZE {scratch}")

        before = relation_sizes(pg, scratch)

        require(
            (before["index_bytes"] > 0) == indexed,
            "Unexpected index configuration",
        )

        count = pg.execute(
            f"SELECT COUNT(*) FROM {scratch}"
        ).fetchone()[0]

        require(count == n, "Unexpected initial row count")

        original = pg.execute(
            f"SELECT * FROM {scratch} "
            f"WHERE {condition} ORDER BY {ORDER}"
        ).fetchall()

        assert_equal(selected, original, label + " initial")

        update = (
            f"UPDATE {scratch} "
            f"SET l_comment = '{COMMENT}' "
            f"WHERE {condition}"
        )

        explain = (
            "EXPLAIN (ANALYZE, BUFFERS, WAL, "
            "VERBOSE, SETTINGS, FORMAT JSON) "
            + update
        )

        # EXPLAIN ANALYZE executes the UPDATE.
        # Execute exactly once on this fresh scratch table.
        result = pg.execute(explain).fetchone()[0]

        if isinstance(result, str):
            result = json.loads(result)

        document = result[0]
        root = document["Plan"]
        nodes = list(walk_plan(root))

        require(
            root["Node Type"] == "ModifyTable",
            "Expected a ModifyTable root",
        )

        actual = pg.execute(
            f"SELECT * FROM {scratch} "
            f"WHERE {condition} ORDER BY {ORDER}"
        ).fetchall()

        assert_equal(expected, actual, label + " updated")

        final_count = pg.execute(
            f"SELECT COUNT(*) FROM {scratch}"
        ).fetchone()[0]

        require(final_count == n, "Row count changed")

        updated_count = pg.execute(
            f"SELECT COUNT(*) FROM {scratch} "
            "WHERE l_comment = %s",
            (COMMENT,),
        ).fetchone()[0]

        require(
            updated_count == BATCH,
            f"Expected exactly {BATCH} updated comments",
        )

        after = relation_sizes(pg, scratch)

        scans = [
            node
            for node in nodes
            if node.get("Relation Name") == scratch
            and node["Node Type"] != "ModifyTable"
        ]

        require(scans, "No target relation scan found")

        index_nodes = [
            node for node in nodes
            if "Index" in node["Node Type"]
        ]

        # Root counters already include child activity.
        # Do not sum root and child buffer/WAL counters.
        summary = {
            "rows": n,
            "configuration": variant,
            "updated_rows": updated_count,
            "scan_types": "; ".join(
                node["Node Type"] for node in scans
            ),
            "index_node_types": "; ".join(sorted({
                node["Node Type"] for node in index_nodes
            })),
            "index_node_count": len(index_nodes),
            "estimated_scan_rows": sum(
                node.get("Plan Rows", 0)
                for node in scans
            ),
            "actual_scan_rows": sum(
                node.get("Actual Rows", 0)
                * node.get("Actual Loops", 1)
                for node in scans
            ),
            "rows_removed_by_filter": sum(
                node.get("Rows Removed by Filter", 0)
                * node.get("Actual Loops", 1)
                for node in scans
            ),
            "planning_ms": document.get("Planning Time"),
            "execution_ms": document.get("Execution Time"),
            "shared_hit_blocks": root.get(
                "Shared Hit Blocks", 0
            ),
            "shared_read_blocks": root.get(
                "Shared Read Blocks", 0
            ),
            "shared_dirtied_blocks": root.get(
                "Shared Dirtied Blocks", 0
            ),
            "shared_written_blocks": root.get(
                "Shared Written Blocks", 0
            ),
            "wal_records": root.get("WAL Records", 0),
            "wal_fpi": root.get("WAL FPI", 0),
            "wal_bytes": root.get("WAL Bytes", 0),
            "heap_bytes_before": before["heap_bytes"],
            "heap_bytes_after": after["heap_bytes"],
            "index_bytes_before": before["index_bytes"],
            "index_bytes_after": after["index_bytes"],
            "total_bytes_before": before["total_bytes"],
            "total_bytes_after": after["total_bytes"],
            "validation": "PASS",
        }

        (output / f"{label}_plan.json").write_text(
            json.dumps(result, indent=2) + "\n"
        )

        (output / f"{label}_query.sql").write_text(
            explain + ";\n"
        )

        print(
            f"{n:>10,} | {variant:9s} | "
            f"{summary['scan_types']} | "
            f"{summary['execution_ms']:.3f} ms | "
            f"validation PASS",
            flush=True,
        )

        return summary

    finally:
        if created:
            pg.execute(f"DROP TABLE {scratch}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)

    parser.add_argument(
        "--rows",
        nargs="+",
        type=int,
        choices=SIZES,
        default=list(SIZES),
    )

    args = parser.parse_args()
    sizes = sorted(set(args.rows))

    require(DATABASE.is_file(), "Missing DuckDB source")

    stamp = datetime.now(timezone.utc).strftime(
        "%Y%m%dT%H%M%S_%fZ"
    )

    output = ROOT / "results" / "postgresql_update_plans" / stamp
    output.mkdir(parents=True, exist_ok=False)

    metadata = {
        "status": "incomplete",
        "timestamp_utc": stamp,
        "sizes": sizes,
        "affected_rows": BATCH,
        "configurations": ["unindexed", "indexed"],
        "update_column": "l_comment",
        "update_value": COMMENT,
        "selection": "First 100 rows ordered by composite key",
        "repetitions": 1,
        "limitations": [
            "Single diagnostic execution per configuration.",
            "EXPLAIN instrumentation affects execution time.",
            "Execution Time is not client wall time.",
            "Commit latency is not separately measured.",
            "Buffer counters are not physical disk I/O.",
            "WAL counters exclude other transaction activity.",
            "Preparation and validation may warm caches.",
            "HOT update counts are not collected.",
        ],
    }

    meta_path = output / "metadata.json"

    def save_metadata():
        meta_path.write_text(
            json.dumps(metadata, indent=2) + "\n"
        )

    save_metadata()

    try:
        with duckdb.connect(
            str(DATABASE),
            read_only=True,
        ) as con, psycopg.connect(
            host=os.getenv("PGHOST", "localhost"),
            port=int(os.getenv("PGPORT", "5433")),
            dbname=os.getenv("PGDATABASE", "benchmark"),
            user=os.getenv("PGUSER", "benchmark"),
            password=os.getenv(
                "PGPASSWORD", "benchmark_local"
            ),
            autocommit=True,
            prepare_threshold=None,
            connect_timeout=10,
        ) as pg:

            con.execute("SET threads = 1")
            pg.execute("SET max_parallel_workers_per_gather = 0")
            pg.execute("SET jit = off")

            metadata["postgresql_version"] = pg.execute(
                "SELECT version()"
            ).fetchone()[0]

            metadata["duckdb_version"] = duckdb.__version__

            metadata["settings"] = {
                name: pg.execute(
                    "SELECT current_setting(%s)",
                    (name,),
                ).fetchone()[0]
                for name in [
                    "max_parallel_workers_per_gather",
                    "jit",
                    "enable_seqscan",
                    "enable_indexscan",
                    "enable_bitmapscan",
                    "block_size",
                    "fsync",
                    "synchronous_commit",
                    "full_page_writes",
                    "wal_compression",
                ]
            }

            summaries = []

            for n in sizes:
                for indexed in (False, True):
                    summaries.append(
                        capture_one(
                            pg, con, n, indexed, output
                        )
                    )

            require(
                len(summaries) == len(sizes) * 2,
                "Incomplete diagnostic coverage",
            )

            with (output / "summary.csv").open(
                "w", newline=""
            ) as file:
                writer = csv.DictWriter(
                    file,
                    fieldnames=list(summaries[0]),
                    lineterminator="\n",
                )
                writer.writeheader()
                writer.writerows(summaries)

            metadata["status"] = "complete"
            metadata["captured_plans"] = len(summaries)

    finally:
        save_metadata()

    print(f"\nResults: {output.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
