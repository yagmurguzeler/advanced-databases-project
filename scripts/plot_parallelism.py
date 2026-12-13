"""Generate reproducible figures for the parallelism experiment."""

import csv
import hashlib
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np


ROOT = Path(__file__).resolve().parents[1]

PRIMARY = (
    ROOT / "results" / "parallelism"
    / "20261213T115239_777119Z"
)

DIAGNOSTICS = (
    ROOT / "results" / "parallelism_plans"
    / "20261213T115936_142031Z"
)

STATISTICS = (
    ROOT / "results" / "parallelism_statistics"
    / "20261213T120650_062281Z"
)

OUTPUT = (
    ROOT / "figures" / "parallelism"
    / PRIMARY.name
)

SIZES = (100000, 1000000)
WORKLOADS = ("Q1", "Q6", "Q3")
ENGINES = ("DuckDB", "ClickHouse", "PostgreSQL")
PARALLELISM = (1, 2, 4, 8)

COLORS = {
    "DuckDB": "#C58B00",
    "ClickHouse": "#277DA1",
    "PostgreSQL": "#7950A2",
}

MARKERS = {
    "DuckDB": "o",
    "ClickHouse": "s",
    "PostgreSQL": "^",
}

plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 10,
    "axes.titlesize": 11,
    "axes.labelsize": 10,
    "figure.titlesize": 15,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.grid": True,
    "grid.alpha": 0.22,
    "legend.frameon": False,
    "pdf.fonttype": 42,
    "ps.fonttype": 42,
})


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_csv(path):

    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def read_json(path):
    return json.loads(path.read_text())


def validate_sources():

    metadata = read_json(
        STATISTICS / "metadata.json"
    )

    assert metadata["status"] == "complete"

    assert metadata["primary_reference"] == str(
        PRIMARY.relative_to(ROOT)
    )

    assert metadata["diagnostic_reference"] == str(
        DIAGNOSTICS.relative_to(ROOT)
    )

    assert metadata["total_configurations"] == 72
    assert metadata["retained_measurements"] == 360
    assert metadata["diagnostic_configurations"] == 72
    assert metadata["diagnostic_timings_pooled"] is False

    verified = {}

    for category in (
        "reference_sha256",
        "implementation_sha256",
    ):

        for filename, digest in metadata[category].items():

            path = ROOT / filename

            assert sha256(path) == digest, filename

            verified[filename] = digest

    for filename, digest in metadata["output_sha256"].items():

        path = STATISTICS / filename

        assert sha256(path) == digest, filename

        verified[str(path.relative_to(ROOT))] = digest

    path = STATISTICS / "metadata.json"

    verified[str(path.relative_to(ROOT))] = sha256(path)

    print(
        f"{len(verified)} source and implementation "
        "hashes verified: PASS"
    )

    return verified


def configuration_key(record):

    return (
        int(record["rows"]),
        record["query"],
        record["engine"],
        int(record["parallelism"]),
    )


def load_configurations(filename):

    records = read_csv(STATISTICS / filename)

    lookup = {
        configuration_key(r): r
        for r in records
    }

    expected = {
        (n, q, engine, p)
        for n in SIZES
        for q in WORKLOADS
        for engine in ENGINES
        for p in PARALLELISM
    }

    assert len(records) == len(lookup) == 72
    assert set(lookup) == expected

    return lookup


def save_figure(fig, name):

    OUTPUT.mkdir(parents=True, exist_ok=True)

    for extension in ("png", "pdf"):

        path = OUTPUT / f"{name}.{extension}"

        fig.savefig(
            path,
            dpi=300,
            bbox_inches="tight",
            facecolor="white",
        )

        assert path.stat().st_size > 0

        print(path.relative_to(ROOT))

    plt.close(fig)


def add_footer(fig, text):

    fig.text(
        0.5,
        0.015,
        text,
        ha="center",
        va="bottom",
        fontsize=8,
        color="#555555",
        wrap=True,
    )


def size_label(n):
    return "100K" if n == 100000 else "1M"


