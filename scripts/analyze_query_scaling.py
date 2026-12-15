"""Analyze retained Q1/Q6 scaling, projection, and DuckDB plan evidence.

No database connections or new timings. Reuses the existing raw-data validator.
Each execution creates new timestamped result and figure directories.
"""

import hashlib
import json
import math
import platform
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from analyze_benchmark_statistics import (
    ENGINES, ROOT, SIZES, SOURCES, analyze, read_csv, require, write_csv,
)


PROJECTION = ROOT / "results/projection/20261212T105654_039887Z"
PLANS = ROOT / "results/query_plans/20261212T110613_843663Z"
WIDTHS = (1, 2, 4, 8, 16)
METRICS = ("mean_ms", "median_ms")
OUTPUT_NAME = "query_processing_analysis"


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def close(actual, expected, label):
    require(
        math.isfinite(actual) and math.isfinite(expected)
        and math.isclose(actual, expected, rel_tol=1e-8, abs_tol=1e-12),
        f"{label}: {actual} != {expected}",
    )


def fit_line(xs, ys):
    """Ordinary least squares with an intercept; constant-response R² is undefined."""
    require(len(xs) == len(ys) and len(xs) >= 2, "Invalid regression lengths")
    require(all(math.isfinite(v) for v in xs + ys), "Non-finite regression input")
    xbar, ybar = math.fsum(xs) / len(xs), math.fsum(ys) / len(ys)
    xx = math.fsum((x - xbar) ** 2 for x in xs)
    require(xx > 0, "Regression needs distinct x values")
    xy = math.fsum((x - xbar) * (y - ybar) for x, y in zip(xs, ys))
    slope = xy / xx
    intercept = ybar - slope * xbar
    predicted = [intercept + slope * x for x in xs]
    squared_error = math.fsum((y - p) ** 2 for y, p in zip(ys, predicted))
    total_variation = math.fsum((y - ybar) ** 2 for y in ys)
    return {
        "slope": slope,
        "intercept": intercept,
        "r_squared": None if total_variation == 0 else 1 - squared_error / total_variation,
        "rmse": math.sqrt(squared_error / len(xs)),
    }


def growth_interval(start_rows, end_rows, start_ms, end_ms):
    require(0 < start_rows < end_rows, "Growth interval needs increasing positive sizes")
    require(
        all(math.isfinite(t) and t > 0 for t in (start_ms, end_ms)),
        "Growth interval needs finite positive latencies",
    )
    row_growth = end_rows / start_rows
    latency_growth = end_ms / start_ms
    exponent = math.log(latency_growth) / math.log(row_growth)
    close(row_growth ** exponent, latency_growth, "Interval exponent identity")
    return {
        "start_rows": start_rows, "end_rows": end_rows,
        "start_ms": start_ms, "end_ms": end_ms,
        "row_growth": row_growth, "latency_growth": latency_growth,
        "per_row_latency_growth": latency_growth / row_growth,
        "empirical_exponent": exponent,
    }


def scaling_tables(statistics):
    groups = defaultdict(list)
    for row in statistics:
        groups[row["experiment"], row["workload"], row["engine"]].append(row)
    intervals, regressions, points = [], [], []
    for (experiment, query, engine), rows in sorted(groups.items()):
        rows.sort(key=lambda r: r["rows"])
        require(tuple(r["rows"] for r in rows) == SIZES, "Incomplete scaling series")
        ns = [r["rows"] for r in rows]
        for metric in METRICS:
            key = dict(experiment=experiment, query=query, engine=engine, statistic=metric)
            times = [r[metric] for r in rows]
            log_ns = [math.log10(n) for n in ns]
            log_times = [math.log10(t) for t in times]
            power = fit_line(log_ns, log_times)
            linear = fit_line(ns, times)
            # Independent normal-equation identity checks the centered OLS slope.
            count = len(ns)
            independent_slope = (
                count * math.fsum(x * y for x, y in zip(log_ns, log_times))
                - math.fsum(log_ns) * math.fsum(log_times)
            ) / (count * math.fsum(x * x for x in log_ns) - math.fsum(log_ns) ** 2)
            close(power["slope"], independent_slope, "Log-log slope verification")
            series_points = []
            for n, observed, x in zip(ns, times, log_ns):
                predicted = 10 ** (power["intercept"] + power["slope"] * x)
                series_points.append({
                    **key, "rows": n, "observed_ms": observed,
                    "power_fitted_ms": predicted,
                    "power_relative_residual_pct": 100 * (observed / predicted - 1),
                    "linear_fitted_ms": linear["intercept"] + linear["slope"] * n,
                })
            reconstructed_error = math.fsum(
                math.log10(p["observed_ms"] / p["power_fitted_ms"]) ** 2
                for p in series_points
            )
            close(power["rmse"], math.sqrt(reconstructed_error / count), "Log RMSE verification")
            interval_rows = [
                {**key, **growth_interval(a, b, ta, tb)}
                for a, b, ta, tb in zip(ns[:-1], ns[1:], times[:-1], times[1:])
            ]
            endpoint = growth_interval(ns[0], ns[-1], times[0], times[-1])
            close(
                math.fsum(r["empirical_exponent"] * math.log(r["row_growth"])
                          for r in interval_rows) / math.log(ns[-1] / ns[0]),
                endpoint["empirical_exponent"], "Endpoint/interval exponent identity",
            )
            regressions.append({
                **key, "data_points": count,
                "log10_intercept": power["intercept"],
                "power_coefficient_ms": 10 ** power["intercept"],
                "fitted_exponent": power["slope"],
                "r_squared_log10": power["r_squared"], "rmse_log10": power["rmse"],
                "endpoint_exponent": endpoint["empirical_exponent"],
                "linear_intercept_ms": linear["intercept"],
                "linear_slope_ms_per_row": linear["slope"],
                "r_squared_latency": linear["r_squared"], "rmse_latency_ms": linear["rmse"],
            })
            intervals.extend(interval_rows)
            points.extend(series_points)
    return intervals, regressions, points


