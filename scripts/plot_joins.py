"""Plot validated multi-table analytical join experiments."""

import argparse
import csv
import hashlib
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np

from matplotlib.ticker import FuncFormatter


ROOT = Path(__file__).resolve().parents[1]

SIZES = [1000, 10000, 100000, 1000000]
SIZE_LABELS = ["1K", "10K", "100K", "1M"]

ENGINES = ["DuckDB", "ClickHouse", "PostgreSQL"]

COLORS = {
    "DuckDB": "#D4A72C",
    "ClickHouse": "#DF8638",
    "PostgreSQL": "#477DB3",
}

MARKERS = {
    "DuckDB": "o",
    "ClickHouse": "s",
    "PostgreSQL": "^",
}

EXPECTED_RESULTS = {
    1000: 2,
    10000: 10,
    100000: 10,
    1000000: 10,
}

CV_THRESHOLD = 20

plt.rcParams.update({
    "font.size": 11,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "figure.dpi": 140,
    "pdf.fonttype": 42,
})


def read_csv(directory, name):
    with (directory / f"{name}.csv").open(
        newline=""
    ) as f:
        return list(csv.DictReader(f))


def read_json(directory, name):
    return json.loads(
        (directory / f"{name}.json").read_text()
    )


def sha256(path):
    return hashlib.sha256(
        path.read_bytes()
    ).hexdigest()


def save(fig, output, name):

    fig.tight_layout(
        rect=(0, 0.065, 1, 1)
        if fig.texts
        else (0, 0, 1, 1)
    )

    for extension in ("png", "pdf"):
        path = output / f"{name}.{extension}"

        fig.savefig(
            path,
            dpi=220,
            bbox_inches="tight",
        )

    plt.close(fig)

    print(f"Generated: {name}")


def format_scale(ax):

    ax.set_xscale("log")
    ax.set_xticks(SIZES, SIZE_LABELS)
    ax.set_xlabel("Number of lineitems")
    ax.grid(alpha=0.2)


def statistics_map(rows):

    lookup = {
        (int(r["rows"]), r["engine"]): r
        for r in rows
    }

    assert len(rows) == 12

    assert set(lookup) == {
        (n, engine)
        for n in SIZES
        for engine in ENGINES
    }

    return lookup


def plot_scaling(stats, output):

    fig, ax = plt.subplots(figsize=(9, 5))

    for engine in ENGINES:

        means = [
            float(stats[n, engine]["mean_ms"])
            for n in SIZES
        ]

        errors = [
            float(stats[n, engine]["stdev_ms"])
            for n in SIZES
        ]

        ax.errorbar(
            SIZES,
            means,
            yerr=errors,
            marker=MARKERS[engine],
            color=COLORS[engine],
            linewidth=2,
            markersize=6,
            capsize=4,
            label=engine,
        )

    format_scale(ax)

    ax.set_yscale("log")
    ax.set_ylabel("Client wall time (ms, log scale)")
    ax.set_title(
        "Three-table analytical join performance"
    )

    ax.legend()

    fig.text(
        0.5, 0.01,
        "Adapted TPC-H Q3; mean ± sample SD; "
        "five measured repetitions per configuration.",
        ha="center",
        fontsize=9,
    )

    fig.subplots_adjust(bottom=0.15)

    save(fig, output, "q3_scaling")


def plot_speedups(stats, output):

    fig, ax = plt.subplots(figsize=(9, 5))

    for engine in ("DuckDB", "ClickHouse"):

        for metric, style in (
            ("mean", "-"),
            ("median", "--"),
        ):

            values = [
                float(stats[n, engine][
                    f"{metric}_speedup_vs_pg"
                ])
                for n in SIZES
            ]

            ax.plot(
                SIZES,
                values,
                color=COLORS[engine],
                marker=MARKERS[engine],
                linestyle=style,
                linewidth=2,
                label=f"{engine} ({metric})",
            )

    ax.axhline(
        1,
        color=COLORS["PostgreSQL"],
        linestyle=":",
        linewidth=1.5,
        label="PostgreSQL baseline",
    )

    format_scale(ax)

    ax.set_yscale("log")

    ax.set_ylabel(
        "PostgreSQL latency / engine latency"
    )

    ax.set_title(
        "Q3 speedup relative to PostgreSQL"
    )

    ax.yaxis.set_major_formatter(
        FuncFormatter(lambda value, _: f"{value:g}x")
    )

    ax.legend(ncol=2)

    save(fig, output, "q3_speedups")


