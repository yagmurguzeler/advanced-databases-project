"""Reproducible descriptive analysis of adapted TPC-H Q3."""

import hashlib
import itertools
import json
import math
from pathlib import Path
from collections import defaultdict
from datetime import datetime, timezone

from analyze_benchmark_statistics import (
    ROOT,
    SIZES,
    ENGINES,
    analyze,
    read_csv,
    write_csv,
    require,
)


SOURCE = (
    ROOT / "results" / "joins"
    / "20261213T000000_780600Z"
)

SPEC = (
    "multi_table_joins",
    str((SOURCE / "raw.csv").relative_to(ROOT)),
    "query",
    ("Q3",),
    ENGINES,
)

CV_THRESHOLD = 20

EXPECTED_RESULTS = {
    1000: 2,
    10000: 10,
    100000: 10,
    1000000: 10,
}


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, value):
    path.write_text(
        json.dumps(value, indent=2) + "\n"
    )


def validate_source():
    metadata = json.loads(
        (SOURCE / "metadata.json").read_text()
    )

    require(
        metadata["status"] == "complete",
        "Primary benchmark is incomplete",
    )

    records = read_csv(SOURCE / "raw.csv")

    require(
        len(records) == 72,
        "Expected 72 raw observations",
    )

    groups = defaultdict(list)

    for r in records:
        n = int(r["rows"])
        run = int(r["run"])

        require(n in SIZES, "Unexpected scale")
        require(run in range(1, 7), "Invalid run")
        require(r["query"] == "Q3", "Unexpected query")
        require(r["engine"] in ENGINES, "Unknown engine")
        require(r["validation"] == "PASS", "Invalid result")

        require(
            int(r["result_rows"]) == EXPECTED_RESULTS[n],
            "Unexpected Q3 result count",
        )

        groups[(n, run)].append(r)

    expected = set(
        itertools.product(SIZES, range(1, 7))
    )

    require(
        set(groups) == expected,
        "Missing scale/repetition combinations",
    )

    for (n, run), group in groups.items():
        ordered = sorted(
            group,
            key=lambda r: int(r["execution_position"]),
        )

        positions = [
            int(r["execution_position"])
            for r in ordered
        ]

        require(
            positions == [1, 2, 3],
            f"Invalid execution positions: {n}, {run}",
        )

        offset = (run - 1) % len(ENGINES)

        expected_order = (
            ENGINES[offset:] + ENGINES[:offset]
        )

        actual_order = tuple(
            r["engine"] for r in ordered
        )

        require(
            actual_order == expected_order,
            f"Engine rotation mismatch: {n}, {run}",
        )

    print("Primary benchmark metadata: PASS")
    print("All 72 result validations: PASS")
    print("All 24 engine rotation groups: PASS")

    return records


def validate_summary(rows):
    saved = {
        (int(r["rows"]), r["engine"]): r
        for r in read_csv(SOURCE / "summary.csv")
    }

    require(len(saved) == 12, "Invalid summary count")

    for r in rows:
        key = (r["rows"], r["engine"])
        original = saved[key]

        checks = {
            "mean_seconds": r["mean_ms"] / 1000,
            "median_seconds": r["median_ms"] / 1000,
            "stdev_seconds": r["stdev_ms"] / 1000,
            "min_seconds": r["min_ms"] / 1000,
            "max_seconds": r["max_ms"] / 1000,
            "cv_pct": r["cv_pct"],
        }

        for field, value in checks.items():
            require(
                math.isclose(
                    float(original[field]),
                    value,
                    rel_tol=1e-8,
                    abs_tol=1e-12,
                ),
                f"Summary mismatch: {key}, {field}",
            )

    print("All 72 summary statistic comparisons: PASS")