def validate_projection_statistics(statistics, saved):
    """Check every additional saved projection statistic and derived ratio."""
    lookup = {(r["rows"], r["workload"], r["engine"]): r for r in statistics}
    require(len(saved) == len(lookup) == 60, "Projection summary coverage mismatch")
    seen = set()
    for row in saved:
        key = (int(row["rows"]), row["projection"], row["engine"])
        require(key not in seen and key in lookup, "Duplicate or unknown projection summary")
        seen.add(key)
        actual = lookup[key]
        require(int(row["columns"]) == int(key[1][1:]), "Saved projection width mismatch")
        checks = {
            "median_seconds": actual["median_ms"] / 1000,
            "min_seconds": actual["min_ms"] / 1000,
            "max_seconds": actual["max_ms"] / 1000,
            "cv_pct": actual["cv_pct"],
            "speedup_vs_postgresql": lookup[key[0], key[1], "PostgreSQL"]["mean_ms"] / actual["mean_ms"],
            "latency_ratio_vs_p1": actual["mean_ms"] / lookup[key[0], "P1", key[2]]["mean_ms"],
        }
        for field, value in checks.items():
            close(float(row[field]), value, f"Projection {key}/{field}")
    return lookup


def query_records(path):
    rows = read_csv(path)
    require(len({r["query"] for r in rows}) == len(rows), f"Duplicate query records: {path}")
    return {r["query"]: r for r in rows}


