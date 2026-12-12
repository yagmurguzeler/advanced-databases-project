"""Generate figures from a complete projection benchmark."""

import argparse
import csv
import json
import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt


ROOT = Path(__file__).resolve().parents[1]

SIZES = (1000, 10000, 100000, 1000000)
WIDTHS = (1, 2, 4, 8, 16)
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


def projection_plot(
    data,
    metric,
    ylabel,
    title,
    output,
    name,
    milliseconds=False,
    error_bars=False,
    baseline=False,
):

    fig, ax = plt.subplots(figsize=(8, 5))

    n = 1000000

    for engine in ENGINES:

        rows = [
            data[n, width, engine]
            for width in WIDTHS
        ]

        factor = 1000 if milliseconds else 1

        values = [
            float(r[metric]) * factor
            for r in rows
        ]

        kwargs = {
            "color": COLORS[engine],
            "marker": MARKERS[engine],
            "linewidth": 2,
            "markersize": 7,
            "label": engine,
        }

        if error_bars:

            errors = [
                float(r["std_seconds"]) * factor
                for r in rows
            ]

            ax.errorbar(
                WIDTHS,
                values,
                yerr=errors,
                capsize=4,
                **kwargs,
            )

        else:
            ax.plot(WIDTHS, values, **kwargs)

    ax.set_xscale("log", base=2)

    ax.set_xticks(WIDTHS)
    ax.set_xticklabels(
        [str(w) for w in WIDTHS]
    )

    ax.set_xlabel("Number of accessed columns")
    ax.set_ylabel(ylabel)
    ax.set_title(title)

    ax.set_ylim(bottom=0)

    if baseline:
        ax.axhline(
            1,
            color="#777777",
            linestyle="--",
            linewidth=1,
            alpha=0.6,
        )

    ax.grid(True, alpha=0.25)
    ax.legend()

    save(fig, output, name)


def scaling_plot(data, width, output):

    fig, ax = plt.subplots(figsize=(8, 5))

    for engine in ENGINES:

        rows = [
            data[n, width, engine]
            for n in SIZES
        ]

        means = [
            float(r["mean_seconds"]) * 1000
            for r in rows
        ]

        errors = [
            float(r["std_seconds"]) * 1000
            for r in rows
        ]

        ax.errorbar(
            SIZES,
            means,
            yerr=errors,
            color=COLORS[engine],
            marker=MARKERS[engine],
            linewidth=2,
            markersize=7,
            capsize=4,
            label=engine,
        )

    ax.set_xscale("log")

    ax.set_xticks(SIZES)
    ax.set_xticklabels(
        ["1K", "10K", "100K", "1M"]
    )

    ax.set_xlabel("Number of lineitem rows")
    ax.set_ylabel("Mean latency (ms)")

    ax.set_title(
        f"P{width}: query latency across dataset sizes\n"
        "Mean ± sample standard deviation"
    )

    ax.set_ylim(bottom=0)
    ax.grid(True, alpha=0.25)
    ax.legend()

    save(
        fig,
        output,
        f"projection_scaling_p{width}",
    )


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--source",
        required=True,
        type=Path,
        help="Complete projection experiment directory.",
    )

    args = parser.parse_args()
    source = args.source.resolve()

    metadata = json.loads(
        (source / "metadata.json").read_text()
    )

    assert metadata["status"] == "complete"
    assert metadata["sizes"] == list(SIZES)
    assert metadata["widths"] == list(WIDTHS)

    with (source / "summary.csv").open() as f:
        rows = list(csv.DictReader(f))

    data = {
        (
            int(r["rows"]),
            int(r["columns"]),
            r["engine"],
        ): r
        for r in rows
    }

    expected = {
        (n, w, e)
        for n in SIZES
        for w in WIDTHS
        for e in ENGINES
    }

    assert len(rows) == 60
    assert set(data) == expected

    for r in rows:

        for metric in (
            "mean_seconds",
            "speedup_vs_postgresql",
            "latency_ratio_vs_p1",
        ):
            value = float(r[metric])

            assert math.isfinite(value)
            assert value > 0

        sd = float(r["std_seconds"])

        assert math.isfinite(sd)
        assert sd >= 0

    output = (
        ROOT / "figures/projection" / source.name
    )

    output.mkdir(parents=True, exist_ok=True)

    plt.rcParams.update({
        "font.size": 11,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "figure.facecolor": "white",
    })

    projection_plot(
        data,
        "mean_seconds",
        "Mean latency (ms)",
        "Projection performance at one million rows\n"
        "Mean ± sample standard deviation",
        output,
        "projection_latency_1m",
        milliseconds=True,
        error_bars=True,
    )

    projection_plot(
        data,
        "speedup_vs_postgresql",
        "Speedup relative to PostgreSQL (x)",
        "Relative performance at one million rows",
        output,
        "projection_speedup_1m",
        baseline=True,
    )

    projection_plot(
        data,
        "latency_ratio_vs_p1",
        "Latency relative to P1 (x)",
        "Projection-width sensitivity at one million rows",
        output,
        "projection_normalized_1m",
        baseline=True,
    )

    scaling_plot(data, 1, output)
    scaling_plot(data, 16, output)

    (output / "source.txt").write_text(
        f"Source: {source.relative_to(ROOT)}\n"
        "Six repetitions; first excluded.\n"
        "Mean of five measured executions.\n"
        "Error bars: sample standard deviation.\n"
        "Speedups and normalized ratios use mean latency.\n"
        "Projection width also changes aggregation work.\n"
        "No observations selectively excluded.\n"
    )

    print("\nProjection figures generated successfully.")


if __name__ == "__main__":
    main()
