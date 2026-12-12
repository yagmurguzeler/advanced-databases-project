# Benchmark methodology audit and statistical robustness

## Scope

This audit supplements the original TPC-H-derived Q1/Q6 and fixed-batch write experiments, independent analytical reproduction, and projection experiment. It does not replace the original results or constitute an official TPC-H benchmark.

## Dataset integrity

The existing DuckDB TPC-H SF 0.2 source contains 1,199,969 lineitem records and no duplicate (l_orderkey, l_linenumber) groups. For each size, the canonical ordered prefix and all three database tables matched the committed SHA-256 reference using the original ordered Python row serialization. All 16 live digests matched their four references. Cross-engine distribution checks also passed.

| Rows | Distinct orders | Q1 qualifying rows | Q1 selectivity | Q6 qualifying rows | Q6 selectivity |
|---:|---:|---:|---:|---:|---:|
| 1,000 | 255 | 988 | 98.8000% | 24 | 2.4000% |
| 10,000 | 2,516 | 9,846 | 98.4600% | 192 | 1.9200% |
| 100,000 | 24,896 | 98,500 | 98.5000% | 1,957 | 1.9570% |
| 1,000,000 | 249,987 | 985,844 | 98.5844% | 19,254 | 1.9254% |

The nested prefixes are deterministic, not independent random samples. Stable predicate selectivity supports scaling comparisons but does not establish representativeness. Qualifying rows are not equivalent to physical rows or granules read. The audit verifies the existing source rather than independently regenerating it.

Evidence: [dataset audit](../results/methodology_audit/dataset_20261212T155728_529618Z/).

## Configuration and fairness

The live audit was collected on 12 December 2026 on an Apple M5 Pro with 18 physical/logical cores, 24 GiB RAM, macOS 26.7.3 ARM64 and Python 3.12.14. Docker reported 18 CPUs and approximately 7.75 GiB shared memory, with no explicit CPU or memory limits on the two benchmark containers. These are current observations, not proof of historical configuration.

| Setting | DuckDB | ClickHouse | PostgreSQL |
|---|---|---|---|
| Version | 1.4.4 | 25.8.33.6 | 17.12 |
| Deployment | Embedded | Docker HTTP | Docker TCP |
| Analytical controls | threads=1 | max_threads=1, query cache off | parallel workers per gather=0, JIT off |
| Memory | 953.6 MiB limit | max_memory_usage=0 | shared_buffers=128 MiB, work_mem=4 MiB |
| Baseline layout | Native columnar, no explicit indexes | MergeTree, orderkey/linenumber | Heap, no indexes |

Memory settings are not equivalent resource budgets. PostgreSQL effective_cache_size (4 GiB) is a planner estimate. Docker resources are shared. Client wall time includes execution and result fetching or write acknowledgment, so transport and deployment overhead remain confounders. Validation warms caches; no cold-cache claim is made. Six repetitions are executed, the first discarded, and the remaining five retained. Rotation reduces order effects but the five retained observations are not perfectly position-balanced.

All three audited million-row schemas contain 16 columns. Integer, decimal, string and date representations correspond logically, but physical representations differ. DuckDB and PostgreSQL permit nulls in these schemas, while ClickHouse uses non-nullable types. The ClickHouse table declares index_granularity=8192; adaptive granularity and part boundaries prevent assuming identical granule sizes. Eight active parts (three Wide, five Compact) contained one million rows, with no active merges or unfinished mutations observed at capture time. Background merges may change this layout.

### Write semantics

PostgreSQL fsync, synchronous_commit and full_page_writes were on. ClickHouse MergeTree defaults fsync_after_insert and fsync_part_directory were zero. DuckDB checkpoint_threshold was 16 MiB; this alone does not establish durability equivalence. The write benchmark uses synchronous ClickHouse inserts and explicitly requests mutations_sync=1 for updates, despite the audit session default of zero. PostgreSQL uses multi-row INSERT for the timed insertion, not COPY (COPY is used for initial loading). DuckDB uses an explicit transaction for the insertion. Acknowledged write latency is not necessarily equivalent crash-durable throughput. No durability policy was changed for this audit.

