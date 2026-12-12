# ClickHouse Sorting Keys, Sparse Indexes and Granularity

## 1. Motivation

Columnar storage is not the only determinant of analytical
query performance. Physical ordering, sparse primary indexes,
granule formation and predicate selectivity also influence the
amount of data that must be processed.

This experiment investigates how changing the leading attribute
of a ClickHouse MergeTree sorting key affects query latency,
granule pruning, logical read volume and storage footprint.

Unlike the cross-engine benchmark, this is a controlled
comparison within a single database management system.

## 2. Technical foundations

MergeTree stores records in immutable data parts. Within each
part, records are physically ordered according to the ORDER BY
expression.

When no separate PRIMARY KEY is specified, the sorting key also
defines the primary key. Unlike a conventional unique B-tree
index, the MergeTree primary index is sparse and does not
enforce uniqueness.

The index stores key values at granule boundaries. Queries can
use these values to identify ranges of granules that may contain
matching records, avoiding unnecessary reads.

The ordering of attributes in a composite key matters.
Predicates on the leading attribute can identify contiguous
ranges in the sorted data. Predicates on later attributes may
provide weaker pruning when the leading attribute is
unconstrained.

Granule pruning does not imply that every record in a selected
granule satisfies the predicate. Remaining records must still
be evaluated during query execution.

Physical ordering can also affect compression by changing
the locality and repetition of values within individual columns.

## 3. Experimental methodology

### Sorting configurations

Two MergeTree configurations are compared:

- Order-key sorting: `(l_orderkey, l_linenumber)`.
- Ship-date sorting: `(l_shipdate, l_orderkey, l_linenumber)`.

The order-key configuration corresponds to the sorting key used
in the original cross-engine benchmark.

Both configurations use identical logical records, column types
and engine definitions, except for the sorting-key expression.

The main experiment uses the four canonical lineitem subsets:

- 1,000 records.
- 10,000 records.
- 100,000 records.
- 1,000,000 records.

The complete ordered SHA-256 digest of each experimental table
is checked against the corresponding canonical dataset digest.

Both tables receive the same 10,000-row insertion batches.
OPTIMIZE TABLE FINAL is applied only to the experimental
tables to obtain one active part per configuration.

At each scale, both configurations must have the same part
format and unchanged active-part metadata before and after
measurement.

The original benchmark tables are not modified.

### Workloads

| Query | Description |
|---|---|
| Q1 | Broad ship-date predicate and grouped analytical aggregation |
| Q6 | Ship-date range, discount and quantity predicates |
| P1 | Unfiltered SUM of extended price |
| F_KEY | Selective order-key predicate with COUNT and SUM |
| F_DATE | Selective ship-date predicate with COUNT and SUM |

F_KEY and F_DATE use thresholds chosen to match approximately
1% of the records at each scale. Their exact selectivities
are not necessarily identical.

P1 acts as an unfiltered control workload.

### Measurement protocol

The experiments use ClickHouse 25.8.33.6 with max_threads=1,
use_query_cache=0 and use_uncompressed_cache=0.

Each query and configuration is executed six times. The first
execution is discarded as warm-up. Mean, sample standard
deviation and median are calculated from the remaining five.

Query and configuration execution order is rotated.

Latency is measured as client wall time, including result
retrieval. Table preparation, optimization, validation and
diagnostic collection are excluded from the timed interval.

Query results are validated against DuckDB reference results.

Separate diagnostic executions collect execution plans and
system.query_log counters. These diagnostic executions are
not included in the latency summaries.

The main experiment contains 240 timed executions:
200 measured executions and 40 warm-ups.

## 4. Main experiment: query latency

Mean client wall time in milliseconds:

