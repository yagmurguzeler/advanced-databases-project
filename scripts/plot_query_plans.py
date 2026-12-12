"""Visualize validated execution diagnostics."""

import argparse
import csv
import json

from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np


ROOT = Path(__file__).resolve().parents[1]

WIDTHS = (1, 2, 4, 8, 16)

CH_COLOR = "#D97706"
PG_COLOR = "#3975B7"
SECONDARY_COLOR = "#94A3B8"
MATCH_COLOR = "#29966C"


def read_csv(path):
    with path.open(newline="") as f:
        return {
            row["query"]: row
            for row in csv.DictReader(f)
        }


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


def annotate(ax, bars, formatter):

    ax.bar_label(
        bars,
        labels=[
            formatter(bar.get_height())
            for bar in bars
        ],
        padding=4,
        fontsize=9,
    )


def projection_read_volume(ch, output):

    labels = [f"P{w}" for w in WIDTHS]
    x = np.arange(len(labels))
    width = 0.36

    logical = [
        int(ch[q]["read_bytes"]) / 1e6
        for q in labels
    ]

    compressed = [
        int(ch[q]["read_compressed_bytes"]) / 1e6
        for q in labels
    ]

    fig, ax = plt.subplots(figsize=(9, 5))

    first = ax.bar(
        x - width / 2,
        logical,
        width,
        label="Logical read bytes",
        color=CH_COLOR,
    )

    second = ax.bar(
        x + width / 2,
        compressed,
        width,
        label="Compressed read counter",
        color=SECONDARY_COLOR,
    )

    annotate(ax, first, lambda v: f"{v:.1f}")
    annotate(ax, second, lambda v: f"{v:.1f}")

    ax.set_xticks(x, labels)
    ax.set_xlabel("Projection workload")
    ax.set_ylabel("Read volume (MB)")
    ax.set_title(
        "ClickHouse: projection width and read volume\n"
        "One million rows read in every workload"
    )

    ax.set_ylim(0, max(logical) * 1.18)

    ax.legend()
    ax.grid(axis="y", alpha=0.25)
    ax.set_axisbelow(True)

    save(
        fig,
        output,
        "clickhouse_projection_read_volume",
    )


def postgresql_heap_access(pg, output):

    labels = [f"P{w}" for w in WIDTHS]

    blocks = [
        int(pg[q]["shared_total_blocks"])
        for q in labels
    ]

    fig, ax = plt.subplots(figsize=(8, 5))

    bars = ax.bar(
        labels,
        blocks,
        color=PG_COLOR,
        width=0.6,
    )

    annotate(ax, bars, lambda v: f"{v:,.0f}")

    ax.set_xlabel("Projection workload")
    ax.set_ylabel("Shared heap blocks accessed")
    ax.set_title(
        "PostgreSQL: heap access across projection widths\n"
        "Unindexed sequential scans, one million rows"
    )

    ax.set_ylim(0, max(blocks) * 1.20)

    ax.grid(axis="y", alpha=0.25)
    ax.set_axisbelow(True)

    save(
        fig,
        output,
        "postgresql_projection_heap_blocks",
    )


def granule_pruning(ch, output):

    labels = ["F_KEY", "F_DATE"]

    selected = np.array([
        int(ch[q]["selected_marks"])
        for q in labels
    ])

    totals = np.array([
        int(ch[q]["selected_marks_total"])
        for q in labels
    ])

    skipped = totals - selected

    fig, ax = plt.subplots(figsize=(8, 5))

    ax.barh(
        labels,
        selected,
        color=CH_COLOR,
        label="Selected granules",
    )

    ax.barh(
        labels,
        skipped,
        left=selected,
        color=SECONDARY_COLOR,
        label="Skipped granules",
    )

    for i, (s, t) in enumerate(
        zip(selected, totals)
    ):

        ax.text(
            t + max(totals) * 0.025,
            i,
            f"{s}/{t} selected",
            va="center",
            fontsize=10,
        )

    ax.invert_yaxis()

    ax.set_xlim(0, max(totals) * 1.25)
    ax.set_xlabel("Number of granules")

    ax.set_title(
        "ClickHouse: primary-key granule pruning\n"
        "Both predicates match approximately 1% of rows"
    )

    ax.legend(
        loc="upper center",
        bbox_to_anchor=(0.5, -0.13),
        ncol=2,
    )

    ax.grid(axis="x", alpha=0.25)
    ax.set_axisbelow(True)

    save(
        fig,
        output,
        "clickhouse_granule_pruning",
    )


