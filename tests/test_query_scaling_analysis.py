"""Numerical and evidence-integrity checks for the offline query analysis."""

import copy
import math
import sys
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from analyze_query_scaling import (  # noqa: E402
    PROJECTION, SOURCES, analyze, fit_line, growth_interval, read_csv,
    scaling_tables, validate_metadata, validate_projection_statistics,
)


class ScalingMathTests(unittest.TestCase):
    def test_exact_power_law_and_endpoint_identity(self):
        rows = [1000, 10000, 100000, 1000000]
        statistics = [dict(experiment="synthetic", workload="Q1", engine="DuckDB",
                           rows=n, mean_ms=2e-6 * n ** 1.5, median_ms=3e-6 * n ** 1.5)
                      for n in rows]
        intervals, fits, points = scaling_tables(statistics)
        self.assertEqual((len(intervals), len(fits), len(points)), (6, 2, 8))
        for fit in fits:
            self.assertAlmostEqual(fit["fitted_exponent"], 1.5)
            self.assertAlmostEqual(fit["endpoint_exponent"], 1.5)
            self.assertAlmostEqual(fit["r_squared_log10"], 1)
            self.assertLess(fit["rmse_log10"], 1e-12)
        for point in points:
            self.assertAlmostEqual(point["observed_ms"] / point["power_fitted_ms"], 1)

    def test_linear_with_fixed_overhead_is_not_a_pure_power_law(self):
        ns = [1000, 10000, 100000, 1000000]
        times = [2 + 0.001 * n for n in ns]
        fit = fit_line(ns, times)
        self.assertAlmostEqual(fit["intercept"], 2)
        self.assertAlmostEqual(fit["slope"], 0.001)
        self.assertAlmostEqual(fit["r_squared"], 1)
        power = fit_line([math.log10(n) for n in ns], [math.log10(t) for t in times])
        self.assertLess(power["r_squared"], 1)
        self.assertLess(power["slope"], 1)

    def test_constant_latency_has_undefined_r_squared(self):
        fit = fit_line([1, 2, 3, 4], [5, 5, 5, 5])
        self.assertIsNone(fit["r_squared"])
        self.assertEqual(fit["slope"], 0)
        self.assertEqual(fit["rmse"], 0)

    def test_non_decade_interval_and_falling_latency(self):
        interval = growth_interval(100, 200, 3, 9)
        self.assertAlmostEqual(interval["empirical_exponent"], math.log(3) / math.log(2))
        self.assertAlmostEqual(interval["per_row_latency_growth"], 1.5)
        self.assertLess(growth_interval(100, 1000, 2, 1)["empirical_exponent"], 0)

    def test_invalid_inputs_are_rejected(self):
        for args in ((0, 100, 1, 2), (100, 100, 1, 2), (100, 10, 1, 2),
                     (10, 100, 0, 2), (10, 100, 1, float("nan"))):
            with self.subTest(args=args), self.assertRaises(ValueError):
                growth_interval(*args)
        with self.assertRaises(ValueError):
            fit_line([1, 1], [1, 2])
        with self.assertRaises(ValueError):
            fit_line([1, 2], [1, float("inf")])


class ProjectionIntegrityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with redirect_stdout(StringIO()):
            cls.statistics = analyze(SOURCES[3])
        cls.saved = read_csv(PROJECTION / "summary.csv")

    def test_existing_projection_metadata_and_statistics(self):
        projection, plans = validate_metadata()
        self.assertEqual(projection["widths"], [1, 2, 4, 8, 16])
        self.assertEqual(plans["dataset_rows"], 1000000)
        self.assertEqual(len(validate_projection_statistics(self.statistics, self.saved)), 60)

    def test_tampered_speedup_is_detected(self):
        tampered = copy.deepcopy(self.saved)
        tampered[0]["speedup_vs_postgresql"] = "100000"
        with self.assertRaisesRegex(ValueError, "speedup_vs_postgresql"):
            validate_projection_statistics(self.statistics, tampered)

    def test_duplicate_or_incorrect_projection_is_detected(self):
        duplicate = copy.deepcopy(self.saved)
        duplicate[-1] = duplicate[0]
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            validate_projection_statistics(self.statistics, duplicate)
        wrong_width = copy.deepcopy(self.saved)
        wrong_width[0]["columns"] = "16"
        with self.assertRaisesRegex(ValueError, "width"):
            validate_projection_statistics(self.statistics, wrong_width)


if __name__ == "__main__":
    unittest.main()