The fixed 100-row batch represents 10%, 1%, 0.1% and 0.01% of the four initial table sizes. Updates target clustered early composite keys. Setup and validation are outside the timed interval. The write benchmark validates affected records and counts, not a full post-write digest of unaffected records. Indexed PostgreSQL is a separate physical design, not the unindexed analytical baseline.

Evidence: [configuration audit](../results/methodology_audit/configuration_20261212T155841_598241Z/configuration.json).

## Statistical robustness

All 140 configurations (840 raw observations, including 140 warm-ups) were validated against saved means and sample standard deviations. The 700 retained observations were used to calculate medians, extrema, inclusive quartiles, IQR and CV. CV is sample standard deviation divided by mean, expressed as a percentage. The 20% flag is exploratory, not a rejection threshold.

| Experiment | Configurations | CV >=20% | Unchanged mean/median ranks |
|---|---:|---:|---:|
| Original scaling | 24 | 2 | 22 |
| Original writes | 32 | 6 | 30 |
| Reproduction | 24 | 6 | 24 |
| Projection | 60 | 17 | 60 |
| Total | 140 | 31 | 136 |

Only two workload-size combinations change ranking: Q6 at 1K (DuckDB and PostgreSQL exchange first and second) and update at 1K (indexed and unindexed PostgreSQL exchange first and second). All larger-scale rankings are unchanged under the mean/median comparison. High CV is not proof of a specific cause; small absolute fluctuations can produce high relative variability. No additional runs were excluded.

![Variability](../figures/statistics/20261212T155333_396202Z/variability_by_experiment.png)

![Rank agreement](../figures/statistics/20261212T155333_396202Z/mean_median_agreement.png)

![Individual observations](../figures/statistics/20261212T155333_396202Z/individual_run_variability.png)

## Independent reproduction

All 24 original analytical mean ranks were reproduced across the eight query-size combinations. Absolute latency varies by environment. At one million rows, speedups relative to unindexed PostgreSQL were:

| Query | Engine | Original | Reproduction |
|---|---|---:|---:|
| Q1 | DuckDB | 10.53x | 11.38x |
| Q1 | ClickHouse | 6.95x | 5.41x |
| Q6 | DuckDB | 5.84x | 6.90x |
| Q6 | ClickHouse | 3.00x | 2.53x |

![Analytical reproduction](../figures/statistics/20261212T155333_396202Z/analytical_reproduction_1m.png)

The indexed PostgreSQL update at one million rows achieved a mean speedup of 143.43x relative to the unindexed configuration despite CV of 49.12%. The median comparison also shows a large advantage (approximately 172x). Timing alone does not establish the access mechanism. The supplementary [PostgreSQL update execution analysis](postgresql_update_execution.md) now provides direct execution-plan evidence for both configurations.

These results are descriptive, not tests of statistical significance. Five measured repetitions cannot establish universal performance rankings, and the independent environments are not pooled. The reproduction covers analytical Q1/Q6, not the write or projection workloads.

Evidence: [statistics](../results/statistics/20261212T155333_396202Z/).

## Reproduction commands

Run from the repository root with the existing benchmark data and database services available. The analysis uses pinned committed raw and summary files; the live audits inspect current tables without changing their contents.

```bash
python scripts/analyze_benchmark_statistics.py
python scripts/plot_benchmark_statistics.py --source results/statistics/20261212T155333_396202Z
python scripts/audit_dataset_integrity.py
python scripts/audit_database_configuration.py
```

For newly generated statistics, substitute the new timestamped directory in the plotting command. Live audit outputs use new timestamps. The committed evidence remains the reference for the findings above.