| Records | Query | Order key | Ship date | Date speedup |
|---:|---|---:|---:|---:|
| 1,000 | Q1 | 2.259 | 2.139 | 1.056 |
| 1,000 | Q6 | 2.009 | 2.182 | 0.921 |
| 1,000 | P1 | 1.356 | 1.291 | 1.051 |
| 1,000 | F_KEY | 1.457 | 1.382 | 1.054 |
| 1,000 | F_DATE | 1.344 | 1.492 | 0.901 |
| 10,000 | Q1 | 2.313 | 2.292 | 1.009 |
| 10,000 | Q6 | 1.606 | 1.771 | 0.907 |
| 10,000 | P1 | 0.973 | 1.046 | 0.930 |
| 10,000 | F_KEY | 1.133 | 1.133 | 1.000 |
| 10,000 | F_DATE | 1.144 | 1.098 | 1.042 |
| 100,000 | Q1 | 7.373 | 6.827 | 1.080 |
| 100,000 | Q6 | 2.913 | 1.989 | 1.465 |
| 100,000 | P1 | 1.524 | 1.416 | 1.076 |
| 100,000 | F_KEY | 1.294 | 1.890 | 0.685 |
| 100,000 | F_DATE | 1.543 | 1.354 | 1.140 |
| 1,000,000 | Q1 | 47.644 | 42.718 | 1.115 |
| 1,000,000 | Q6 | 12.696 | 5.056 | 2.511 |
| 1,000,000 | P1 | 4.907 | 4.866 | 1.009 |
| 1,000,000 | F_KEY | 1.859 | 8.733 | 0.213 |
| 1,000,000 | F_DATE | 4.651 | 1.712 | 2.717 |

Speedup is defined as order-key latency divided by ship-date
latency. Values above one favor ship-date sorting.

![Million-row query latency](../figures/clickhouse_sorting/20261212T163151_867470Z/sorting_latency_1m.png)

![Sorting-key speedup across scales](../figures/clickhouse_sorting/20261212T163151_867470Z/sorting_speedup_scaling.png)

At 1,000 and 10,000 records, both configurations contain one
searchable granule, and neither configuration eliminates
granules for the tested predicates.

At larger scales, the benefits of aligning the sorting key
with the filtering attribute become more pronounced.

## 5. Sparse-index execution evidence

At one million records, the main experiment produces:

| Query | Order-key granules | Ship-date granules | Order-key rows read | Ship-date rows read |
|---|---:|---:|---:|---:|
| Q1 | 100/100 | 122/127 | 1,000,000 | 986,098 |
| Q6 | 100/100 | 20/127 | 1,000,000 | 163,840 |
| P1 | 100/100 | 127/127 | 1,000,000 | 1,000,000 |
| F_KEY | 2/100 | 127/127 | 20,000 | 1,000,000 |
| F_DATE | 100/100 | 2/127 | 1,000,000 | 16,384 |

![Sparse-index pruning](../figures/clickhouse_sorting/20261212T163151_867470Z/sorting_granule_pruning.png)

Q6 benefits from ship-date ordering because its date-range
predicate is aligned with the leading sorting-key attribute.
Logical read volume decreases from 26,000,000 to 4,259,840
bytes, a reduction of 83.616%.

F_DATE matches 10,208 records in both configurations.
The ship-date configuration reads only 16,384 records,
whereas the order-key configuration reads all one million.

The saved F_DATE execution plan for the ship-date configuration
identifies l_shipdate as the primary-key attribute used for
pruning and reports binary search with two selected granules.

Conversely, F_KEY matches 10,005 records in both configurations.
The order-key configuration reads 20,000 records, whereas the
ship-date configuration reads all one million.

Although l_orderkey remains in the ship-date sorting key,
its position after l_shipdate prevents effective pruning
for this particular predicate and dataset.

P1 reads the complete dataset in both configurations because
it contains no filtering predicate.

These observations distinguish predicate selectivity from
scan selectivity. Approximately 1% of records may qualify
while substantially more records must be read.

The read_rows and read_bytes counters describe engine-level
read activity. They must not be interpreted as physical
disk reads or device-level I/O measurements.

## 6. Storage and compression

| Records | Order key (MiB) | Ship date (MiB) | Storage change |
|---:|---:|---:|---:|
| 1,000 | 0.0502 | 0.0518 | +3.15% |
| 10,000 | 0.4642 | 0.4727 | +1.84% |
| 100,000 | 4.5627 | 4.5526 | -0.22% |
| 1,000,000 | 45.4850 | 45.8909 | +0.89% |