def projection_evidence(statistics, metadata, plan_metadata):
    lookup = validate_projection_statistics(statistics, read_csv(PROJECTION / "summary.csv"))
    ch = query_records(PLANS / "clickhouse_runtime.csv")
    pg = query_records(PLANS / "postgresql_runtime.csv")
    block_size = int(plan_metadata["postgresql_block_size"])
    records, previous_columns = [], []
    for width in WIDTHS:
        query = f"P{width}"
        definition = metadata["queries"][query]
        columns = definition["columns"]
        require(len(columns) == len(set(columns)) == width, "Projection column count mismatch")
        require(columns[:len(previous_columns)] == previous_columns, "Projections are not nested")
        sql = definition["sql_template"].format(rows=1000000)
        require(set(re.findall(r"\bl_[a-z_]+\b", sql)) == set(columns), "SQL/column metadata mismatch")
        require(plan_metadata["queries"][query] == sql, "Plan/benchmark projection SQL differs")
        require(int(ch[query]["dataset_rows"]) == int(pg[query]["dataset_rows"]) == 1000000,
                "Projection diagnostic dataset mismatch")
        require(int(ch[query]["referenced_column_count"]) == width, "ClickHouse column count mismatch")
        actual_columns = [c.rsplit(".", 1)[-1] for c in json.loads(ch[query]["referenced_columns"])]
        require(set(actual_columns) == set(columns), "ClickHouse referenced columns differ")
        require(int(ch[query]["read_rows"]) == 1000000, "ClickHouse projection rows differ")
        require(ch[query]["query_cache_usage"] == "None", "ClickHouse result cache was used")
        require(pg[query]["scan_operator"] == "Seq Scan" and int(pg[query]["scan_loops"]) == 1,
                "Unexpected PostgreSQL projection access path")
        require(int(pg[query]["actual_scan_output_rows"]) == 1000000
                and int(pg[query]["rows_removed_by_filter"]) == 0, "Unexpected PostgreSQL scan output")
        pg_blocks = int(pg[query]["shared_hit_blocks"]) + int(pg[query]["shared_read_blocks"])
        require(pg_blocks == int(pg[query]["shared_total_blocks"]), "PostgreSQL buffer sum mismatch")
        ddb_plan = (PLANS / "duckdb" / f"{query}_analyze.txt").read_text(encoding="utf-8")
        require("1,000,000 rows" in ddb_plan and "TABLE_SCAN" in ddb_plan,
                "DuckDB projection scan evidence missing")
        for engine in ENGINES:
            row = lookup[1000000, query, engine]
            baseline = lookup[1000000, query, "PostgreSQL"]
            narrow = lookup[1000000, "P1", engine]
            records.append({
                "rows": 1000000, "projection": query, "columns": width,
                "referenced_columns": json.dumps(columns), "engine": engine,
                "mean_ms": row["mean_ms"], "median_ms": row["median_ms"],
                "stdev_ms": row["stdev_ms"], "cv_pct": row["cv_pct"],
                "mean_speedup_vs_postgresql": baseline["mean_ms"] / row["mean_ms"],
                "median_speedup_vs_postgresql": baseline["median_ms"] / row["median_ms"],
                "mean_latency_ratio_vs_p1": row["mean_ms"] / narrow["mean_ms"],
                "diagnostic_rows_read": int(ch[query]["read_rows"]) if engine == "ClickHouse" else None,
                "diagnostic_scan_output_rows": 1000000 if engine != "ClickHouse" else None,
                "clickhouse_logical_read_bytes": int(ch[query]["read_bytes"]) if engine == "ClickHouse" else None,
                "clickhouse_compressed_read_counter": int(ch[query]["read_compressed_bytes"]) if engine == "ClickHouse" else None,
                "postgresql_shared_heap_blocks": pg_blocks if engine == "PostgreSQL" else None,
                "postgresql_heap_page_volume_bytes": pg_blocks * block_size if engine == "PostgreSQL" else None,
                "physical_device_io_available": False,
            })
        previous_columns = columns
    return records


def duckdb_plan_evidence(plan_metadata):
    validated = json.loads((PLANS / "validated_results.json").read_text(encoding="utf-8"))
    pg = query_records(PLANS / "postgresql_runtime.csv")
    records = []
    for query, aggregate in (("Q1", "PERFECT_HASH_GROUP_BY"), ("Q6", "UNGROUPED_AGGREGATE")):
        analyzed = (PLANS / "duckdb" / f"{query}_analyze.txt").read_text(encoding="utf-8")
        explained = (PLANS / "duckdb" / f"{query}_explain.txt").read_text(encoding="utf-8")
        for token in ("TABLE_SCAN", "Type: Sequential Scan", "Filters:", "PROJECTION", aggregate):
            require(token in analyzed, f"{query}: missing observed operator/property {token}")
        if query == "Q1":
            require("ORDER_BY" in analyzed, "Q1 ordering operator missing")
        counts = re.findall(r"([\d,]+) rows?\b", analyzed)
        estimates = re.findall(r"~([\d,]+) rows?\b", explained)
        total_time = re.search(r"Total Time:\s*([\d.]+)s", analyzed)
        require(counts and estimates and total_time, f"{query}: unsupported plan format")
        emitted = int(counts[-1].replace(",", ""))
        require(emitted == int(pg[query]["actual_scan_output_rows"]), "Cross-plan cardinality differs")
        if query == "Q1":
            require(sum(r[-1] for r in validated[query]) == emitted, "Q1 grouped counts differ")
        records.append({
            "query": query, "dataset_rows": plan_metadata["dataset_rows"],
            "analyzed_total_ms": float(total_time.group(1)) * 1000,
            "static_estimated_scan_output_rows": int(estimates[-1].replace(",", "")),
            "actual_scan_output_rows": emitted,
            "result_rows": len(validated[query]), "aggregation_operator": aggregate,
            "filter_integrated_in_scan": True,
            "duckdb_physical_rows_read": None, "duckdb_row_groups_skipped": None,
            "simd_instruction_count": None,
        })
    return records


