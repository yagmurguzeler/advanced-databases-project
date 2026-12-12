"""Measure physical storage for the existing TPC-H-derived subsets.

DuckDB: incremental standalone database file size after checkpoint.
ClickHouse: active MergeTree part files.
PostgreSQL: total relation size, including auxiliary storage and indexes.

These are engine-specific storage footprints, not identical measures
of compressed payload size.
"""

import csv
import json
import os
import platform
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import clickhouse_connect
import duckdb
import psycopg

from run_scaling import row_digest


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "data/tpch_scaling.duckdb"
OUTPUT = ROOT / "results/storage"

SIZES = (1000, 10000, 100000, 1000000)
ORDER = "l_orderkey, l_linenumber"

REFERENCE = ROOT / (
    "results/scaling_20261211T130700_729251Z_metadata.json"
)


def write_csv(path, rows):
    if not rows:
        raise ValueError(f"No records for {path}")

    with path.open("w", newline="") as f:
        writer = csv.DictWriter(
            f, fieldnames=list(rows[0])
        )
        writer.writeheader()
        writer.writerows(rows)


def query_dicts(client, query):
    result = client.query(query)

    return [
        dict(zip(result.column_names, row))
        for row in result.result_rows
    ]


def duckdb_storage(n, temp, expected_digest):
    table = f"scale_lineitem_{n}"
    target = Path(temp) / f"storage_{n}.duckdb"
    source_literal = str(SOURCE).replace("'", "''")

    with duckdb.connect(str(target)) as con:
        con.execute("CHECKPOINT")

    empty_bytes = target.stat().st_size

    with duckdb.connect(str(target)) as con:
        con.execute("SET threads = 1")
        con.execute("SET memory_limit = '1GB'")

        con.execute(
            f"ATTACH '{source_literal}' "
            "AS source_db (READ_ONLY)"
        )

        con.execute(f"""
            CREATE TABLE {table} AS
            SELECT *
            FROM source_db.main.{table}
            ORDER BY {ORDER}
        """)

        con.execute("DETACH source_db")
        con.execute("CHECKPOINT")

    file_bytes = target.stat().st_size
    incremental_bytes = file_bytes - empty_bytes

    assert incremental_bytes > 0
    assert not Path(str(target) + ".wal").exists()

    with duckdb.connect(
        str(target), read_only=True
    ) as con:

        actual_rows = con.execute(
            f"SELECT count(*) FROM {table}"
        ).fetchone()[0]

        assert actual_rows == n

        cursor = con.execute(
            f"SELECT * FROM {table} ORDER BY {ORDER}"
        )

        def batches():
            while True:
                batch = cursor.fetchmany(10000)
                if not batch:
                    break
                yield from batch

        digest = row_digest(batches())

        assert digest == expected_digest, (
            f"DuckDB checksum mismatch: {n}"
        )

        cursor = con.execute("PRAGMA database_size")
        allocation = dict(zip(
            [c[0] for c in cursor.description],
            cursor.fetchone()
        ))

        info = con.execute(f"""
            SELECT
                row_group_id,
                block_id,
                additional_block_ids,
                persistent
            FROM pragma_storage_info('{table}')
        """).fetchall()

        primary = {
            block
            for _, block, _, _ in info
            if block is not None and block >= 0
        }

        additional = {
            block
            for _, _, blocks, _ in info
            for block in (blocks or [])
            if block >= 0
        }

        assert all(row[3] for row in info)

        compression = con.execute(f"""
            SELECT
                column_name,
                segment_type,
                compression,
                count(*) AS segments,
                sum(count) AS segment_values
            FROM pragma_storage_info('{table}')
            GROUP BY
                column_name,
                segment_type,
                compression
            ORDER BY
                column_name,
                segment_type,
                compression
        """).fetchall()

    detail = {
        "rows": n,
        "empty_database_bytes": empty_bytes,
        "standalone_file_bytes": file_bytes,
        "incremental_bytes": incremental_bytes,
        "block_size": allocation["block_size"],
        "total_blocks": allocation["total_blocks"],
        "used_blocks": allocation["used_blocks"],
        "free_blocks": allocation["free_blocks"],
        "row_groups": len({r[0] for r in info}),
        "segments": len(info),
        "primary_blocks": len(primary),
        "additional_blocks": len(additional),
        "unique_referenced_blocks": len(
            primary | additional
        ),
        "sha256": digest,
    }

    compression_rows = [
        {
            "rows": n,
            "column": column,
            "segment_type": segment_type,
            "compression": method,
            "segments": segments,
            "segment_values": values,
        }
        for column, segment_type, method,
            segments, values in compression
    ]

    return incremental_bytes, detail, compression_rows