![Storage footprint scaling](../figures/clickhouse_sorting/20261212T163151_867470Z/sorting_storage_scaling.png)

Storage is measured using active-part bytes_on_disk.
Compression ratios use data_uncompressed_bytes divided by
data_compressed_bytes.

At one million records, compression ratios are approximately
2.512 for order-key sorting and 2.490 for ship-date sorting.

The observed storage differences are small and do not
consistently favor either configuration across all scales.

Physical ordering changes the encoded representation, but
the experiment does not isolate the contribution of each
individual column or compression mechanism.

## 7. Motivation for the fixed-granularity control

The main experiment uses the original configured
index_granularity of 8192 and retains the existing adaptive
byte-based granularity policy.

Despite identical logical data, one active Wide part and
matching configured granularity settings, the resulting
million-row layouts contain different searchable granule counts:

- Order-key sorting: 100 searchable granules.
- Ship-date sorting: 127 searchable granules.

The exact internal cause of this discrepancy was not established.
Insertion batching, part construction and merge behavior are
possible contributors, but their individual effects were not
isolated.

The discrepancy introduces an additional physical-layout
variable into the sorting-key comparison.

A supplementary control experiment therefore disables adaptive
byte-based granularity using:

    SETTINGS index_granularity = 8192,
             index_granularity_bytes = 0

The control is restricted to one million records, where the
largest granule-count discrepancy was observed.

Both resulting layouts contain one stable Wide part and
123 searchable granules, consistent with the ceiling of
1,000,000 divided by 8,192.

The control preserves the dataset digest, query definitions,
filter thresholds, expected query results and measurement
protocol of the main experiment.

It contains 60 timed executions: 50 measured and 10 warm-ups.

## 8. Fixed-granularity control results

| Query | Order-key mean (ms) | Ship-date mean (ms) | Mean speedup | Median speedup |
|---|---:|---:|---:|---:|
| Q1 | 52.564 | 52.252 | 1.006 | 1.023 |
| Q6 | 12.835 | 5.535 | 2.319 | 2.256 |
| P1 | 5.184 | 5.222 | 0.993 | 0.976 |
| F_KEY | 1.843 | 9.015 | 0.204 | 0.210 |
| F_DATE | 5.180 | 1.912 | 2.710 | 2.481 |

![Speedup under granularity control](../figures/clickhouse_sorting/20261212T163151_867470Z/sorting_fixed_control.png)

The principal sorting-key advantages persist under fixed
granularity:

- Q6 is approximately 2.32 times faster with ship-date sorting.
- F_DATE is approximately 2.71 times faster with ship-date sorting.
- F_KEY is approximately 4.89 times faster with order-key sorting.

The modest Q1 advantage observed in the main experiment is
not reproduced to the same extent under fixed granularity.
We therefore do not claim a substantial Q1 latency advantage.

P1 continues to show no substantial sorting-key advantage.

### Controlled granule pruning

| Query | Order-key granules | Ship-date granules | Order-key rows read | Ship-date rows read |
|---|---:|---:|---:|---:|
| Q1 | 123/123 | 121/123 | 1,000,000 | 991,232 |
| Q6 | 123/123 | 20/123 | 1,000,000 | 163,840 |
| P1 | 123/123 | 123/123 | 1,000,000 | 1,000,000 |
| F_KEY | 2/123 | 123/123 | 16,384 | 1,000,000 |
| F_DATE | 123/123 | 2/123 | 1,000,000 | 16,384 |

![Controlled scan volume](../figures/clickhouse_sorting/20261212T163151_867470Z/sorting_fixed_read_volume.png)

Both selective filters exhibit symmetric pruning behavior
when aligned with the leading sorting-key attribute.

In each aligned case, 121 of 123 searchable granules are
eliminated, and the number of records read decreases by
98.3616%.

Q6 reads the same 163,840 records under ship-date sorting
in both the main and control experiments.

### Controlled storage comparison