def input_paths():
    paths = []
    for spec in (SOURCES[0], SOURCES[2], SOURCES[3]):
        raw = ROOT / spec[1]
        paths.extend((raw, raw.with_name(raw.name.replace("raw.csv", "summary.csv"))))
        paths.append(raw.with_name(raw.name.replace("raw.csv", "metadata.json")))
    paths.extend(PLANS / name for name in (
        "metadata.json", "validated_results.json", "clickhouse_runtime.csv", "postgresql_runtime.csv",
    ))
    paths.extend(PLANS / "duckdb" / f"{query}_{kind}.txt"
                 for query in ("Q1", "Q6") for kind in ("analyze", "explain"))
    paths.extend(PLANS / "duckdb" / f"P{width}_analyze.txt" for width in WIDTHS)
    return paths


def validate_metadata():
    original = json.loads((ROOT / SOURCES[0][1].replace("raw.csv", "metadata.json")).read_text())
    reproduction = json.loads((ROOT / SOURCES[2][1].replace("raw.csv", "metadata.json")).read_text())
    projection = json.loads((PROJECTION / "metadata.json").read_text())
    plans = json.loads((PLANS / "metadata.json").read_text())
    require(all(m["status"] == "complete" for m in (original, reproduction, projection, plans)),
            "Incomplete reference evidence")
    require(original["queries"] == reproduction["queries"], "Scaling query definitions differ")
    require(original["data_sha256"] == reproduction["data_sha256"] == projection["reference_data_sha256"],
            "Dataset references differ")
    require(plans["reference_data_sha256"] == original["data_sha256"]["1000000"], "Plan dataset differs")
    require(tuple(projection["sizes"]) == SIZES and tuple(projection["widths"]) == WIDTHS,
            "Unexpected projection dimensions")
    return projection, plans


def plot_scaling(statistics, regressions, output):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    colors = {"DuckDB": "#C49A18", "ClickHouse": "#D97706", "PostgreSQL": "#3975B7"}
    for query in ("Q1", "Q6"):
        fig, axes = plt.subplots(1, 2, figsize=(14, 5.4), facecolor="white")
        for ax, experiment, title in zip(axes, ("original_scaling", "reproduction"), ("Original", "Reproduction")):
            for engine in ENGINES:
                series = sorted((r for r in statistics if r["experiment"] == experiment
                                 and r["workload"] == query and r["engine"] == engine), key=lambda r: r["rows"])
                fit = next(r for r in regressions if (r["experiment"], r["query"], r["engine"], r["statistic"])
                           == (experiment, query, engine, "mean_ms"))
                ns, ts = [r["rows"] for r in series], [r["mean_ms"] for r in series]
                ax.errorbar(ns, ts, yerr=[r["stdev_ms"] for r in series], marker="o", capsize=3,
                            color=colors[engine], linewidth=1.6, label=engine)
                fitted = [fit["power_coefficient_ms"] * n ** fit["fitted_exponent"] for n in ns]
                ax.plot(ns, fitted, "--", color=colors[engine], linewidth=1,
                        label=f"Fit: b={fit['fitted_exponent']:.3f}, log R²={fit['r_squared_log10']:.3f}")
            anchor = next(r["mean_ms"] for r in statistics if r["experiment"] == experiment
                          and r["workload"] == query and r["engine"] == "PostgreSQL" and r["rows"] == 100000)
            ax.plot(SIZES, [anchor * n / 100000 for n in SIZES], ":", color="black", linewidth=1,
                    label="T proportional to N (PG 100K anchor)")
            ax.set(xscale="log", yscale="log", xlabel="Lineitem records", ylabel="Client latency (ms)",
                   title=f"{query}: {title}")
            ax.set_xticks(SIZES, ["1K", "10K", "100K", "1M"])
            ax.grid(True, which="major", alpha=0.2)
            ax.legend(fontsize=8, frameon=False)
        fig.text(0.5, 0.02, "Separate runs; mean ± sample SD of five timings. Fits use four means. "
                 "The proportional reference is not an asymptotic claim.", ha="center", fontsize=9)
        fig.tight_layout(rect=(0, 0.06, 1, 1))
        for extension in ("png", "pdf"):
            fig.savefig(output / f"{query.lower()}_log_log.{extension}", dpi=300, bbox_inches="tight")
        plt.close(fig)