def plot_distributions(raw, output):

    fig, ax = plt.subplots(figsize=(8, 5))

    groups = []

    for engine in ENGINES:

        values = [
            float(r["seconds"]) * 1000
            for r in raw
            if int(r["rows"]) == 1000000
            and r["engine"] == engine
            and r["warmup"] == "False"
        ]

        assert len(values) == 5

        groups.append(values)

    boxes = ax.boxplot(
        groups,
        tick_labels=ENGINES,
        patch_artist=True,
        whis=(0, 100),
        showmeans=True,
        showfliers=False,
        widths=0.45,
    )

    for i, engine in enumerate(ENGINES):

        color = COLORS[engine]

        boxes["boxes"][i].set_facecolor(color)
        boxes["boxes"][i].set_alpha(0.25)

        boxes["medians"][i].set_color("black")

        offsets = np.linspace(-0.12, 0.12, 5)

        ax.scatter(
            i + 1 + offsets,
            groups[i],
            color=color,
            edgecolors="black",
            linewidths=0.4,
            s=35,
            zorder=4,
        )

    ax.set_ylabel("Client wall time (ms)")

    ax.set_title(
        "Q3 measurement distributions at 1M lineitems"
    )

    ax.grid(axis="y", alpha=0.2)

    ax.text(
        0.02, 0.97,
        "Five observations per engine\n"
        "Whiskers: minimum–maximum\n"
        "Green triangle: mean",
        transform=ax.transAxes,
        va="top",
        fontsize=9,
    )

    save(fig, output, "q3_distributions")


def plot_variability(stats, output):

    fig, ax = plt.subplots(figsize=(9, 5))

    x = np.arange(len(SIZES))
    width = 0.25

    for i, engine in enumerate(ENGINES):

        values = [
            float(stats[n, engine]["cv_pct"])
            for n in SIZES
        ]

        bars = ax.bar(
            x + (i - 1) * width,
            values,
            width,
            color=COLORS[engine],
            label=engine,
        )

        ax.bar_label(
            bars,
            labels=[f"{v:.1f}" for v in values],
            padding=3,
            fontsize=8,
        )

    ax.axhline(
        CV_THRESHOLD,
        color="#B91C1C",
        linestyle="--",
        linewidth=1.3,
        label="Exploratory threshold (20%)",
    )

    ax.set_xticks(x, SIZE_LABELS)
    ax.set_xlabel("Number of lineitems")
    ax.set_ylabel("Coefficient of variation (%)")
    ax.set_ylim(0, 32)

    ax.set_title(
        "Q3 measurement variability across scales"
    )

    ax.legend(ncol=2)
    ax.grid(axis="y", alpha=0.2)

    save(fig, output, "q3_variability")