| Configuration | Footprint (MiB) | Compression ratio |
|---|---:|---:|
| Order key | 45.5595 | 2.508 |
| Ship date | 45.8618 | 2.491 |

The ship-date configuration requires approximately 0.66%
more active-part storage in the fixed-granularity experiment.

The storage penalty remains below 1% at one million records
under both granularity policies.

## 9. Statistical robustness

The main and control experiments contain 50 distinct
query-size-configuration combinations and 250 measured
executions in total.

No configuration has a coefficient of variation of at
least 20%. The maximum observed CV is 19.05% in the main
experiment and 19.50% in the fixed-granularity control.

In the control experiment, the mean and median comparisons
agree on the preferred sorting configuration for Q6,
F_KEY and F_DATE.

For each of these three workloads, the observed latency
ranges of the two configurations do not overlap.

These findings are descriptive. Five measured repetitions
per configuration do not establish population-level
statistical significance or performance guarantees.

No additional measured executions are excluded.

## 10. Architectural implications

The experiments demonstrate that columnar organization alone
does not determine analytical performance.

The leading sorting-key attribute, sparse-index granularity
and workload predicates jointly influence the amount of data
processed by the engine.

A date-oriented sorting key is advantageous for the tested
date-selective analytical workloads, while the original
order-key configuration is preferable for the tested
order-key filter.

The unfiltered control query receives no pruning benefit.

Consequently, sorting-key selection should be driven by
expected access patterns rather than a universal assumption
that one ordering is superior.

The fixed-granularity control strengthens this conclusion
because the main pruning advantages persist when both
configurations have the same fixed-size granule organization.

## 11. Limitations

- Both experiments use a single local ClickHouse instance
  with one query thread.
- The controlled single-part layout differs from the original
  cross-engine benchmark's naturally accumulated parts.
- The two granularity policies were measured in separate
  experiment sessions rather than interleaved.
- The exact cause of the original granule-count discrepancy
  remains unverified.
- Equal fixed granularity does not eliminate differences in
  compression, value locality or execution behavior.
- The selective filters have approximately, but not exactly,
  equal qualifying-row fractions.
- The date-oriented key was deliberately chosen to align
  with the tested date predicates.
- Five measured repetitions provide descriptive evidence
  rather than general statistical guarantees.
- Logical read counters are not physical disk I/O measurements.
- The experiment does not evaluate ingestion throughput,
  merge cost, concurrent workloads or distributed execution.
- The tested sorting keys are not an exhaustive physical
  design search.

## 12. Reproducibility

Run the main experiment:

    python scripts/benchmark_clickhouse_sorting.py

Run the supplementary fixed-granularity control:

    python scripts/benchmark_clickhouse_sorting.py \
      --rows 1000000 \
      --fixed-granularity

Generate the figures from the saved reference experiments:

    python scripts/plot_clickhouse_sorting.py \
      --source results/clickhouse_sorting/20261212T163151_867470Z \
      --fixed results/clickhouse_sorting_fixed/20261212T171018_253652Z

The complete evidence is available in:

- [Main experiment results](../results/clickhouse_sorting/20261212T163151_867470Z/)
- [Fixed-granularity results](../results/clickhouse_sorting_fixed/20261212T171018_253652Z/)
- [Comparative figures](../figures/clickhouse_sorting/20261212T163151_867470Z/)

The saved artifacts include individual timings, statistical
summaries, table definitions, storage measurements, execution
plans, query logs and experimental metadata.

## 13. Technical references

- [ClickHouse MergeTree documentation](https://clickhouse.com/docs/engines/table-engines/mergetree-family/mergetree)
- [ClickHouse sparse primary indexes](https://clickhouse.com/docs/guides/best-practices/sparse-primary-indexes)
- [ClickHouse EXPLAIN documentation](https://clickhouse.com/docs/sql-reference/statements/explain)
- [ClickHouse system.query_log](https://clickhouse.com/docs/operations/system-tables/query_log)
- [ClickHouse system.parts](https://clickhouse.com/docs/operations/system-tables/parts)
