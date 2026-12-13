"""Descriptive analysis of configured database parallelism."""

import hashlib
import itertools
import json
import math

from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean, median, stdev

from analyze_benchmark_statistics import (
    ROOT,
    read_csv,
    write_csv,
    require,
)


PRIMARY = (
    ROOT / "results" / "parallelism"
    / "20261213T115239_777119Z"
)

DIAGNOSTICS = (
    ROOT / "results" / "parallelism_plans"
    / "20261213T115936_142031Z"
)

OUTPUT_ROOT = (
    ROOT / "results" / "parallelism_statistics"
)

SIZES = (100000, 1000000)

WORKLOADS = ("Q1", "Q6", "Q3")

ENGINES = (
    "DuckDB",
    "ClickHouse",
    "PostgreSQL",
)

PARALLELISM = (1, 2, 4, 8)

REPEATS = 6

CV_THRESHOLD = 20

EXPECTED_RESULTS = {
    "Q1": 4,
    "Q6": 1,
    "Q3": 10,
}


def sha256(path):
    return hashlib.sha256(
        path.read_bytes()
    ).hexdigest()


def read_json(path):
    return json.loads(path.read_text())


def write_json(path, value):
    path.write_text(
        json.dumps(value, indent=2) + "\n"
    )


def configuration_key(record):
    return (
        int(record["rows"]),
        record["query"],
        record["engine"],
        int(record["parallelism"]),
    )


def expected_configurations():
    return set(itertools.product(
        SIZES,
        WORKLOADS,
        ENGINES,
        PARALLELISM,
    ))


def validate_provenance(metadata):
    for category in (
        "reference_sha256",
        "implementation_sha256",
    ):
        for filename, digest in metadata[category].items():

            path = ROOT / filename

            require(
                path.is_file(),
                f"Missing provenance file: {filename}",
            )

            require(
                sha256(path) == digest,
                f"Provenance mismatch: {filename}",
            )


def validate_primary():
    metadata = read_json(
        PRIMARY / "metadata.json"
    )

    require(
        metadata["status"] == "complete",
        "Incomplete primary benchmark",
    )

    require(
        metadata["sizes"] == list(SIZES)
        and metadata["completed_sizes"] == list(SIZES),
        "Unexpected dataset sizes",
    )

    require(
        metadata["workloads"] == list(WORKLOADS)
        and metadata["engines"] == list(ENGINES)
        and metadata["parallelism"] == list(PARALLELISM),
        "Unexpected experimental design",
    )

    require(
        metadata["total_configurations"] == 72
        and metadata["total_executions"] == 432
        and metadata["warmup_executions"] == 72
        and metadata["measured_executions"] == 360,
        "Incorrect primary execution counts",
    )

    require(
        metadata["measurement"]["repetitions"] == 6
        and metadata["measurement"]["warmup_runs"] == 1
        and metadata["measurement"]["measured_runs"] == 5,
        "Incorrect repetition policy",
    )

    require(
        metadata["statistics"]["additional_exclusions"]
        is False,
        "Unexpected measurement exclusions",
    )

    validate_provenance(metadata)

    raw = read_csv(PRIMARY / "raw.csv")

    require(
        len(raw) == 432,
        "Expected 432 raw measurements",
    )

    groups = defaultdict(list)

    for r in raw:

        key = configuration_key(r)

        require(
            key in expected_configurations(),
            f"Unexpected configuration: {key}",
        )

        run = int(r["run"])
        seconds = float(r["seconds"])

        require(
            run in range(1, REPEATS + 1),
            f"Invalid repetition: {key}, {run}",
        )

        require(
            math.isfinite(seconds) and seconds > 0,
            f"Invalid elapsed time: {key}, {run}",
        )

        require(
            r["validation"] == "PASS",
            f"Failed query validation: {key}, {run}",
        )

        require(
            int(r["result_rows"])
            == EXPECTED_RESULTS[r["query"]],
            f"Incorrect result count: {key}",
        )

        require(
            r["warmup"] == str(run == 1),
            f"Incorrect warmup flag: {key}, {run}",
        )

        groups[key].append(r)

    require(
        set(groups) == expected_configurations(),
        "Missing primary configurations",
    )

    for key, records in groups.items():

        require(
            len(records) == REPEATS,
            f"Incorrect repetition count: {key}",
        )

        require(
            sorted(int(r["run"]) for r in records)
            == list(range(1, REPEATS + 1)),
            f"Duplicate or missing repetition: {key}",
        )

    print("Primary metadata and provenance: PASS")
    print("72 primary configurations: PASS")
    print("432 validated executions: PASS")
    print("72 warmups and 360 retained measurements: PASS")

    return raw, groups