def scaling_growth(rows):
    lookup = {
        (r["rows"], r["engine"]): r
        for r in rows
    }

    intervals = list(zip(SIZES[:-1], SIZES[1:]))
    intervals.append((SIZES[0], SIZES[-1]))

    output = []

    for engine in ENGINES:
        for start, end in intervals:
            a = lookup[(start, engine)]
            b = lookup[(end, engine)]

            output.append({
                "engine": engine,
                "start_rows": start,
                "end_rows": end,
                "lineitem_growth": end / start,
                "start_mean_ms": a["mean_ms"],
                "end_mean_ms": b["mean_ms"],
                "mean_latency_growth":
                    b["mean_ms"] / a["mean_ms"],
                "start_median_ms": a["median_ms"],
                "end_median_ms": b["median_ms"],
                "median_latency_growth":
                    b["median_ms"] / a["median_ms"],
            })

    return output


def pairwise_comparisons(rows):
    lookup = {
        (r["rows"], r["engine"]): r
        for r in rows
    }

    pairs = (
        ("DuckDB", "PostgreSQL"),
        ("ClickHouse", "PostgreSQL"),
        ("DuckDB", "ClickHouse"),
    )

    output = []

    for n in SIZES:
        for engine, baseline in pairs:
            a = lookup[(n, engine)]
            b = lookup[(n, baseline)]

            output.append({
                "rows": n,
                "engine": engine,
                "baseline": baseline,
                "engine_mean_ms": a["mean_ms"],
                "baseline_mean_ms": b["mean_ms"],
                "mean_speedup":
                    b["mean_ms"] / a["mean_ms"],
                "mean_elapsed_time_reduction_pct":
                    100 * (1 - a["mean_ms"] / b["mean_ms"]),
                "engine_median_ms": a["median_ms"],
                "baseline_median_ms": b["median_ms"],
                "median_speedup":
                    b["median_ms"] / a["median_ms"],
                "median_elapsed_time_reduction_pct":
                    100 * (1 - a["median_ms"] / b["median_ms"]),
            })

    return output


def robustness_summary(rows):
    output = []

    for n in SIZES:
        subset = [
            r for r in rows
            if r["rows"] == n
        ]

        by_mean = sorted(
            subset,
            key=lambda r: r["mean_ms"],
        )

        by_median = sorted(
            subset,
            key=lambda r: r["median_ms"],
        )

        mean_order = [
            r["engine"] for r in by_mean
        ]

        median_order = [
            r["engine"] for r in by_median
        ]

        flagged = [
            r["engine"]
            for r in subset
            if r["cv_pct"] >= CV_THRESHOLD
        ]

        output.append({
            "rows": n,
            "configurations": len(subset),
            "measured_observations": sum(
                r["measured_runs"] for r in subset
            ),
            "mean_ranking": " > ".join(mean_order),
            "median_ranking": " > ".join(median_order),
            "rankings_match": mean_order == median_order,
            "mean_winner": mean_order[0],
            "median_winner": median_order[0],
            "high_cv_configurations": len(flagged),
            "high_cv_engines": "; ".join(flagged),
            "maximum_cv_pct": max(
                r["cv_pct"] for r in subset
            ),
        })

    return output


