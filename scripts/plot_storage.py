"""Generate figures from a complete physical storage experiment."""

import argparse
import csv
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt


ROOT = Path(__file__).resolve().parents[1]

SIZES = (1000, 10000, 100000, 1000000)
ENGINES = ("DuckDB", "ClickHouse", "PostgreSQL")

COLORS = {
    "DuckDB": "#C49A18",
    "ClickHouse": "#D97706",
    "PostgreSQL": "#3975B7",
}

MARKERS = {
    "DuckDB": "o",
    "ClickHouse": "s",
    "PostgreSQL": "^",
}

LABELS = ("1K", "10K", "100K", "1M")


def read_csv(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def save(fig, output, name):
    fig.tight_layout()

    for extension in ("png", "pdf"):
        path = output / f"{name}.{extension}"

        fig.savefig(
            path,
            dpi=300,
            bbox_inches="tight",
        )

        print(f"Saved {path}")

    plt.close(fig)


def scaling_plot(data, metric, ylabel, title,
                 output, name, log_y=False):

    fig, ax = plt.subplots(figsize=(8, 5))

    for engine in ENGINES:
        values = [
            float(data[n, engine][metric])
            for n in SIZES
        ]

        ax.plot(
            SIZES,
            values,
            color=COLORS[engine],
            marker=MARKERS[engine],
            linewidth=2,
            markersize=7,
            label=engine,
        )

    ax.set_xscale("log")

    if log_y:
        ax.set_yscale("log")

    ax.set_xticks(SIZES)
    ax.set_xticklabels(LABELS)

    ax.set_xlabel("Number of lineitem rows")
    ax.set_ylabel(ylabel)
    ax.set_title(title)

    ax.grid(True, alpha=0.25)
    ax.legend()

    save(fig, output, name)


def million_rows_plot(data, output):
    n = 1000000

    values = [
        float(data[n, engine]["storage_mib"])
        for engine in ENGINES
    ]

    fig, ax = plt.subplots(figsize=(7, 5))

    bars = ax.bar(
        ENGINES,
        values,
        color=[COLORS[e] for e in ENGINES],
        width=0.6,
    )

    ax.bar_label(
        bars,
        labels=[f"{v:.2f} MiB" for v in values],
        padding=5,
    )

    ax.set_ylim(0, max(values) * 1.18)

    ax.set_ylabel("Storage footprint (MiB)")
    ax.set_title("Physical storage at one million rows")
    ax.grid(axis="y", alpha=0.25)
    ax.set_axisbelow(True)

    save(fig, output, "storage_one_million")


def column_compression_plot(source, output):
    path = source / "clickhouse_columns.csv"

    if not path.exists():
        print("No Wide-part column statistics available.")
        return

    rows = [
        r for r in read_csv(path)
        if int(r["rows"]) == 1000000
    ]

    if not rows:
        print("No 1M Wide-part column statistics available.")
        return

    assert len(rows) == 16

    coverage_values = {
        float(r["coverage"]) for r in rows
    }

    assert len(coverage_values) == 1

    coverage = coverage_values.pop()

    rows.sort(
        key=lambda r: float(r["compression_ratio"])
    )

    labels = [r["column"] for r in rows]

    values = [
        float(r["compression_ratio"])
        for r in rows
    ]

    fig, ax = plt.subplots(figsize=(9, 7))

    bars = ax.barh(
        labels,
        values,
        color=[
            COLORS["ClickHouse"]
            if v >= 1 else "#94A3B8"
            for v in values
        ],
    )

    ax.bar_label(
        bars,
        labels=[f"{v:.2f}x" for v in values],
        padding=4,
        fontsize=9,
    )

    ax.axvline(
        1,
        color="#555555",
        linestyle="--",
        linewidth=1,
        label="No size reduction",
    )

    ax.set_xlim(0, max(values) * 1.18)

    ax.set_xlabel(
        "Uncompressed bytes / compressed bytes"
    )

    ax.set_title(
        "ClickHouse compression by column\n"
        f"Wide parts only ({coverage:.0%} row coverage)"
    )

    ax.grid(axis="x", alpha=0.25)
    ax.set_axisbelow(True)
    ax.legend(loc="lower right")

    save(fig, output, "clickhouse_column_compression")


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--source",
        required=True,
        type=Path,
        help="Complete storage experiment directory.",
    )

    args = parser.parse_args()
    source = args.source.resolve()

    metadata = json.loads(
        (source / "metadata.json").read_text()
    )

    if metadata["status"] != "complete":
        raise ValueError("Storage experiment is incomplete.")

    rows = read_csv(source / "summary.csv")

    data = {
        (int(r["rows"]), r["engine"]): r
        for r in rows
    }

    expected = {
        (n, e)
        for n in SIZES
        for e in ENGINES
    }

    assert len(rows) == 12
    assert set(data) == expected

    for row in rows:
        assert float(row["storage_bytes"]) > 0
        assert float(row["bytes_per_row"]) > 0

    output = ROOT / "figures/storage" / source.name
    output.mkdir(parents=True, exist_ok=True)

    plt.rcParams.update({
        "font.size": 11,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "figure.facecolor": "white",
    })

    scaling_plot(
        data,
        "storage_mib",
        "Storage footprint (MiB)",
        "Physical storage scaling",
        output,
        "storage_scaling",
        log_y=True,
    )

    scaling_plot(
        data,
        "bytes_per_row",
        "Storage bytes per row",
        "Storage efficiency across dataset sizes",
        output,
        "bytes_per_row",
    )

    million_rows_plot(data, output)

    column_compression_plot(source, output)

    (output / "source.txt").write_text(
        f"Source: {source.relative_to(ROOT)}\n"
        "Measurement boundaries:\n"
        + "\n".join(
            f"{engine}: {description}"
            for engine, description in
            metadata["measurement_boundaries"].items()
        )
        + "\n"
    )

    print("\nStorage figures generated successfully.")


if __name__ == "__main__":
    main()
