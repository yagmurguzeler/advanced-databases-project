"""Plot the ClickHouse sorting-key and fixed-granularity experiments."""

import argparse
import csv
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np


ROOT = Path(__file__).resolve().parents[1]

SIZES = [1000, 10000, 100000, 1000000]
SIZE_LABELS = ["1K", "10K", "100K", "1M"]

QUERIES = ["Q1", "Q6", "P1", "F_KEY", "F_DATE"]

CONFIGS = ["order_key", "ship_date"]

LABELS = {
    "order_key": "Order-key sorting",
    "ship_date": "Ship-date sorting",
}

COLORS = {
    "order_key": "#64748b",
    "ship_date": "#0d9488",
}


def read_csv(source, name):
    with (source / f"{name}.csv").open() as f:
        return list(csv.DictReader(f))


def query_map(source, name):
    return {
        (int(r["rows"]), r["query"], r["configuration"]): r
        for r in read_csv(source, name)
    }


def storage_map(source):
    return {
        (int(r["rows"]), r["configuration"]): r
        for r in read_csv(source, "storage")
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)

    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--fixed", required=True, type=Path)

    args = parser.parse_args()

    source = args.source.resolve()
    fixed = args.fixed.resolve()

    for directory, sizes in [
        (source, SIZES),
        (fixed, [1000000]),
    ]:
        metadata = json.loads(
            (directory / "metadata.json").read_text()
        )

        assert metadata["status"] == "complete"
        assert metadata["sizes"] == sizes

    output = (
        ROOT / "figures/clickhouse_sorting" / source.name
    )

    output.mkdir(parents=True, exist_ok=True)

    summary = query_map(source, "summary")
    diagnostics = query_map(source, "diagnostics")
    storage = storage_map(source)

    fixed_summary = query_map(fixed, "summary")
    fixed_diagnostics = query_map(fixed, "diagnostics")

    plt.rcParams.update({
        "font.size": 11,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "figure.dpi": 140,
        "pdf.fonttype": 42,
    })

    def save(fig, name):
        fig.tight_layout()

        for extension in ["png", "pdf"]:
            path = output / f"{name}.{extension}"

            fig.savefig(
                path,
                dpi=220,
                bbox_inches="tight",
            )

        plt.close(fig)
        print(f"Saved: {name}")

    x = np.arange(len(QUERIES))
    width = 0.36

    # 1. Original latency at one million rows.

    fig, ax = plt.subplots(figsize=(9, 5))

    for i, config in enumerate(CONFIGS):
        values = [
            float(summary[1000000, q, config][
                "mean_seconds"
            ]) * 1000
            for q in QUERIES
        ]

        errors = [
            float(summary[1000000, q, config][
                "stdev_seconds"
            ]) * 1000
            for q in QUERIES
        ]

        ax.bar(
            x + (i - 0.5) * width,
            values,
            width,
            yerr=errors,
            capsize=3,
            label=LABELS[config],
            color=COLORS[config],
        )

    ax.set_xticks(x, QUERIES)
    ax.set_ylabel("Client wall time (ms)")
    ax.set_title("ClickHouse sorting-key latency at 1M rows")
    ax.legend()
    ax.grid(axis="y", alpha=0.2)

    save(fig, "sorting_latency_1m")

    # 2. Speedup across scales.

    fig, ax = plt.subplots(figsize=(9, 5))

    for q in QUERIES:
        values = [
            float(summary[n, q, "order_key"]["mean_seconds"])
            / float(summary[n, q, "ship_date"]["mean_seconds"])
            for n in SIZES
        ]

        ax.plot(
            SIZE_LABELS,
            values,
            marker="o",
            label=q,
        )

    ax.axhline(1, color="black", linestyle="--", linewidth=1)
    ax.set_yscale("log")
    ax.set_ylabel("Order-key / ship-date latency")
    ax.set_xlabel("Dataset size")
    ax.set_title("Sorting-key speedup across dataset sizes")
    ax.legend(ncol=3)
    ax.grid(alpha=0.2)

    save(fig, "sorting_speedup_scaling")

    # 3. Original granule selection.

    fig, ax = plt.subplots(figsize=(9, 5))

    for i, config in enumerate(CONFIGS):
        values = [
            100
            * int(diagnostics[1000000, q, config]["selected_marks"])
            / int(diagnostics[1000000, q, config]["selected_marks_total"])
            for q in QUERIES
        ]

        bars = ax.bar(
            x + (i - 0.5) * width,
            values,
            width,
            color=COLORS[config],
            label=LABELS[config],
        )

        ax.bar_label(
            bars,
            labels=[f"{v:.1f}%" for v in values],
            padding=3,
            fontsize=9,
        )

    ax.set_xticks(x, QUERIES)
    ax.set_ylim(0, 118)
    ax.set_ylabel("Searchable granules selected (%)")
    ax.set_title("Sparse-index pruning at 1M rows")
    ax.legend(loc="upper center", ncol=2)
    ax.grid(axis="y", alpha=0.2)

    save(fig, "sorting_granule_pruning")

    # 4. Storage scaling.

    fig, ax = plt.subplots(figsize=(9, 5))

    for config in CONFIGS:
        values = [
            int(storage[n, config]["bytes_on_disk"]) / 1024**2
            for n in SIZES
        ]

        ax.plot(
            SIZE_LABELS,
            values,
            marker="o",
            color=COLORS[config],
            label=LABELS[config],
        )

    ax.set_yscale("log")
    ax.set_ylabel("Active-part footprint (MiB)")
    ax.set_xlabel("Dataset size")
    ax.set_title("Storage footprint by sorting key")
    ax.legend()
    ax.grid(alpha=0.2)

    save(fig, "sorting_storage_scaling")

    # 5. Adaptive versus fixed granularity.

    fig, ax = plt.subplots(figsize=(9, 5))

    for i, (data, label, color) in enumerate([
        (summary, "Adaptive granularity", "#64748b"),
        (fixed_summary, "Fixed granularity", "#0d9488"),
    ]):
        values = [
            float(data[1000000, q, "order_key"]["mean_seconds"])
            / float(data[1000000, q, "ship_date"]["mean_seconds"])
            for q in QUERIES
        ]

        bars = ax.bar(
            x + (i - 0.5) * width,
            values,
            width,
            label=label,
            color=color,
        )

        ax.bar_label(
            bars,
            labels=[f"{v:.2f}x" for v in values],
            padding=3,
            fontsize=9,
        )

    ax.axhline(1, color="black", linestyle="--", linewidth=1)
    ax.set_xticks(x, QUERIES)
    ax.set_ylim(0, 3.3)
    ax.set_ylabel("Order-key / ship-date latency")
    ax.set_title("Sorting-key speedup under granularity control")
    ax.legend()
    ax.grid(axis="y", alpha=0.2)

    save(fig, "sorting_fixed_control")

    # 6. Fixed-granularity read volume.

    fig, ax = plt.subplots(figsize=(9, 5))

    for i, config in enumerate(CONFIGS):
        values = [
            int(fixed_diagnostics[1000000, q, config]["read_rows"])
            / 1000000 * 100
            for q in QUERIES
        ]

        bars = ax.bar(
            x + (i - 0.5) * width,
            values,
            width,
            label=LABELS[config],
            color=COLORS[config],
        )

        ax.bar_label(
            bars,
            labels=[f"{v:.2f}%" for v in values],
            padding=3,
            fontsize=9,
        )

    ax.set_xticks(x, QUERIES)
    ax.set_ylim(0, 118)
    ax.set_ylabel("Dataset rows read (%)")
    ax.set_title("Scan volume with 123 granules in both layouts")
    ax.legend(loc="upper center", ncol=2)
    ax.grid(axis="y", alpha=0.2)

    save(fig, "sorting_fixed_read_volume")

    (output / "source.txt").write_text(
        f"Adaptive: {source.relative_to(ROOT)}\n"
        f"Fixed: {fixed.relative_to(ROOT)}\n"
    )

    print(f"\nFigures: {output.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