def plot_performance(
    data,
    field,
    title,
    ylabel,
    filename,
    ideal=False,
    log_scale=False,
):

    fig, axes = plt.subplots(
        2, 3,
        figsize=(12.5, 7.5),
        sharex=True,
        sharey=not log_scale,
    )

    for i, n in enumerate(SIZES):

        for j, query in enumerate(WORKLOADS):

            ax = axes[i, j]

            for engine in ENGINES:

                values = [
                    float(data[n, query, engine, p][field])
                    for p in PARALLELISM
                ]

                ax.plot(
                    PARALLELISM,
                    values,
                    color=COLORS[engine],
                    marker=MARKERS[engine],
                    linewidth=1.8,
                    markersize=5,
                    label=engine,
                )

            if ideal:

                ideal_values = (
                    PARALLELISM
                    if field == "mean_speedup"
                    else [100] * 4
                )

                ax.plot(
                    PARALLELISM,
                    ideal_values,
                    color="#777777",
                    linestyle="--",
                    linewidth=1,
                    label="Ideal nominal scaling",
                )

            if log_scale:
                ax.set_yscale("log")

            ax.set_xscale("log", base=2)
            ax.set_xticks(PARALLELISM)
            ax.set_xticklabels(PARALLELISM)

            ax.set_title(
                f"{query} | {size_label(n)} lineitems"
            )

            if j == 0:
                ax.set_ylabel(ylabel)

            if i == 1:
                ax.set_xlabel("Nominal parallelism")

    handles, labels = axes[0, 0].get_legend_handles_labels()

    fig.legend(
        handles,
        labels,
        loc="upper center",
        bbox_to_anchor=(0.5, 0.925),
        ncol=len(labels),
    )

    fig.suptitle(title, y=0.985)

    fig.tight_layout(
        rect=(0, 0.055, 1, 0.86)
    )

    add_footer(
        fig,
        "Five retained repetitions per configuration. "
        "Nominal parallelism does not establish "
        "equivalent resource utilization.",
    )

    save_figure(fig, filename)


def plot_latency(data):

    plot_performance(
        data,
        field="mean_ms",
        title="Analytical query latency and parallelism",
        ylabel="Mean latency (ms, log scale)",
        filename="parallelism_latency",
        log_scale=True,
    )


def plot_speedup(data):

    plot_performance(
        data,
        field="mean_speedup",
        title="Within-engine parallel speedup",
        ylabel="Speedup relative to p=1",
        filename="parallelism_speedup",
        ideal=True,
    )


def plot_efficiency(data):

    plot_performance(
        data,
        field="mean_nominal_efficiency_pct",
        title="Nominal parallel scaling efficiency",
        ylabel="Nominal efficiency (%)",
        filename="parallelism_efficiency",
        ideal=True,
    )


def plot_marginal(data):

    transitions = ((1, 2), (2, 4), (4, 8))

    labels = [
        f"{a} to {b}"
        for a, b in transitions
    ]

    x = np.arange(len(transitions))
    width = 0.24

    fig, axes = plt.subplots(
        2, 3,
        figsize=(12.5, 7.5),
        sharey=True,
    )

    for i, n in enumerate(SIZES):

        for j, query in enumerate(WORKLOADS):

            ax = axes[i, j]

            for k, engine in enumerate(ENGINES):

                values = []

                for a, b in transitions:

                    previous = float(
                        data[n, query, engine, a]["mean_ms"]
                    )

                    current = float(
                        data[n, query, engine, b]["mean_ms"]
                    )

                    values.append(
                        100 * (1 - current / previous)
                    )

                ax.bar(
                    x + (k - 1) * width,
                    values,
                    width=width,
                    color=COLORS[engine],
                    label=engine,
                )

            ax.axhline(
                0,
                color="#555555",
                linewidth=0.8,
            )

            ax.set_xticks(x)
            ax.set_xticklabels(labels)

            ax.set_title(
                f"{query} | {size_label(n)} lineitems"
            )

            if j == 0:
                ax.set_ylabel("Mean latency reduction (%)")

            if i == 1:
                ax.set_xlabel("Parallelism transition")

    handles, labels = axes[0, 0].get_legend_handles_labels()

    fig.legend(
        handles,
        labels,
        loc="upper center",
        bbox_to_anchor=(0.5, 0.925),
        ncol=3,
    )

    fig.suptitle(
        "Marginal benefit of additional parallelism",
        y=0.985,
    )

    fig.tight_layout(
        rect=(0, 0.055, 1, 0.86)
    )

    add_footer(
        fig,
        "Positive values indicate faster execution; "
        "negative values indicate slower execution. "
        "All retained measurements are included.",
    )

    save_figure(
        fig,
        "parallelism_marginal",
    )