def filter_scan_comparison(
    ch, pg, results, output
):

    labels = ["F_KEY", "F_DATE"]
    x = np.arange(len(labels))
    width = 0.24

    matching = [
        int(results[q][0][0])
        for q in labels
    ]

    ch_rows = [
        int(ch[q]["read_rows"])
        for q in labels
    ]

    pg_rows = [
        int(pg[q]["estimated_rows_examined"])
        for q in labels
    ]

    fig, ax = plt.subplots(figsize=(9, 5))

    for offset, values, color, label in (
        (
            -width,
            matching,
            MATCH_COLOR,
            "Matching rows",
        ),
        (
            0,
            ch_rows,
            CH_COLOR,
            "ClickHouse rows read",
        ),
        (
            width,
            pg_rows,
            PG_COLOR,
            "PostgreSQL rows examined",
        ),
    ):

        bars = ax.bar(
            x + offset,
            values,
            width,
            color=color,
            label=label,
        )

        annotate(
            ax,
            bars,
            lambda v: f"{v:,.0f}",
        )

    ax.set_xticks(x, labels)
    ax.set_xlabel("Filter workload")
    ax.set_ylabel("Number of rows (log scale)")

    ax.set_yscale("log")
    ax.set_ylim(5000, 3000000)

    ax.set_title(
        "Filter selectivity versus scan volume\n"
        "Sorting-key and non-sorting-key predicates"
    )

    ax.legend(
        loc="upper center",
        bbox_to_anchor=(0.5, -0.15),
        ncol=3,
        fontsize=9,
    )

    ax.grid(
        axis="y",
        which="major",
        alpha=0.25,
    )

    ax.set_axisbelow(True)

    save(
        fig,
        output,
        "filter_scan_comparison",
    )


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--source",
        required=True,
        type=Path,
        help="Completed query-plan experiment directory",
    )

    args = parser.parse_args()
    source = args.source.resolve()

    metadata = json.loads(
        (source / "metadata.json").read_text()
    )

    if metadata["status"] != "complete":
        raise RuntimeError(
            "Cannot plot an incomplete experiment."
        )

    if metadata["dataset_rows"] != 1000000:
        raise RuntimeError(
            "Expected the one-million-row experiment."
        )

    ch = read_csv(
        source / "clickhouse_runtime.csv"
    )

    pg = read_csv(
        source / "postgresql_runtime.csv"
    )

    results = json.loads(
        (source / "validated_results.json")
        .read_text()
    )

    expected = {
        "Q1", "Q6",
        "P1", "P2", "P4", "P8", "P16",
        "F_KEY", "F_DATE",
    }

    assert set(ch) == expected
    assert set(pg) == expected
    assert set(results) == expected

    for width in WIDTHS:

        q = f"P{width}"

        assert int(
            ch[q]["referenced_column_count"]
        ) == width

        assert int(
            ch[q]["read_rows"]
        ) == metadata["dataset_rows"]

        assert int(
            ch[q]["read_compressed_bytes"]
        ) > 0

        assert int(
            pg[q]["shared_total_blocks"]
        ) > 0

    output = (
        ROOT / "figures/query_plans" / source.name
    )

    output.mkdir(
        parents=True,
        exist_ok=True,
    )

    plt.rcParams.update({
        "font.size": 11,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.titleweight": "bold",
    })

    projection_read_volume(ch, output)

    postgresql_heap_access(pg, output)

    granule_pruning(ch, output)

    filter_scan_comparison(
        ch, pg, results, output
    )

    (output / "source.txt").write_text(
        f"Source: {source.relative_to(ROOT)}\n"
        "Dataset: one million TPC-H-derived rows.\n"
        "Single diagnostic observations, not repeated "
        "latency benchmarks.\n"
        "MB denotes decimal megabytes.\n"
        "Logical and compressed read counters are not "
        "physical disk I/O measurements.\n"
        "PostgreSQL shared blocks include hits and reads.\n"
        "PostgreSQL baseline has no secondary indexes.\n"
        "Filter predicates have approximately equal "
        "selectivity but different types and distributions.\n"
        "Granule counts describe the captured part layout.\n"
    )

    print(
        "\nExecution analysis figures generated successfully."
    )


if __name__ == "__main__":
    main()
