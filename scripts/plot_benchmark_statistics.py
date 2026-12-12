"""Plot validated descriptive benchmark statistics."""

import argparse
import csv
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter

ROOT = Path(__file__).resolve().parents[1]

EXPERIMENTS = {
    "original_scaling": "Original scaling",
    "original_writes": "Original writes",
    "reproduction": "Reproduction",
    "projection": "Projection",
}

ENGINES = ["DuckDB", "ClickHouse", "PostgreSQL"]


def read_csv(path):
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def save(fig, out, name):
    fig.tight_layout()

    for extension in ("png", "pdf"):
        fig.savefig(
            out / f"{name}.{extension}",
            dpi=200,
            bbox_inches="tight",
        )

    plt.close(fig)
    print(f"Generated: {name}")


def plot_variability(rows, out):
    fig, ax = plt.subplots(figsize=(9, 5))

    groups = [
        [
            float(r["cv_pct"])
            for r in rows
            if r["experiment"] == name
        ]
        for name in EXPERIMENTS
    ]

    ax.boxplot(groups)

    for i, values in enumerate(groups, start=1):
        ax.scatter(
            [i] * len(values),
            values,
            alpha=0.4,
            s=15,
        )

    ax.axhline(
        20,
        linestyle="--",
        label="Exploratory CV threshold (20%)",
    )

    ax.set_xticks(
        range(1, len(groups) + 1),
        list(EXPERIMENTS.values()),
    )

    ax.set_ylabel("Coefficient of variation (%)")
    ax.set_title("Measurement variability across experiments")
    ax.legend()
    ax.grid(axis="y", alpha=0.2)

    save(fig, out, "variability_by_experiment")


def plot_rank_agreement(rows, out):
    fig, ax = plt.subplots(figsize=(9, 4.5))

    labels = []
    unchanged = []
    changed = []

    for name, label in EXPERIMENTS.items():
        subset = [
            r for r in rows
            if r["experiment"] == name
        ]

        matches = sum(
            r["mean_rank"] == r["median_rank"]
            for r in subset
        )

        labels.append(label)
        unchanged.append(100 * matches / len(subset))
        changed.append(
            100 * (len(subset) - matches) / len(subset)
        )

    ax.barh(
        labels,
        unchanged,
        label="Unchanged rank",
    )

    ax.barh(
        labels,
        changed,
        left=unchanged,
        label="Changed rank",
    )

    for i, value in enumerate(unchanged):
        ax.text(
            value / 2,
            i,
            f"{value:.1f}%",
            ha="center",
            va="center",
            color="white",
            fontweight="bold",
        )

    ax.set_xlim(0, 100)
    ax.xaxis.set_major_formatter(
        PercentFormatter(xmax=100)
    )

    ax.set_title("Mean versus median ranking agreement")
    ax.set_xlabel("Share of configurations")
    ax.legend(loc="lower center", bbox_to_anchor=(0.5, -0.3))
    ax.invert_yaxis()

    save(fig, out, "mean_median_agreement")


def plot_reproduction(rows, out):
    fig, axes = plt.subplots(
        1, 2,
        figsize=(11, 5),
        sharey=True,
    )

    for ax, query in zip(axes, ("Q1", "Q6")):
        subset = {
            r["engine"]: r
            for r in rows
            if int(r["rows"]) == 1000000
            and r["workload"] == query
        }

        assert set(subset) == set(ENGINES)

        x = list(range(len(ENGINES)))
        width = 0.35

        ax.bar(
            [i - width / 2 for i in x],
            [
                float(subset[e]["original_mean_ms"])
                for e in ENGINES
            ],
            width,
            label="Original",
        )

        ax.bar(
            [i + width / 2 for i in x],
            [
                float(subset[e]["reproduction_mean_ms"])
                for e in ENGINES
            ],
            width,
            label="Reproduction",
        )

        ax.set_xticks(x, ENGINES)
        ax.set_title(query)
        ax.set_yscale("log")
        ax.grid(axis="y", alpha=0.2)

    axes[0].set_ylabel("Mean latency (ms, log scale)")
    axes[1].legend()

    fig.suptitle(
        "Independent analytical reproduction — 1M rows"
    )

    save(fig, out, "analytical_reproduction_1m")


def plot_individual_runs(rows, metadata, out):
    sources = dict(
        zip(EXPERIMENTS, metadata["sources"])
    )

    workload_fields = {
        "original_scaling": "query",
        "original_writes": "operation",
        "reproduction": "query",
        "projection": "projection",
    }

    raw = {
        name: read_csv(ROOT / path)
        for name, path in sources.items()
    }

    selected = sorted(
        rows,
        key=lambda r: float(r["cv_pct"]),
        reverse=True,
    )[:6]

    fig, axes = plt.subplots(
        3, 2,
        figsize=(12, 10),
    )

    for ax, row in zip(axes.flat, selected):
        experiment = row["experiment"]
        field = workload_fields[experiment]

        observations = sorted(
            [
                r for r in raw[experiment]
                if int(r["rows"]) == int(row["rows"])
                and r[field] == row["workload"]
                and r["engine"] == row["engine"]
                and r["warmup"] == "False"
            ],
            key=lambda r: int(r["run"]),
        )

        assert len(observations) == 5
        assert [
            int(r["run"]) for r in observations
        ] == [2, 3, 4, 5, 6]

        runs = [int(r["run"]) for r in observations]

        times = [
            1000 * float(r["seconds"])
            for r in observations
        ]

        ax.plot(runs, times, marker="o")

        ax.axhline(
            float(row["mean_ms"]),
            linestyle="--",
            label="Mean",
        )

        ax.axhline(
            float(row["median_ms"]),
            linestyle=":",
            label="Median",
        )

        ax.set_title(
            f"{EXPERIMENTS[experiment]} | "
            f"{int(row['rows']):,} rows\n"
            f"{row['engine']} — {row['workload']} "
            f"(CV {float(row['cv_pct']):.1f}%)",
            fontsize=10,
        )

        ax.set_xticks(runs)
        ax.set_xlabel("Measured repetition")
        ax.set_ylabel("Latency (ms)")
        ax.grid(alpha=0.2)
        ax.legend(fontsize=8)

    fig.suptitle(
        "Six configurations with highest relative variability"
    )

    save(fig, out, "individual_run_variability")


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--source",
        required=True,
        type=Path,
    )

    args = parser.parse_args()
    source = args.source.resolve()

    metadata = json.loads(
        (source / "metadata.json").read_text()
    )

    assert metadata["status"] == "complete"

    rows = read_csv(
        source / "descriptive_statistics.csv"
    )

    comparison = read_csv(
        source / "reproduction_comparison.csv"
    )

    assert len(rows) == 140
    assert len(comparison) == 24

    out = ROOT / "figures" / "statistics" / source.name
    out.mkdir(parents=True, exist_ok=True)

    plot_variability(rows, out)
    plot_rank_agreement(rows, out)
    plot_reproduction(comparison, out)
    plot_individual_runs(rows, metadata, out)

    (out / "source.txt").write_text(
        str(source.relative_to(ROOT)) + "\n"
    )

    print(f"\nFigures: {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