def plot_cardinalities(cardinalities, datasets, output):

    logical = {
        int(r["rows"]): r
        for r in cardinalities
    }

    physical = {
        int(r["rows"]): r
        for r in datasets
    }

    assert set(logical) == set(SIZES)
    assert set(physical) == set(SIZES)

    n = 1000000
    r = logical[n]
    d = physical[n]

    labels = [
        "Customers",
        "Orders",
        "Lineitems",
    ]

    totals = [
        int(d["customer_rows"]),
        int(d["orders_rows"]),
        int(d["lineitem_rows"]),
    ]

    filtered = [
        int(r["filtered_customers"]),
        int(r["filtered_orders"]),
        int(r["filtered_lineitems"]),
    ]

    fig, axes = plt.subplots(
        1, 2,
        figsize=(12, 5),
    )

    ax = axes[0]

    x = np.arange(len(labels))
    width = 0.35

    ax.bar(
        x - width / 2,
        totals,
        width,
        label="Input relation",
        color="#64748b",
    )

    ax.bar(
        x + width / 2,
        filtered,
        width,
        label="After local predicate",
        color="#0d9488",
    )

    ax.set_xticks(x, labels)
    ax.set_yscale("log")
    ax.set_ylabel("Rows (log scale)")
    ax.set_title("Relation-level filtering")
    ax.legend()
    ax.grid(axis="y", alpha=0.2)

    ax = axes[1]

    stages = [
        "Filtered customer–orders join",
        "Qualifying lineitems",
        "Revenue groups",
        "Final result",
    ]

    values = [
        int(r["filtered_customer_orders_join"]),
        int(r["qualifying_lineitems"]),
        int(r["qualifying_order_groups"]),
        EXPECTED_RESULTS[n],
    ]

    bars = ax.barh(
        stages,
        values,
        color="#0d9488",
    )

    ax.bar_label(
        bars,
        labels=[f"{v:,}" for v in values],
        padding=4,
        fontsize=9,
    )

    ax.set_xscale("log")
    ax.set_xlim(1, max(values) * 4)
    ax.invert_yaxis()
    ax.set_xlabel("Rows (log scale)")
    ax.set_title("Join and aggregation outputs")
    ax.grid(axis="x", alpha=0.2)

    fig.suptitle(
        "Logical Q3 cardinalities at 1M lineitems"
    )

    save(fig, output, "q3_cardinalities")


def plot_estimation_errors(operators, output):

    stages = [
        "Customer scan",
        "Orders scan",
        "Lineitem scan",
        "Customer–orders join",
        "Final join",
    ]

    ratios = {
        stage: []
        for stage in stages
    }

    for n in SIZES:

        subset = [
            r for r in operators
            if int(r["rows"]) == n
        ]

        scans = {
            r["relation"]: r
            for r in subset
            if r["operator"] == "Seq Scan"
        }

        assert set(scans) == {
            "customer",
            "orders",
            "lineitem",
        }

        joins = [
            r for r in subset
            if r["operator"] == "Hash Join"
        ]

        assert len(joins) == 2

        first = [
            r for r in joins
            if "o_custkey" in r["hash_condition"]
            and "c_custkey" in r["hash_condition"]
        ]

        final = [
            r for r in joins
            if "l_orderkey" in r["hash_condition"]
            and "o_orderkey" in r["hash_condition"]
        ]

        assert len(first) == 1
        assert len(final) == 1

        selected = [
            scans["customer"],
            scans["orders"],
            scans["lineitem"],
            first[0],
            final[0],
        ]

        for stage, r in zip(stages, selected):

            estimated = float(r["estimated_rows"])
            actual = float(r["actual_rows_per_loop"])

            assert actual > 0
            assert estimated > 0
            assert int(r["actual_loops"]) == 1

            ratios[stage].append(
                estimated / actual
            )

    fig, ax = plt.subplots(figsize=(10, 5))

    for stage in stages:

        is_final = stage == "Final join"

        ax.plot(
            SIZES,
            ratios[stage],
            marker="o",
            linewidth=2.8 if is_final else 1.5,
            alpha=1 if is_final else 0.8,
            label=stage,
        )

    ax.axhline(
        1,
        color="black",
        linestyle="--",
        linewidth=1,
        label="Exact estimate",
    )

    format_scale(ax)

    ax.set_yscale("log")

    ax.set_ylabel(
        "Estimated rows / actual rows"
    )

    ax.set_title(
        "PostgreSQL cardinality estimation accuracy"
    )

    ax.legend(ncol=2)

    save(fig, output, "q3_estimation_errors")