def clickhouse_storage(ch, n):
    table = f"scale_lineitem_{n}"

    parts = query_dicts(ch, f"""
        SELECT
            name,
            part_type,
            rows,
            bytes_on_disk,
            data_compressed_bytes,
            data_uncompressed_bytes,
            marks_bytes
        FROM system.parts
        WHERE database = currentDatabase()
          AND table = '{table}'
          AND active = 1
        ORDER BY name
    """)

    assert sum(p["rows"] for p in parts) == n

    disk_bytes = sum(
        p["bytes_on_disk"] for p in parts
    )

    compressed = sum(
        p["data_compressed_bytes"] for p in parts
    )

    uncompressed = sum(
        p["data_uncompressed_bytes"] for p in parts
    )

    wide_rows = sum(
        p["rows"] for p in parts
        if p["part_type"] == "Wide"
    )

    compact_rows = sum(
        p["rows"] for p in parts
        if p["part_type"] == "Compact"
    )

    assert wide_rows + compact_rows == n

    detail = {
        "rows": n,
        "active_parts": len(parts),
        "wide_parts": sum(
            p["part_type"] == "Wide" for p in parts
        ),
        "compact_parts": sum(
            p["part_type"] == "Compact" for p in parts
        ),
        "wide_rows": wide_rows,
        "compact_rows": compact_rows,
        "disk_bytes": disk_bytes,
        "compressed_bytes": compressed,
        "uncompressed_bytes": uncompressed,
        "marks_bytes": sum(
            p["marks_bytes"] for p in parts
        ),
        "compression_ratio": uncompressed / compressed,
        "column_statistics_coverage": wide_rows / n,
    }

    # Restrict column statistics to the exact Wide parts
    # observed in the table-level snapshot.
    wide_names = [
        p["name"] for p in parts
        if p["part_type"] == "Wide"
    ]

    columns = []

    if wide_names:
        names = ", ".join(
            "'" + name.replace("'", "''") + "'"
            for name in wide_names
        )

        records = query_dicts(ch, f"""
            SELECT
                column,
                type,
                sum(rows) AS represented_rows,
                sum(column_data_compressed_bytes)
                    AS compressed_bytes,
                sum(column_data_uncompressed_bytes)
                    AS uncompressed_bytes,
                sum(column_marks_bytes) AS marks_bytes
            FROM system.parts_columns
            WHERE database = currentDatabase()
              AND table = '{table}'
              AND active = 1
              AND part_type = 'Wide'
              AND name IN ({names})
            GROUP BY column, type
            ORDER BY column
        """)

        if len(records) != 16:
            raise RuntimeError(
                f"Unexpected column count for {table}"
            )

        for record in records:
            assert record["represented_rows"] == wide_rows

            compressed_bytes = record["compressed_bytes"]

            assert compressed_bytes > 0

            columns.append({
                "rows": n,
                "part_type": "Wide",
                **record,
                "coverage": wide_rows / n,
                "compression_ratio": (
                    record["uncompressed_bytes"]
                    / compressed_bytes
                ),
            })

    # Detect background merges during collection.
    after = ch.query(f"""
        SELECT name
        FROM system.parts
        WHERE database = currentDatabase()
          AND table = '{table}'
          AND active = 1
        ORDER BY name
    """).result_rows

    if [r[0] for r in after] != [
        p["name"] for p in parts
    ]:
        raise RuntimeError(
            f"Active parts changed for {table}. "
            "Wait for background merges and rerun."
        )

    part_rows = [
        {"dataset_rows": n, **part}
        for part in parts
    ]

    return disk_bytes, detail, columns, part_rows