def main():
    import argparse

    parser = argparse.ArgumentParser(
        description=(
            "Analyze the saved multi-table Q3 benchmark "
            "using descriptive statistics."
        )
    )
    parser.parse_args()

    raw = validate_source()

    # Reuse the statistical conventions from Phase 6.
    rows = analyze(SPEC)

    require(len(rows) == 12, "Invalid configuration count")

    validate_summary(rows)

    growth = scaling_growth(rows)
    comparisons = pairwise_comparisons(rows)
    robustness = robustness_summary(rows)

    require(len(growth) == 12, "Invalid growth count")
    require(len(comparisons) == 12, "Invalid comparison count")
    require(len(robustness) == 4, "Invalid robustness count")

    measured = sum(r["measured_runs"] for r in rows)

    warmups = sum(
        r["warmup"] == "True"
        for r in raw
    )

    high_cv = sum(
        r["cv_pct"] >= CV_THRESHOLD
        for r in rows
    )

    matching = sum(
        r["rankings_match"]
        for r in robustness
    )

    require(measured == 60, "Invalid measured count")
    require(warmups == 12, "Invalid warmup count")
    require(measured + warmups == len(raw), "Count mismatch")

    stamp = datetime.now(timezone.utc).strftime(
        "%Y%m%dT%H%M%S_%fZ"
    )

    output = ROOT / "results" / "join_statistics" / stamp

    output.mkdir(parents=True, exist_ok=False)

    write_csv(
        output / "descriptive_statistics.csv",
        rows,
    )

    write_csv(
        output / "scaling_growth.csv",
        growth,
    )

    write_csv(
        output / "pairwise_comparisons.csv",
        comparisons,
    )

    write_csv(
        output / "robustness_summary.csv",
        robustness,
    )

    sources = [
        SOURCE / "raw.csv",
        SOURCE / "summary.csv",
        SOURCE / "metadata.json",
        SOURCE / "dataset_cardinalities.csv",
    ]

    metadata = {
        "status": "complete",
        "timestamp_utc": stamp,
        "experiment": "multi_table_joins",
        "query": "adapted TPC-H Q3",
        "source_directory": str(
            SOURCE.relative_to(ROOT)
        ),
        "source_sha256": {
            str(p.relative_to(ROOT)): sha256(p)
            for p in sources
        },
        "statistics_implementation":
            "scripts/analyze_benchmark_statistics.py",
        "statistics_implementation_sha256": sha256(
            ROOT / "scripts"
            / "analyze_benchmark_statistics.py"
        ),
        "analysis_entrypoint":
            str(Path(__file__).resolve().relative_to(ROOT)),
        "analysis_entrypoint_sha256": sha256(
            Path(__file__).resolve()
        ),
        "dataset_sizes": list(SIZES),
        "engines": list(ENGINES),
        "configurations": len(rows),
        "raw_observations": len(raw),
        "warmup_observations": warmups,
        "measured_observations": measured,
        "measured_runs_per_configuration": 5,
        "additional_exclusions": 0,
        "standard_deviation": "sample",
        "quartile_method": "inclusive linear interpolation",
        "cv_flag_threshold_pct": CV_THRESHOLD,
        "high_cv_configurations": high_cv,
        "matching_rankings": matching,
        "total_rankings": len(robustness),
        "speedup_definition":
            "baseline latency / evaluated engine latency",
        "elapsed_time_reduction_definition":
            "100 * (1 - evaluated latency / baseline latency)",
        "limitations": [
            "Descriptive statistics only.",
            "Five measured repetitions per configuration.",
            "No additional outlier exclusions.",
            "No statistical significance claims.",
            "Diagnostic execution times are not pooled.",
            "Scale refers to lineitems, not total relation rows.",
            "Deployment and actual thread usage are not identical.",
        ],
    }

    write_json(output / "metadata.json", metadata)

    print("\n===== STATISTICAL ANALYSIS =====")
    print(f"Configurations: {len(rows)}")
    print(f"Raw observations: {len(raw)}")
    print(f"Warmups: {warmups}")
    print(f"Measured observations: {measured}")
    print(f"High CV configurations: {high_cv}/{len(rows)}")
    print(f"Matching rankings: {matching}/{len(robustness)}")

    print("\n===== FULL-RANGE LATENCY GROWTH =====")

    for r in growth:
        if (
            r["start_rows"] == SIZES[0]
            and r["end_rows"] == SIZES[-1]
        ):
            print(
                f"{r['engine']:12s} "
                f"mean={r['mean_latency_growth']:.3f}x "
                f"median={r['median_latency_growth']:.3f}x"
            )

    print("\nALL JOIN STATISTICAL CHECKS PASSED.")
    print(f"Results: {output.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