def plot_postgresql_workers(data):

    fig, axes = plt.subplots(
        2, 3,
        figsize=(12.5, 7.5),
        sharex=True,
        sharey=True,
    )

    x = np.arange(4)
    width = 0.24

    fields = (
        "postgresql_configured_worker_limit",
        "postgresql_max_workers_planned",
        "postgresql_max_workers_launched",
    )

    labels = (
        "Configured limit",
        "Planned workers",
        "Launched workers",
    )

    colors = (
        "#B8C0CC",
        "#7196B5",
        "#264D73",
    )

    for i, n in enumerate(SIZES):

        for j, query in enumerate(WORKLOADS):

            ax = axes[i, j]

            for k, field in enumerate(fields):

                values = [
                    int(
                        data[n, query, "PostgreSQL", p][field]
                    )
                    for p in PARALLELISM
                ]

                ax.bar(
                    x + (k - 1) * width,
                    values,
                    width=width,
                    color=colors[k],
                    label=labels[k],
                )

            ax.set_xticks(x)
            ax.set_xticklabels(PARALLELISM)
            ax.set_yticks(range(8))

            ax.set_title(
                f"{query} | {size_label(n)} lineitems"
            )

            if j == 0:
                ax.set_ylabel("Workers per Gather")

            if i == 1:
                ax.set_xlabel("Nominal parallelism")

    handles, labels = axes[0, 0].get_legend_handles_labels()

    fig.legend(
        handles,
        labels,
        loc="upper center",
        bbox_to_anchor=(0.5, 0.925),
        ncol=3,
    )

    fig.suptitle(
        "PostgreSQL cost-based parallel worker selection",
        y=0.985,
    )

    fig.tight_layout(
        rect=(0, 0.055, 1, 0.86)
    )

    add_footer(
        fig,
        "Separate EXPLAIN ANALYZE executions. "
        "Worker counts are per-Gather maxima "
        "and exclude the leader.",
    )

    save_figure(
        fig,
        "parallelism_postgresql_workers",
    )


def plot_native_diagnostics(data):

    fig, axes = plt.subplots(
        2, 3,
        figsize=(13, 7.5),
        sharex=True,
    )

    fields = (
        (
            "DuckDB",
            "duckdb_cpu_latency_ratio",
            "DuckDB CPU time / latency",
            "Profiling ratio",
        ),
        (
            "ClickHouse",
            "clickhouse_peak_threads_usage",
            "ClickHouse peak threads",
            "Peak threads",
        ),
        (
            "ClickHouse",
            "clickhouse_memory_usage_bytes",
            "ClickHouse query memory",
            "Memory (MiB)",
        ),
    )

    query_colors = {
        "Q1": "#277DA1",
        "Q6": "#D97706",
        "Q3": "#7950A2",
    }

    query_markers = {
        "Q1": "o",
        "Q6": "s",
        "Q3": "^",
    }

    for i, n in enumerate(SIZES):

        for j, (
            engine,
            field,
            title,
            ylabel,
        ) in enumerate(fields):

            ax = axes[i, j]

            for query in WORKLOADS:

                values = [
                    float(data[n, query, engine, p][field])
                    for p in PARALLELISM
                ]

                if field.endswith("_bytes"):
                    values = [
                        value / 2**20
                        for value in values
                    ]

                ax.plot(
                    PARALLELISM,
                    values,
                    color=query_colors[query],
                    marker=query_markers[query],
                    linewidth=1.8,
                    label=query,
                )

            if field == "duckdb_cpu_latency_ratio":

                ax.axhline(
                    1,
                    linestyle="--",
                    color="#777777",
                    linewidth=0.9,
                )

            if field == "clickhouse_peak_threads_usage":

                ax.plot(
                    PARALLELISM,
                    PARALLELISM,
                    linestyle="--",
                    color="#777777",
                    linewidth=0.9,
                    label="Configured max_threads",
                )

            ax.set_xscale("log", base=2)
            ax.set_xticks(PARALLELISM)
            ax.set_xticklabels(PARALLELISM)

            ax.set_title(
                f"{title}\n{size_label(n)} lineitems"
            )

            ax.set_ylabel(ylabel)

            if i == 1:
                ax.set_xlabel("Nominal parallelism")

    handles, labels = axes[0, 0].get_legend_handles_labels()

    fig.legend(
        handles,
        labels,
        loc="upper center",
        bbox_to_anchor=(0.5, 0.925),
        ncol=3,
    )

    fig.suptitle(
        "Engine-specific parallel execution diagnostics",
        y=0.985,
    )

    fig.tight_layout(
        rect=(0, 0.065, 1, 0.86)
    )

    add_footer(
        fig,
        "Separate diagnostic executions. "
        "DuckDB's CPU/latency ratio is not a thread count. "
        "ClickHouse's dashed diagonal denotes configured "
        "max_threads; its peak count may include "
        "additional execution threads.",
    )

    save_figure(
        fig,
        "parallelism_native_diagnostics",
    )