def plot_join_orientation(cardinalities, plans, output):

    logical = {
        int(r["rows"]): r
        for r in cardinalities
    }

    r = logical[1000000]

    duckdb_plan = (
        plans / "duckdb_1000000_analyze.txt"
    ).read_text()

    clickhouse_plan = (
        plans / "clickhouse_1000000_plan.txt"
    ).read_text()

    clickhouse_pipeline = (
        plans / "clickhouse_1000000_pipeline.txt"
    ).read_text()

    assert duckdb_plan.count("HASH_JOIN") == 2

    assert (
        clickhouse_plan.count(
            "Algorithm: ConcurrentHashJoin"
        ) == 2
    )

    assert (
        clickhouse_pipeline.count(
            "FillingRightJoinSide"
        ) == 2
    )

    configurations = [
        "DuckDB",
        "ClickHouse",
        "PostgreSQL",
    ]

    values = {
        "DuckDB": [
            int(r["filtered_customers"]),
            int(r["filtered_customer_orders_join"]),
        ],
        "ClickHouse": [
            int(r["filtered_orders"]),
            int(r["filtered_lineitems"]),
        ],
        "PostgreSQL": [
            int(r["filtered_customers"]),
            int(r["filtered_customer_orders_join"]),
        ],
    }

    fig, ax = plt.subplots(figsize=(10, 5.5))

    x = np.arange(2)
    width = 0.25

    for i, engine in enumerate(configurations):

        bars = ax.bar(
            x + (i - 1) * width,
            values[engine],
            width,
            color=COLORS[engine],
            label=engine,
        )

        ax.bar_label(
            bars,
            labels=[
                f"{v:,}"
                for v in values[engine]
            ],
            padding=4,
            fontsize=9,
        )

    ax.set_xticks(
        x,
        [
            "Customers–orders join",
            "Intermediate–lineitems join",
        ],
    )

    ax.set_yscale("log")
    ax.set_ylim(1000, 2000000)

    ax.set_ylabel(
        "Logical build-input rows (log scale)"
    )

    ax.set_title(
        "Observed hash-join orientation at 1M lineitems"
    )

    ax.legend()
    ax.grid(axis="y", alpha=0.2)

    fig.text(
        0.5,
        0.015,
        "Logical qualifying cardinalities associated with "
        "observed build sides; not measured hash-table sizes.",
        ha="center",
        fontsize=9,
    )

    save(fig, output, "q3_join_orientation")


def validate_sources(source, statistics, plans):

    for directory in (source, statistics, plans):

        assert directory.is_dir(), directory

        metadata = read_json(
            directory,
            "metadata",
        )

        assert metadata["status"] == "complete"

    metadata = read_json(
        statistics,
        "metadata",
    )

    assert metadata["configurations"] == 12
    assert metadata["raw_observations"] == 72
    assert metadata["measured_observations"] == 60
    assert metadata["additional_exclusions"] == 0

    assert (
        ROOT / metadata["source_directory"]
    ).resolve() == source

    for relative, expected in (
        metadata["source_sha256"].items()
    ):

        path = ROOT / relative

        assert sha256(path) == expected, path

    implementation = (
        ROOT / metadata["statistics_implementation"]
    )

    assert sha256(implementation) == (
        metadata["statistics_implementation_sha256"]
    )

    entrypoint = ROOT / metadata["analysis_entrypoint"]

    assert sha256(entrypoint) == (
        metadata["analysis_entrypoint_sha256"]
    )

    raw = read_csv(source, "raw")
    datasets = read_csv(
        source,
        "dataset_cardinalities",
    )

    stats = read_csv(
        statistics,
        "descriptive_statistics",
    )

    cardinalities = read_csv(
        plans,
        "cardinalities",
    )

    operators = read_csv(
        plans,
        "postgresql_operators",
    )

    clickhouse = read_csv(
        plans,
        "clickhouse_runtime",
    )

    assert len(raw) == 72
    assert len(stats) == 12
    assert len(datasets) == 4
    assert len(cardinalities) == 4
    assert len(clickhouse) == 4

    assert all(
        r["validation"] == "PASS"
        for r in raw + cardinalities + clickhouse
    )

    assert sum(
        r["warmup"] == "True"
        for r in raw
    ) == 12

    assert {
        int(r["rows"])
        for r in operators
    } == set(SIZES)

    assert {
        int(r["rows"])
        for r in clickhouse
    } == set(SIZES)

    assert all(
        int(r["result_rows"])
        == EXPECTED_RESULTS[int(r["rows"])]
        for r in raw + clickhouse
    )

    assert all(
        r["query_cache_usage"] == "None"
        for r in clickhouse
    )

    dataset_map = {
        int(r["rows"]): r
        for r in datasets
    }

    for r in cardinalities:

        n = int(r["rows"])
        d = dataset_map[n]

        assert int(d["lineitem_rows"]) == n

        assert int(d["total_rows"]) == sum(
            int(d[field])
            for field in (
                "customer_rows",
                "orders_rows",
                "lineitem_rows",
            )
        )

        for logical, total in (
            ("filtered_customers", "customer_rows"),
            ("filtered_orders", "orders_rows"),
            ("filtered_lineitems", "lineitem_rows"),
        ):

            assert (
                0 < int(r[logical]) <= int(d[total])
            )

        assert (
            int(r["qualifying_order_groups"])
            <= int(r["qualifying_lineitems"])
            <= int(r["filtered_lineitems"])
        )

    print("Source provenance: PASS")
    print("Evidence coverage: PASS")
    print("Logical cardinality checks: PASS")

    return (
        raw,
        datasets,
        statistics_map(stats),
        cardinalities,
        operators,
    )