def main():
    paths = input_paths()
    hashes = {str(p.relative_to(ROOT)).replace("\\", "/"): sha256(p) for p in paths}
    projection_metadata, plan_metadata = validate_metadata()
    # Reuse the team's validator; importing it does not execute its main().
    scaling = analyze(SOURCES[0]) + analyze(SOURCES[2])
    projection = analyze(SOURCES[3])
    intervals, regressions, points = scaling_tables(scaling)
    projected = projection_evidence(projection, projection_metadata, plan_metadata)
    plans = duckdb_plan_evidence(plan_metadata)
    require((len(intervals), len(regressions), len(points), len(projected)) == (72, 24, 96, 15),
            "Unexpected derived result coverage")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
    output = ROOT / "results" / OUTPUT_NAME / stamp
    figures = ROOT / "figures" / OUTPUT_NAME / stamp
    output.mkdir(parents=True, exist_ok=False)
    figures.mkdir(parents=True, exist_ok=False)
    metadata = {
        "status": "incomplete", "timestamp_utc": stamp,
        "scope": "Offline derived analysis only; no new query timings or database connections.",
        "analysis_environment": {"python": platform.python_version(), "platform": platform.platform()},
        "source_sha256": hashes,
        "implementation_sha256": {str(p.relative_to(ROOT)).replace("\\", "/"): sha256(p)
                                  for p in (Path(__file__).resolve(), ROOT / "scripts/analyze_benchmark_statistics.py")},
        "definitions": {
            "interval_exponent": "ln(T_end/T_start) / ln(N_end/N_start)",
            "power_fit": "Unweighted OLS log10(T_ms) = a + b*log10(N), fitted separately to four means or medians.",
            "r_squared_log10": "1 - SSE/SST in log10 latency space; undefined for a constant response.",
            "linear_fit": "Unweighted OLS T_ms = intercept + slope*N; R² is in latency space.",
            "rmse": "sqrt(SSE/number_of_points); descriptive residual size, not a standard error.",
            "plot_reference": "T proportional to N, anchored at PostgreSQL's same-run 100K mean.",
            "missing_values": "Empty CSV cells/null JSON mean unavailable; no invented zero counters.",
        },
        "limitations": [
            "Four sizes do not prove asymptotic complexity; no extrapolation or statistical significance claim.",
            "Fits use four summary points, not 20 independent dataset sizes; means and medians are not pooled.",
            "Original/reproduction runs, instrumentation, and latency benchmarks remain separate.",
            "R² on log latency and latency use different response spaces and are not directly comparable.",
            "Projection width also changes computation, types, and result width.",
            "Logical bytes, compressed counters, scan outputs, and heap accesses are not physical-device I/O.",
            "Textual DuckDB plans do not establish SIMD usage, late materialization, or skipped-row-group counts.",
        ],
    }
    write_json(output / "metadata.json", metadata)
    for filename, rows in (
        ("scaling_intervals.csv", intervals), ("scaling_regressions.csv", regressions),
        ("scaling_fitted_points.csv", points), ("projection_execution.csv", projected),
        ("duckdb_plan_evidence.csv", plans),
    ):
        write_csv(output / filename, rows)
    plot_scaling(scaling, regressions, figures)
    require(all(sha256(ROOT / p) == digest for p, digest in hashes.items()), "Input changed during analysis")
    write_json(output / "validation.json", {
        "status": "PASS", "source_configurations_validated": len(scaling) + len(projection),
        "raw_observations": 648, "warmups_excluded": 108, "retained_observations": 540,
        "projection_additional_statistic_checks": 360,
        "interval_identity_checks": len(intervals), "regression_series": len(regressions),
        "fitted_points": len(points), "projection_execution_rows": len(projected),
        "duckdb_plan_rows": len(plans), "inputs_unchanged": True,
    })
    metadata["output_sha256"] = {p.name: sha256(p) for p in sorted(output.iterdir()) if p.name != "metadata.json"}
    metadata["figure_sha256"] = {p.name: sha256(p) for p in sorted(figures.iterdir())}
    metadata["status"] = "complete"
    write_json(output / "metadata.json", metadata)
    (figures / "source.txt").write_text(
        f"Source: {output.relative_to(ROOT).as_posix()}\n"
        "Offline analysis of the committed original/reproduction Q1/Q6 measurements.\n"
        "Solid: observed mean ± sample SD; dashed: fitted descriptive power relation.\n"
        "Dotted: proportional-to-N reference anchored at PostgreSQL's 100K mean.\n"
        "Four sizes; no asymptotic-complexity or physical-I/O claim.\n", encoding="utf-8",
    )
    print(f"Validated 108 configurations; no benchmark executed. Results: {output.relative_to(ROOT)}")
    print(f"Figures: {figures.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
