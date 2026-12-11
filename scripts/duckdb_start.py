"""Small DuckDB-only TPC-H functional check; not the final comparison."""
import argparse
import csv
from pathlib import Path
from statistics import mean
from time import perf_counter

import duckdb


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scale", type=float, default=0.01)
    args = parser.parse_args()
    if not 0 < args.scale <= 1:
        parser.error("Starter scale must be greater than 0 and at most 1")
    target = Path(__file__).resolve().parents[1] / "results"
    target.mkdir(exist_ok=True)
    rows = []
    with duckdb.connect(":memory:") as con:
        extensions = target.parent / ".duckdb_extensions"
        extensions.mkdir(exist_ok=True)
        con.execute("SET extension_directory = ?", [str(extensions)])
        con.execute("SET threads = 2")
        con.execute("INSTALL tpch")
        con.execute("LOAD tpch")
        con.execute(f"CALL dbgen(sf={args.scale})")
        count = con.execute("SELECT count(*) FROM lineitem").fetchone()[0]
        if count == 0:
            raise RuntimeError("Dataset has no line items; increase scale")
        print(f"DuckDB {duckdb.__version__}; lineitem rows: {count}")
        for number in (1, 6):
            query = con.execute(
                "SELECT query FROM tpch_queries() WHERE query_nr = ?", [number]
            ).fetchone()[0]
            expected = None
            timings = []
            for run in range(6):
                start = perf_counter()
                result = con.execute(query).fetchall()
                elapsed = perf_counter() - start
                if expected is not None and result != expected:
                    raise RuntimeError(f"Q{number} changed across repetitions")
                expected = result
                timings.append(elapsed)
                rows.append([duckdb.__version__, args.scale, count, number,
                             run + 1, run == 0, elapsed])
            print(f"Q{number}: mean of 5 warm runs = {mean(timings[1:]):.6f}s")
    output = target / "duckdb_smoke.csv"
    with output.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["version", "scale_factor", "lineitem_rows", "query",
                         "run", "warmup", "seconds"])
        writer.writerows(rows)
    print(f"Saved {output}")


if __name__ == "__main__":
    main()