def main():

    parser = argparse.ArgumentParser(
        description=__doc__
    )

    parser.add_argument(
        "--source",
        required=True,
        type=Path,
    )

    parser.add_argument(
        "--statistics",
        required=True,
        type=Path,
    )

    parser.add_argument(
        "--plans",
        required=True,
        type=Path,
    )

    args = parser.parse_args()

    source = args.source.resolve()
    statistics = args.statistics.resolve()
    plans = args.plans.resolve()

    (
        raw,
        datasets,
        stats,
        cardinalities,
        operators,
    ) = validate_sources(
        source,
        statistics,
        plans,
    )

    output = (
        ROOT
        / "figures"
        / "joins"
        / source.name
    )

    output.mkdir(
        parents=True,
        exist_ok=True,
    )

    plot_scaling(stats, output)
    plot_speedups(stats, output)
    plot_distributions(raw, output)
    plot_variability(stats, output)

    plot_cardinalities(
        cardinalities,
        datasets,
        output,
    )

    plot_estimation_errors(
        operators,
        output,
    )

    plot_join_orientation(
        cardinalities,
        plans,
        output,
    )

    evidence_files = [
        source / "raw.csv",
        source / "summary.csv",
        source / "metadata.json",
        source / "dataset_cardinalities.csv",
        statistics / "metadata.json",
        statistics / "descriptive_statistics.csv",
        plans / "metadata.json",
        plans / "cardinalities.csv",
        plans / "postgresql_operators.csv",
        plans / "clickhouse_runtime.csv",
        plans / "duckdb_1000000_analyze.txt",
        plans / "clickhouse_1000000_plan.txt",
        plans / "clickhouse_1000000_pipeline.txt",
    ]

    provenance = [
        "Multi-table analytical join figures",
        "",
        f"Benchmark: {source.relative_to(ROOT)}",
        f"Statistics: {statistics.relative_to(ROOT)}",
        f"Plans: {plans.relative_to(ROOT)}",
        f"Matplotlib: {matplotlib.__version__}",
        "",
        "Evidence SHA-256:",
    ]

    provenance.extend(
        f"{sha256(path)}  {path.relative_to(ROOT)}"
        for path in evidence_files
    )

    provenance.extend([
        "",
        "Repeated benchmark timings and diagnostic "
        "execution plans are separate experiments.",
        "Scale denotes the number of lineitems.",
        "Error bars denote sample standard deviation.",
        "Build-input cardinalities are logical counts, "
        "not measured hash-table sizes.",
    ])

    (output / "source.txt").write_text(
        "\n".join(provenance) + "\n"
    )

    print("\nALL JOIN FIGURES GENERATED.")
    print(f"Output: {output.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