def validate_diagnostics():
    metadata = read_json(
        DIAGNOSTICS / "metadata.json"
    )

    require(
        metadata["status"] == "complete",
        "Incomplete diagnostics",
    )

    require(
        metadata["diagnostic_only"] is True
        and metadata["primary_timings_replaced"] is False,
        "Diagnostic timing separation violated",
    )

    require(
        metadata["primary_reference"]
        == str(PRIMARY.relative_to(ROOT)),
        "Incorrect primary reference",
    )

    require(
        metadata["diagnostic_configurations"] == 72
        and metadata["plan_and_profile_files"] == 120,
        "Incorrect diagnostic coverage",
    )

    require(
        metadata["physical_tables_reconstructed"] is True,
        "Missing reconstruction disclosure",
    )

    validate_provenance(metadata)

    records = []

    for engine in ENGINES:

        subset = read_csv(
            DIAGNOSTICS
            / f"{engine.lower()}_runtime.csv"
        )

        require(
            len(subset) == 24,
            f"Incorrect diagnostic count: {engine}",
        )

        for r in subset:

            require(
                r["engine"] == engine,
                f"Incorrect diagnostic engine: {engine}",
            )

            require(
                r["validation"] == "PASS",
                f"Failed diagnostic validation: {r}",
            )

            require(
                int(r["result_rows"])
                == EXPECTED_RESULTS[r["query"]],
                f"Incorrect diagnostic result count: {r}",
            )

        records.extend(subset)

    lookup = {
        configuration_key(r): r
        for r in records
    }

    require(
        len(records) == len(lookup) == 72,
        "Duplicate or missing diagnostics",
    )

    require(
        set(lookup) == expected_configurations(),
        "Diagnostic configuration mismatch",
    )

    print("Diagnostic metadata and provenance: PASS")
    print("72 validated diagnostic configurations: PASS")

    return lookup


def descriptive_statistics(groups):
    output = []

    for key in sorted(groups):

        n, query, engine, p = key

        values = [
            float(r["seconds"])
            for r in groups[key]
            if r["warmup"] == "False"
        ]

        require(
            len(values) == 5,
            f"Expected five retained values: {key}",
        )

        avg = mean(values)
        med = median(values)
        sd = stdev(values)

        output.append({
            "rows": n,
            "query": query,
            "engine": engine,
            "parallelism": p,
            "measured_runs": len(values),
            "mean_ms": avg * 1000,
            "median_ms": med * 1000,
            "stdev_ms": sd * 1000,
            "min_ms": min(values) * 1000,
            "max_ms": max(values) * 1000,
            "cv_pct": 100 * sd / avg,
            "high_variability": (
                100 * sd / avg >= CV_THRESHOLD
            ),
        })

    lookup = {
        configuration_key(r): r
        for r in output
    }

    for r in output:

        n, query, engine, p = configuration_key(r)

        baseline = lookup[(n, query, engine, 1)]

        mean_speedup = (
            baseline["mean_ms"] / r["mean_ms"]
        )

        median_speedup = (
            baseline["median_ms"] / r["median_ms"]
        )

        r.update({
            "mean_speedup": mean_speedup,
            "median_speedup": median_speedup,
            "mean_nominal_efficiency_pct":
                100 * mean_speedup / p,
            "median_nominal_efficiency_pct":
                100 * median_speedup / p,
            "mean_latency_reduction_pct":
                100 * (
                    1 - r["mean_ms"] / baseline["mean_ms"]
                ),
            "median_latency_reduction_pct":
                100 * (
                    1 - r["median_ms"] / baseline["median_ms"]
                ),
        })

    require(
        len(output) == 72,
        "Incorrect descriptive statistics count",
    )

    return output