def plot_robustness():

    records = read_csv(
        STATISTICS / "robustness_summary.csv"
    )

    assert len(records) == 18

    metrics = (
        (
            "Best configuration\nagreement",
            "best_configuration_agreement",
        ),
        (
            "Complete ranking\nagreement",
            "complete_ranking_agreement",
        ),
        (
            "Adjacent direction\nagreement",
            "adjacent_direction_agreements",
        ),
        (
            "p=8 versus p=1\ndirection agreement",
            "p8_direction_agreement",
        ),
    )

    fig, axes = plt.subplots(
        1, 2,
        figsize=(12, 4.8),
        gridspec_kw={"width_ratios": [2.4, 1]},
    )

    ax = axes[0]

    x = np.arange(len(metrics))
    width = 0.34

    colors = ("#94A3B8", "#0D9488")

    for i, n in enumerate(SIZES):

        subset = [
            r for r in records
            if int(r["rows"]) == n
        ]

        assert len(subset) == 9

        values = []
        counts = []

        for _, field in metrics:

            if field == "adjacent_direction_agreements":

                count = sum(
                    int(r[field])
                    for r in subset
                )

                total = sum(
                    int(r["adjacent_comparisons"])
                    for r in subset
                )

            else:

                count = sum(
                    r[field] == "True"
                    for r in subset
                )

                total = len(subset)

            values.append(
                100 * count / total
            )

            counts.append(
                f"{count}/{total}"
            )

        bars = ax.bar(
            x + (i - 0.5) * width,
            values,
            width=width,
            color=colors[i],
            label=size_label(n),
        )

        ax.bar_label(
            bars,
            labels=counts,
            padding=3,
            fontsize=9,
        )

    ax.set_xticks(x)
    ax.set_xticklabels(
        [label for label, _ in metrics],
        fontsize=9,
    )

    ax.set_ylim(0, 115)
    ax.set_ylabel("Agreement (%)")
    ax.set_title("Mean versus median conclusions")
    ax.legend()

    ax = axes[1]

    counts = [
        sum(
            int(r["high_cv_configurations"])
            for r in records
            if int(r["rows"]) == n
        )
        for n in SIZES
    ]

    values = [
        100 * count / 36
        for count in counts
    ]

    bars = ax.bar(
        ["100K", "1M"],
        values,
        color=colors,
        width=0.55,
    )

    ax.bar_label(
        bars,
        labels=[
            f"{count}/36"
            for count in counts
        ],
        padding=3,
    )

    ax.set_ylim(0, 40)
    ax.set_ylabel("Configurations (%)")
    ax.set_title("High variability (CV >= 20%)")

    fig.suptitle(
        "Robustness of parallel scaling conclusions",
        y=0.985,
    )

    fig.tight_layout(
        rect=(0, 0.065, 1, 0.92)
    )

    add_footer(
        fig,
        "Descriptive comparisons based on five retained "
        "measurements per configuration. "
        "High-variability measurements are not excluded.",
    )

    save_figure(
        fig,
        "parallelism_robustness",
    )


FIGURES = (
    "parallelism_latency",
    "parallelism_speedup",
    "parallelism_efficiency",
    "parallelism_marginal",
    "parallelism_postgresql_workers",
    "parallelism_native_diagnostics",
    "parallelism_robustness",
)


def main():

    verified = validate_sources()

    descriptive = load_configurations(
        "descriptive_statistics.csv"
    )

    diagnostics = load_configurations(
        "execution_diagnostics.csv"
    )

    plot_latency(descriptive)
    plot_speedup(descriptive)
    plot_efficiency(descriptive)
    plot_marginal(descriptive)
    plot_postgresql_workers(diagnostics)
    plot_native_diagnostics(diagnostics)
    plot_robustness()

    lines = [
        "Parallelism experiment figures",
        "",
        f"Primary: {PRIMARY.relative_to(ROOT)}",
        f"Diagnostics: {DIAGNOSTICS.relative_to(ROOT)}",
        f"Statistics: {STATISTICS.relative_to(ROOT)}",
        f"Matplotlib: {matplotlib.__version__}",
        f"NumPy: {np.__version__}",
        "",
        "Verified source SHA-256 digests:",
    ]

    for filename, digest in sorted(verified.items()):

        lines.append(
            f"{digest}  {filename}"
        )

    lines.extend([
        "",
        "Plotting implementation SHA-256:",
        f"{sha256(Path(__file__))}  "
        "scripts/plot_parallelism.py",
        "",
        "Generated figure SHA-256 digests:",
    ])

    for name in FIGURES:

        for extension in ("png", "pdf"):

            path = OUTPUT / f"{name}.{extension}"

            lines.append(
                f"{sha256(path)}  {path.name}"
            )

    (OUTPUT / "source.txt").write_text(
        "\n".join(lines) + "\n"
    )

    expected = {
        f"{name}.{extension}"
        for name in FIGURES
        for extension in ("png", "pdf")
    } | {"source.txt"}

    assert {
        path.name
        for path in OUTPUT.iterdir()
    } == expected

    print("\n===== FIGURE COVERAGE =====")
    print("Figures:", len(FIGURES))
    print("PNG files:", len(FIGURES))
    print("PDF files:", len(FIGURES))
    print("Provenance files: 1")
    print("Total files: 15")

    print("\nALL PARALLELISM FIGURES GENERATED.")
    print(f"Output: {OUTPUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