def postgres_storage(pg, n):
    table = f"scale_lineitem_{n}"

    actual_rows, avg_row = pg.execute(f"""
        SELECT count(*), avg(pg_column_size(t))
        FROM {table} AS t
    """).fetchone()

    assert actual_rows == n

    heap, table_bytes, indexes, total = pg.execute("""
        SELECT
            pg_relation_size(%s::regclass),
            pg_table_size(%s::regclass),
            pg_indexes_size(%s::regclass),
            pg_total_relation_size(%s::regclass)
    """, (table,) * 4).fetchone()

    assert indexes == 0, (
        f"Unexpected indexes on {table}"
    )

    block_size = int(
        pg.execute("SHOW block_size").fetchone()[0]
    )

    detail = {
        "rows": n,
        "main_heap_bytes": heap,
        "table_bytes": table_bytes,
        "index_bytes": indexes,
        "total_bytes": total,
        "block_size": block_size,
        "heap_pages": heap // block_size,
        "avg_composite_row_bytes": float(avg_row),
    }

    return total, detail


def main():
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
        "sizes": list(SIZES),
        "reference_metadata": str(
            REFERENCE.relative_to(ROOT)
        ),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "processor": platform.processor(),
        "measurement_boundaries": {
            "DuckDB": (
                "Checkpointed standalone database file "
                "minus empty database baseline."
            ),
            "ClickHouse": (
                "Sum of bytes_on_disk for active parts."
            ),
            "PostgreSQL": (
                "pg_total_relation_size for unindexed "
                "benchmark relations."
            ),
        },
        "limitations": [
            "Engine-specific storage accounting boundaries.",
            "DuckDB includes allocation and metadata overhead.",
            "ClickHouse excludes inactive parts and WAL/logs.",
            "ClickHouse column statistics cover Wide parts only.",
            "PostgreSQL includes auxiliary relation storage.",
            "Storage differences cannot be attributed solely "
            "to column orientation.",
            "ClickHouse and PostgreSQL reuse previously "
            "checksum-validated benchmark tables; this script "
            "rechecks their row counts, not full digests.",
        ],
    }

    meta_path = output / "metadata.json"

    def save_metadata():
        meta_path.write_text(
            json.dumps(metadata, indent=2) + "\n"
        )

    save_metadata()

    summary = []
    duck_details = []
    duck_compression = []
    ch_details = []
    ch_columns = []
    ch_parts = []
    pg_details = []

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
        with psycopg.connect(
            host=os.environ.get("PGHOST", "localhost"),
            port=int(os.environ.get("PGPORT", "5433")),
            dbname=os.environ.get("PGDATABASE", "benchmark"),
            user=os.environ.get("PGUSER", "benchmark"),
            password=os.environ.get(
                "PGPASSWORD", "benchmark_local"
            ),
            autocommit=True,
        ) as pg, tempfile.TemporaryDirectory(
            prefix="adb_storage_"
        ) as temp:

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

            for n in SIZES:
                print(f"\n===== {n:,} ROWS =====")

                dbytes, detail, compression = duckdb_storage(
                    n, temp, reference["data_sha256"][str(n)]
                )

                duck_details.append(detail)
                duck_compression.extend(compression)

                cbytes, detail, columns, parts = (
                    clickhouse_storage(ch, n)
                )

                ch_details.append(detail)
                ch_columns.extend(columns)
                ch_parts.extend(parts)

                pbytes, detail = postgres_storage(pg, n)
                pg_details.append(detail)

                for engine, size in (
                    ("DuckDB", dbytes),
                    ("ClickHouse", cbytes),
                    ("PostgreSQL", pbytes),
                ):
                    summary.append({
                        "rows": n,
                        "engine": engine,
                        "storage_bytes": size,
                        "storage_mib": size / 1024**2,
                        "bytes_per_row": size / n,
                        "reduction_vs_postgresql_pct": (
                            100 * (1 - size / pbytes)
                        ),
                        "postgresql_size_ratio": (
                            pbytes / size
                        ),
                    })

                    print(
                        f"{engine:<12} "
                        f"{size / 1024**2:>9.3f} MiB "
                        f"{size / n:>9.3f} bytes/row"
                    )

    finally:
        ch.close()

    write_csv(output / "summary.csv", summary)
    write_csv(output / "duckdb_allocation.csv", duck_details)
    write_csv(
        output / "duckdb_compression.csv",
        duck_compression
    )
    write_csv(output / "clickhouse_storage.csv", ch_details)
    write_csv(output / "clickhouse_parts.csv", ch_parts)

    if ch_columns:
        write_csv(
            output / "clickhouse_columns.csv",
            ch_columns
        )

    write_csv(output / "postgresql_storage.csv", pg_details)

    metadata["status"] = "complete"
    save_metadata()

    print(f"\nResults saved to: {output}")


if __name__ == "__main__":
    main()