def validate_summary(rows):
    records = read_csv(
        PRIMARY / "summary.csv"
    )

    saved = {
        configuration_key(r): r
        for r in records
    }

    require(
        len(records) == len(saved) == 72,
        "Incorrect primary summary count",
    )

    require(
        set(saved) == expected_configurations(),
        "Primary summary configuration mismatch",
    )

    comparisons = 0

    for r in rows:

        key = configuration_key(r)

        original = saved[key]

        require(
            int(original["measured_runs"])
            == r["measured_runs"],
            f"Measured repetition mismatch: {key}",
        )

        checks = {
            "mean_seconds": r["mean_ms"] / 1000,
            "median_seconds": r["median_ms"] / 1000,
            "stdev_seconds": r["stdev_ms"] / 1000,
            "min_seconds": r["min_ms"] / 1000,
            "max_seconds": r["max_ms"] / 1000,
            "cv_pct": r["cv_pct"],
            "mean_speedup": r["mean_speedup"],
            "median_speedup": r["median_speedup"],
            "mean_nominal_efficiency_pct":
                r["mean_nominal_efficiency_pct"],
            "median_nominal_efficiency_pct":
                r["median_nominal_efficiency_pct"],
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

            comparisons += 1

    require(
        comparisons == 720,
        "Incorrect number of statistic comparisons",
    )

    print("All 720 summary statistic comparisons: PASS")


def workload_groups(rows):
    groups = defaultdict(list)

    for r in rows:
        key = (
            r["rows"],
            r["query"],
            r["engine"],
        )

        groups[key].append(r)

    require(
        len(groups) == 18,
        "Incorrect workload group count",
    )

    for key, records in groups.items():

        require(
            len(records) == 4
            and {
                r["parallelism"]
                for r in records
            } == set(PARALLELISM),
            f"Incomplete workload group: {key}",
        )

    return groups


def optimal_configurations(rows):
    output = []

    for key, records in sorted(
        workload_groups(rows).items()
    ):

        n, query, engine = key

        by_mean = sorted(
            records,
            key=lambda r: (
                r["mean_ms"],
                r["parallelism"],
            ),
        )

        by_median = sorted(
            records,
            key=lambda r: (
                r["median_ms"],
                r["parallelism"],
            ),
        )

        best_mean = by_mean[0]
        second_mean = by_mean[1]
        best_median = by_median[0]

        output.append({
            "rows": n,
            "query": query,
            "engine": engine,
            "best_mean_parallelism":
                best_mean["parallelism"],
            "best_mean_ms":
                best_mean["mean_ms"],
            "best_mean_speedup":
                best_mean["mean_speedup"],
            "best_mean_nominal_efficiency_pct":
                best_mean["mean_nominal_efficiency_pct"],
            "best_mean_cv_pct":
                best_mean["cv_pct"],
            "second_best_mean_parallelism":
                second_mean["parallelism"],
            "second_best_mean_ms":
                second_mean["mean_ms"],
            "second_best_mean_gap_pct":
                100 * (
                    second_mean["mean_ms"]
                    / best_mean["mean_ms"] - 1
                ),
            "best_median_parallelism":
                best_median["parallelism"],
            "best_median_ms":
                best_median["median_ms"],
            "best_median_speedup":
                best_median["median_speedup"],
            "best_configuration_agreement":
                best_mean["parallelism"]
                == best_median["parallelism"],
        })

    require(
        len(output) == 18,
        "Incorrect optimal configuration count",
    )

    return output


def marginal_scaling(rows):
    output = []

    for key, records in sorted(
        workload_groups(rows).items()
    ):

        n, query, engine = key

        lookup = {
            r["parallelism"]: r
            for r in records
        }

        for start, end in zip(
            PARALLELISM[:-1],
            PARALLELISM[1:],
        ):

            a = lookup[start]
            b = lookup[end]

            output.append({
                "rows": n,
                "query": query,
                "engine": engine,
                "start_parallelism": start,
                "end_parallelism": end,
                "start_mean_ms": a["mean_ms"],
                "end_mean_ms": b["mean_ms"],
                "mean_incremental_speedup":
                    a["mean_ms"] / b["mean_ms"],
                "mean_latency_reduction_pct":
                    100 * (
                        1 - b["mean_ms"] / a["mean_ms"]
                    ),
                "start_median_ms": a["median_ms"],
                "end_median_ms": b["median_ms"],
                "median_incremental_speedup":
                    a["median_ms"] / b["median_ms"],
                "median_latency_reduction_pct":
                    100 * (
                        1 - b["median_ms"] / a["median_ms"]
                    ),
            })

    require(
        len(output) == 54,
        "Incorrect marginal scaling count",
    )

    return output


def dataset_size_comparison(rows):
    lookup = {
        configuration_key(r): r
        for r in rows
    }

    output = []

    for query, engine, p in itertools.product(
        WORKLOADS,
        ENGINES,
        PARALLELISM,
    ):

        small = lookup[(SIZES[0], query, engine, p)]
        large = lookup[(SIZES[1], query, engine, p)]

        output.append({
            "query": query,
            "engine": engine,
            "parallelism": p,
            "small_rows": SIZES[0],
            "large_rows": SIZES[1],
            "small_mean_ms": small["mean_ms"],
            "large_mean_ms": large["mean_ms"],
            "mean_latency_growth":
                large["mean_ms"] / small["mean_ms"],
            "small_median_ms": small["median_ms"],
            "large_median_ms": large["median_ms"],
            "median_latency_growth":
                large["median_ms"] / small["median_ms"],
            "small_mean_speedup": small["mean_speedup"],
            "large_mean_speedup": large["mean_speedup"],
            "mean_speedup_difference":
                large["mean_speedup"]
                - small["mean_speedup"],
            "small_median_speedup": small["median_speedup"],
            "large_median_speedup": large["median_speedup"],
            "median_speedup_difference":
                large["median_speedup"]
                - small["median_speedup"],
        })

    require(
        len(output) == 36,
        "Incorrect dataset comparison count",
    )

    return output


def execution_diagnostics(rows, diagnostics):
    """Combine descriptive timings with separate native diagnostics."""

    output = []

    for r in rows:

        key = configuration_key(r)
        n, query, engine, p = key

        d = diagnostics[key]

        record = {
            "rows": n,
            "query": query,
            "engine": engine,
            "parallelism": p,

            # Primary benchmark measurements.
            "primary_mean_ms": r["mean_ms"],
            "primary_median_ms": r["median_ms"],
            "primary_cv_pct": r["cv_pct"],
            "primary_mean_speedup": r["mean_speedup"],
            "primary_median_speedup": r["median_speedup"],
            "primary_mean_nominal_efficiency_pct":
                r["mean_nominal_efficiency_pct"],

            # Separate diagnostic execution.
            "diagnostic_latency_ms": None,
            "duckdb_configured_threads": None,
            "duckdb_actual_threads_available": None,
            "duckdb_cpu_time_ms": None,
            "duckdb_cpu_latency_ratio": None,
            "duckdb_peak_buffer_memory_bytes": None,
            "duckdb_peak_temp_dir_bytes": None,
            "duckdb_cumulative_rows_scanned": None,

            "clickhouse_configured_max_threads": None,
            "clickhouse_peak_threads_usage": None,
            "clickhouse_read_rows": None,
            "clickhouse_read_bytes": None,
            "clickhouse_memory_usage_bytes": None,
            "clickhouse_selected_marks": None,
            "clickhouse_selected_marks_total": None,

            "postgresql_configured_worker_limit": None,
            "postgresql_gather_count": None,
            "postgresql_max_workers_planned": None,
            "postgresql_max_workers_launched": None,
            "postgresql_parallel_aware_operator_count": None,
            "postgresql_shared_hit_blocks": None,
            "postgresql_shared_read_blocks": None,
            "postgresql_temp_read_blocks": None,
            "postgresql_temp_written_blocks": None,

            "diagnostic_result_rows":
                int(d["result_rows"]),
            "diagnostic_validation": d["validation"],
        }

        if engine == "DuckDB":

            latency = float(d["latency_seconds"])
            cpu_time = float(d["cpu_time_seconds"])

            require(
                int(d["configured_threads"]) == p,
                f"DuckDB setting mismatch: {key}",
            )

            require(
                d["actual_threads_available"] == "False",
                f"Unexpected thread evidence: {key}",
            )

            require(
                not d["actual_threads"],
                f"Unexpected actual thread value: {key}",
            )

            require(
                latency > 0 and cpu_time >= 0,
                f"Invalid profiling values: {key}",
            )

            record.update({
                "diagnostic_latency_ms":
                    latency * 1000,
                "duckdb_configured_threads":
                    int(d["configured_threads"]),
                "duckdb_actual_threads_available":
                    False,
                "duckdb_cpu_time_ms":
                    cpu_time * 1000,
                "duckdb_cpu_latency_ratio":
                    cpu_time / latency,
                "duckdb_peak_buffer_memory_bytes":
                    int(d["system_peak_buffer_memory"]),
                "duckdb_peak_temp_dir_bytes":
                    int(d["system_peak_temp_dir_size"]),
                "duckdb_cumulative_rows_scanned":
                    int(d["cumulative_rows_scanned"]),
            })

        elif engine == "ClickHouse":

            require(
                int(d["configured_max_threads"]) == p,
                f"ClickHouse setting mismatch: {key}",
            )

            require(
                int(d["peak_threads_usage"]) >= 1,
                f"Invalid peak thread count: {key}",
            )

            record.update({
                "diagnostic_latency_ms":
                    float(d["query_duration_ms"]),
                "clickhouse_configured_max_threads":
                    int(d["configured_max_threads"]),
                "clickhouse_peak_threads_usage":
                    int(d["peak_threads_usage"]),
                "clickhouse_read_rows":
                    int(d["read_rows"]),
                "clickhouse_read_bytes":
                    int(d["read_bytes"]),
                "clickhouse_memory_usage_bytes":
                    int(d["memory_usage"]),
                "clickhouse_selected_marks":
                    int(d["selected_marks"]),
                "clickhouse_selected_marks_total":
                    int(d["selected_marks_total"]),
            })

        elif engine == "PostgreSQL":

            limit = int(d["configured_worker_limit"])
            planned = int(d["max_workers_planned"])
            launched = int(d["max_workers_launched"])

            require(
                limit == p - 1,
                f"PostgreSQL setting mismatch: {key}",
            )

            require(
                0 <= launched <= planned <= limit,
                f"Invalid worker counts: {key}",
            )

            record.update({
                "diagnostic_latency_ms":
                    float(d["execution_time_ms"]),
                "postgresql_configured_worker_limit":
                    limit,
                "postgresql_gather_count":
                    int(d["gather_count"]),
                "postgresql_max_workers_planned":
                    planned,
                "postgresql_max_workers_launched":
                    launched,
                "postgresql_parallel_aware_operator_count":
                    int(d["parallel_aware_operator_count"]),
                "postgresql_shared_hit_blocks":
                    int(d["shared_hit_blocks"]),
                "postgresql_shared_read_blocks":
                    int(d["shared_read_blocks"]),
                "postgresql_temp_read_blocks":
                    int(d["temp_read_blocks"]),
                "postgresql_temp_written_blocks":
                    int(d["temp_written_blocks"]),
            })

        else:
            raise ValueError(f"Unknown engine: {engine}")

        output.append(record)

    require(
        len(output) == 72,
        "Incorrect diagnostic synthesis count",
    )

    return output


def robustness_summary(rows):
    output = []

    for key, records in sorted(
        workload_groups(rows).items()
    ):

        n, query, engine = key

        lookup = {
            r["parallelism"]: r
            for r in records
        }

        by_mean = sorted(
            records,
            key=lambda r: (
                r["mean_ms"],
                r["parallelism"],
            ),
        )

        by_median = sorted(
            records,
            key=lambda r: (
                r["median_ms"],
                r["parallelism"],
            ),
        )

        mean_order = [
            r["parallelism"] for r in by_mean
        ]

        median_order = [
            r["parallelism"] for r in by_median
        ]

        high_cv = [
            r["parallelism"]
            for r in records
            if r["high_variability"]
        ]

        direction_agreements = 0

        mean_improvements = []
        median_improvements = []

        for start, end in zip(
            PARALLELISM[:-1],
            PARALLELISM[1:],
        ):

            a = lookup[start]
            b = lookup[end]

            mean_improved = (
                b["mean_ms"] < a["mean_ms"]
            )

            median_improved = (
                b["median_ms"] < a["median_ms"]
            )

            mean_improvements.append(mean_improved)
            median_improvements.append(median_improved)

            direction_agreements += int(
                mean_improved == median_improved
            )

        baseline = lookup[1]
        largest = lookup[8]

        output.append({
            "rows": n,
            "query": query,
            "engine": engine,
            "configurations": len(records),
            "retained_measurements":
                sum(r["measured_runs"] for r in records),
            "high_cv_configurations": len(high_cv),
            "high_cv_parallelism":
                json.dumps(sorted(high_cv)),
            "maximum_cv_pct":
                max(r["cv_pct"] for r in records),
            "mean_configuration_order":
                json.dumps(mean_order),
            "median_configuration_order":
                json.dumps(median_order),
            "best_configuration_agreement":
                mean_order[0] == median_order[0],
            "complete_ranking_agreement":
                mean_order == median_order,
            "mean_monotonic_improvement":
                all(mean_improvements),
            "median_monotonic_improvement":
                all(median_improvements),
            "adjacent_direction_agreements":
                direction_agreements,
            "adjacent_comparisons": 3,
            "p8_mean_speedup":
                largest["mean_speedup"],
            "p8_median_speedup":
                largest["median_speedup"],
            "p8_mean_faster_than_p1":
                largest["mean_ms"] < baseline["mean_ms"],
            "p8_median_faster_than_p1":
                largest["median_ms"] < baseline["median_ms"],
            "p8_direction_agreement": (
                (largest["mean_ms"] < baseline["mean_ms"])
                ==
                (largest["median_ms"] < baseline["median_ms"])
            ),
        })

    require(
        len(output) == 18,
        "Incorrect robustness record count",
    )

    require(
        sum(r["retained_measurements"] for r in output)
        == 360,
        "Incorrect robustness measurement coverage",
    )

    return output


def main():

    raw, groups = validate_primary()
    diagnostics = validate_diagnostics()

    descriptive = descriptive_statistics(groups)
    validate_summary(descriptive)

    optimal = optimal_configurations(descriptive)
    marginal = marginal_scaling(descriptive)
    size_comparison = dataset_size_comparison(descriptive)

    evidence = execution_diagnostics(
        descriptive,
        diagnostics,
    )

    robustness = robustness_summary(descriptive)

    outputs = {
        "descriptive_statistics.csv": descriptive,
        "optimal_configurations.csv": optimal,
        "marginal_scaling.csv": marginal,
        "dataset_size_comparison.csv": size_comparison,
        "execution_diagnostics.csv": evidence,
        "robustness_summary.csv": robustness,
    }

    expected_counts = {
        "descriptive_statistics.csv": 72,
        "optimal_configurations.csv": 18,
        "marginal_scaling.csv": 54,
        "dataset_size_comparison.csv": 36,
        "execution_diagnostics.csv": 72,
        "robustness_summary.csv": 18,
    }

    for filename, records in outputs.items():

        require(
            len(records) == expected_counts[filename],
            f"Incorrect output count: {filename}",
        )

    stamp = datetime.now(timezone.utc).strftime(
        "%Y%m%dT%H%M%S_%fZ"
    )

    output = OUTPUT_ROOT / stamp
    output.mkdir(parents=True, exist_ok=False)

    primary_metadata = read_json(
        PRIMARY / "metadata.json"
    )

    diagnostic_metadata = read_json(
        DIAGNOSTICS / "metadata.json"
    )

    source_files = [
        PRIMARY / filename
        for filename in (
            "metadata.json",
            "raw.csv",
            "summary.csv",
        )
    ]

    source_files.extend([
        DIAGNOSTICS / filename
        for filename in (
            "metadata.json",
            "duckdb_runtime.csv",
            "clickhouse_runtime.csv",
            "postgresql_runtime.csv",
        )
    ])

    implementation_files = [
        Path(__file__).resolve(),
        ROOT / "scripts" / "analyze_benchmark_statistics.py",
    ]

    metadata = {
        "status": "incomplete",
        "timestamp_utc": stamp,
        "primary_reference":
            str(PRIMARY.relative_to(ROOT)),
        "diagnostic_reference":
            str(DIAGNOSTICS.relative_to(ROOT)),
        "sizes": list(SIZES),
        "workloads": list(WORKLOADS),
        "engines": list(ENGINES),
        "parallelism": list(PARALLELISM),
        "total_configurations": len(descriptive),
        "raw_measurements": len(raw),
        "warmup_measurements": 72,
        "retained_measurements": 360,
        "diagnostic_configurations": len(evidence),
        "cv_threshold_pct": CV_THRESHOLD,
        "high_cv_configurations": sum(
            r["high_variability"]
            for r in descriptive
        ),
        "best_configuration_agreements": sum(
            r["best_configuration_agreement"]
            for r in optimal
        ),
        "complete_ranking_agreements": sum(
            r["complete_ranking_agreement"]
            for r in robustness
        ),
        "additional_exclusions": False,
        "diagnostic_timings_pooled": False,
        "statistical_inference": False,
        "versions": primary_metadata["versions"],
        "diagnostic_versions":
            diagnostic_metadata["versions"],
        "reference_sha256": {
            str(path.relative_to(ROOT)): sha256(path)
            for path in source_files
        },
        "implementation_sha256": {
            str(path.relative_to(ROOT)): sha256(path)
            for path in implementation_files
        },
        "output_record_counts": expected_counts,
        "definitions": {
            "speedup":
                "Same-size, same-workload, same-engine "
                "p=1 latency divided by configured latency.",
            "nominal_efficiency_pct":
                "100 * speedup / nominal parallelism.",
            "best_configuration":
                "Observed minimum mean or median latency; "
                "ties resolved toward lower parallelism.",
            "high_variability":
                "Sample coefficient of variation >= 20%.",
            "marginal_latency_reduction_pct":
                "100 * (1 - new latency / previous latency).",
            "duckdb_cpu_latency_ratio":
                "Diagnostic profiling CPU time divided "
                "by diagnostic profiling latency; "
                "not an actual thread count.",
        },
        "limitations": [
            "Five retained repetitions per configuration.",
            "Descriptive statistics only.",
            "Observed minima are not proven optimal settings.",
            "CV flags do not exclude measurements.",
            "Nominal parallelism is not actual utilization.",
            "Native thread metrics are not equivalent.",
            "Diagnostic tables are independently reconstructed.",
            "Diagnostic executions are separate from timings.",
            "Diagnostic latency metrics have different boundaries.",
            "Engine deployments and memory budgets differ.",
            "Not an official TPC-H benchmark.",
        ],
    }

    metadata_path = output / "metadata.json"

    write_json(metadata_path, metadata)

    try:

        for filename, records in outputs.items():
            write_csv(output / filename, records)

        metadata["output_sha256"] = {
            filename: sha256(output / filename)
            for filename in outputs
        }

        metadata["status"] = "complete"

    except BaseException as exc:

        metadata["status"] = "incomplete"
        metadata["error"] = repr(exc)

        raise

    finally:

        write_json(metadata_path, metadata)

    print("\n===== STATISTICAL OUTPUT COVERAGE =====")

    for filename, records in outputs.items():
        print(f"{filename}: {len(records)} records")

    print(
        "\nHigh CV configurations:",
        metadata["high_cv_configurations"],
        "/ 72",
    )

    print(
        "Best configuration agreements:",
        metadata["best_configuration_agreements"],
        "/ 18",
    )

    print(
        "Complete ranking agreements:",
        metadata["complete_ranking_agreements"],
        "/ 18",
    )

    print("\nALL PARALLELISM STATISTICS PASSED.")
    print(f"Results saved in: {output}")


if __name__ == "__main__":
    main()
