# Parallel Analytical Query Execution

## 1. Research objectives

The preceding experiments investigate columnar storage,
compression, projection, sorting keys, updates and multi-table
analytical joins.

This supplementary experiment investigates how analytical
query performance changes when the database engines are
permitted to use additional execution resources.

The research questions are:

1. How does configured parallelism affect analytical query
   latency in DuckDB, ClickHouse and PostgreSQL?
2. Does parallel scaling depend on dataset size and workload?
3. Do additional execution resources exhibit diminishing returns?
4. Can native execution diagnostics explain the observed
   performance differences?
5. Are the conclusions consistent when using mean and median
   execution times?

The objective is not to establish universally optimal thread
settings or to compare identical physical CPU allocations.
Instead, the experiment evaluates each engine's native
parallel execution behavior under controlled configurations.

## 2. Architectural foundations

### 2.1. DuckDB

DuckDB combines columnar storage with vectorized execution
and parallel execution pipelines.

Independent portions of a scan can be processed concurrently,
subject to the available work, storage row groups, execution
operators and configured thread count.

Operators such as aggregation and joins introduce additional
dependencies, synchronization and intermediate state.

Consequently, increasing the configured thread count does
not guarantee proportional performance improvements.

The `threads` setting controls the configured execution
parallelism.

The tested DuckDB profiling interface exposes CPU time,
latency, operator cardinalities, scanned rows and memory
statistics, but does not expose an exact active-thread count.

### 2.2. ClickHouse

ClickHouse executes analytical queries through pipelines
containing processing stages that can operate concurrently.

MergeTree tables organize data into sorted parts and granules.
The execution engine can distribute eligible reading and
processing work across multiple execution streams.

The `max_threads` setting influences query execution
parallelism, but is not a strict upper bound on every
thread associated with a query.

Parallel execution may require additional buffers,
intermediate aggregation states and synchronization.

The query log provides native execution statistics,
including peak thread usage, rows read, logical bytes read,
memory consumption and selected marks.

### 2.3. PostgreSQL

PostgreSQL uses a cost-based optimizer to determine whether
parallel execution is beneficial.

Parallel plans may contain Gather or Gather Merge operators,
parallel-aware scans, partial aggregation and parallel joins.

The `max_parallel_workers_per_gather` setting limits the
number of workers available to an individual Gather operation.

The planner may select fewer workers than permitted, or
choose a completely serial execution plan.

The leader can also participate in parallel execution.

Planned and launched worker counts are available through
EXPLAIN ANALYZE. These measurements describe worker
processes rather than an equivalent cross-engine thread count.

## 3. Experimental design

### 3.1. Workloads and datasets

The experiment uses three analytical workloads:

| Workload | Description |
|---|---|
| Q1 | Broad scan, grouped aggregation and multiple aggregate expressions |
| Q6 | Selective scan and scalar revenue aggregation |
| Q3 | Adapted three-table analytical join, aggregation and top-N ordering |

Two dataset sizes are evaluated:

| Lineitems | Orders | Customers | Total relational rows |
|---:|---:|---:|---:|
| 100,000 | 24,896 | 13,705 | 138,601 |
| 1,000,000 | 249,987 | 19,996 | 1,269,983 |

The datasets reuse the deterministic TPC-H-derived subsets
from the preceding scaling and multi-table join experiments.

The adapted Q3 workload uses the corresponding orders and
customers referenced by each lineitem subset.

This is not an official TPC-H benchmark.

### 3.2. Configured parallelism

Four nominal parallelism levels are evaluated.

| Nominal level | DuckDB threads | ClickHouse max_threads | PostgreSQL workers per Gather |
|---:|---:|---:|---:|
| 1 | 1 | 1 | 0 |
| 2 | 2 | 2 | 1 |
| 4 | 4 | 4 | 3 |
| 8 | 8 | 8 | 7 |

For PostgreSQL, the nominal level includes the possibility
of leader participation.

These settings are not equivalent guarantees of physical
resource allocation or actual concurrent execution.

PostgreSQL retains its natural cost-based planning decisions.
Parallel execution is not artificially forced.

### 3.3. Sampling protocol

The experiment contains:

- Two dataset sizes.
- Three workloads.
- Three database engines.
- Four nominal parallelism configurations.
- Six executions per configuration.

This produces 72 configurations and 432 timed executions.

The first execution of each configuration is treated as
a warmup and excluded from descriptive statistics.

The remaining 360 executions are retained, providing five
measurements per configuration.

Engine execution order is rotated, and parallelism order
is varied to mitigate systematic execution-order effects.

The measurements use client-observed wall-clock latency,
including result retrieval.

Configuration changes, table creation, data loading,
integrity checks and diagnostic instrumentation are
excluded from the primary timed measurements.

### 3.4. Correctness and physical layout controls

The benchmark reconstructs isolated experimental tables.

Canonical data digests are compared with the historical
scaling and join experiments.

All three database engines must contain identical logical
datasets, as verified through row counts and ordered
content digests.

Query results are validated against canonical reference
results.

ClickHouse active part layouts are checked before and
after each workload. The benchmark rejects observed
physical layout changes during these checks.

Natural part layouts are retained rather than forcing
all experimental tables into a single merged part.

These checks reduce physical layout confounding but do
not prove the absence of all transient background activity.

### 3.5. Execution environment

The experiments use:

- DuckDB 1.4.4.
- ClickHouse 25.8.33.6.
- PostgreSQL 17.12.
- Apple M5 Pro host with 18 logical CPUs and 24 GiB RAM.
- Docker-hosted ClickHouse and PostgreSQL.
- Native embedded DuckDB.

The Docker environment exposes 18 CPUs and approximately
7.75 GiB of memory.

The engines do not have identical deployment boundaries,
memory budgets or communication overhead.

Consequently, absolute cross-engine latency comparisons
must be interpreted in the context of these deployments.

Within-engine speedups provide the principal measure of
parallel scaling.

## 4. Evaluation metrics

For each configuration, the analysis reports mean latency,
median latency, sample standard deviation, minimum,
maximum and coefficient of variation.

### 4.1. Speedup

For a fixed engine, workload and dataset size:

    S(p) = T(1) / T(p)

where T(1) is the latency at nominal parallelism one and
T(p) is the latency at nominal parallelism p.

Mean-based and median-based speedups are calculated
separately.

The baseline is measured within this experiment rather
than taken from an earlier benchmark.

### 4.2. Nominal efficiency

    E(p) = 100 * S(p) / p

This measures scaling relative to the configured nominal
parallelism.

It is not a measurement of CPU utilization, actual worker
efficiency or hardware resource efficiency.

### 4.3. Marginal latency reduction

For adjacent configurations a and b:

    M(a,b) = 100 * (1 - T(b) / T(a))

Positive values indicate lower latency after increasing
parallelism. Negative values indicate a performance
regression.

### 4.4. Statistical robustness

The coefficient of variation is calculated as:

    CV = 100 * sample_standard_deviation / mean

Configurations with CV >= 20% are flagged as highly variable.

The threshold is a descriptive reporting convention,
not a statistical significance criterion.

No additional measurements are excluded.

The analysis also compares mean-based and median-based
configuration rankings and the direction of performance
changes between adjacent parallelism levels.

## 5. Parallel scaling results

### 5.1. Absolute execution latency

![Analytical query latency](../figures/parallelism/20261213T115239_777119Z/parallelism_latency.png)

The observed performance depends on the database engine,
workload, dataset size and configured parallelism.

At 100,000 lineitems, increasing nominal parallelism
produces relatively small and sometimes inconsistent
performance improvements.

At 1,000,000 lineitems, all nine engine-workload combinations
achieve lower mean and median latency at p=8 than at p=1.

### 5.2. Observed fastest configurations

The following table reports the configuration with the
lowest observed mean latency for each engine and workload
at 1,000,000 lineitems.

| Query | Engine | Nominal p | Mean latency (ms) | Mean speedup |
|---|---|---:|---:|---:|
| Q1 | DuckDB | 8 | 8.912 | 3.609x |
| Q1 | ClickHouse | 8 | 29.658 | 2.741x |
| Q1 | PostgreSQL | 8 | 136.278 | 3.657x |
| Q6 | DuckDB | 8 | 1.726 | 2.766x |
| Q6 | ClickHouse | 4 | 10.579 | 2.132x |
| Q6 | PostgreSQL | 4 | 22.974 | 3.100x |
| Q3 | DuckDB | 8 | 5.531 | 1.805x |
| Q3 | ClickHouse | 8 | 20.385 | 2.717x |
| Q3 | PostgreSQL | 8 | 34.178 | 2.836x |

These configurations are observed minima among the tested
settings, not proven optimal configurations.

DuckDB achieves the lowest observed mean latency among
the three engines for each of these workloads.

PostgreSQL nevertheless achieves substantial relative
speedups, illustrating that absolute latency and relative
parallel scalability measure different properties.

### 5.3. Effect of dataset size

![Parallel speedup](../figures/parallelism/20261213T115239_777119Z/parallelism_speedup.png)

The following table compares mean speedup at p=8 relative
to p=1 for the two dataset sizes.

| Query | Engine | 100K speedup | 1M speedup |
|---|---|---:|---:|
| Q1 | DuckDB | 1.045x | 3.609x |
| Q1 | ClickHouse | 1.203x | 2.741x |
| Q1 | PostgreSQL | 1.743x | 3.657x |
| Q6 | DuckDB | 0.986x | 2.766x |
| Q6 | ClickHouse | 1.072x | 2.052x |
| Q6 | PostgreSQL | 0.978x | 3.050x |
| Q3 | DuckDB | 0.837x | 1.805x |
| Q3 | ClickHouse | 1.016x | 2.717x |
| Q3 | PostgreSQL | 1.032x | 2.836x |

Every engine-workload combination exhibits greater
mean-based speedup at 1M than at 100K.

At the smaller dataset size, additional parallelism can
introduce scheduling, synchronization and coordination
overheads that outweigh the available performance benefit.

These mechanisms are plausible architectural explanations
rather than individually isolated causal measurements.

### 5.4. Nominal parallel efficiency

![Nominal parallel efficiency](../figures/parallelism/20261213T115239_777119Z/parallelism_efficiency.png)

The measured speedups are sublinear relative to the
configured nominal parallelism.

For example, DuckDB's Q1 speedup of 3.609x at p=8
corresponds to approximately 45.1% nominal efficiency.

This does not mean that 45.1% of the CPU resources
were utilized.

The nominal efficiency metric incorporates the effects
of actual execution decisions, serial work, scheduling,
synchronization and other overheads.

### 5.5. Diminishing returns

![Marginal scaling](../figures/parallelism/20261213T115239_777119Z/parallelism_marginal.png)

The following table reports the percentage reduction in
mean latency when increasing nominal parallelism from
four to eight at 1,000,000 lineitems.

| Query | DuckDB | ClickHouse | PostgreSQL |
|---|---:|---:|---:|
| Q1 | 18.873% | 4.641% | 1.837% |
| Q6 | 22.598% | -3.897% | -1.627% |
| Q3 | 6.345% | 17.140% | 0.618% |

DuckDB continues to improve across all three workloads.

ClickHouse exhibits workload-dependent scaling: Q3
continues to benefit, Q1 improves modestly, and Q6
becomes slightly slower.

PostgreSQL exhibits a performance plateau across the
three workloads.

These small differences are descriptive observations and
should not be interpreted as statistically established
performance regressions or improvements.

## 6. Native execution diagnostics

The diagnostic experiment independently reconstructs
the experimental datasets and evaluates all 72
engine-workload-size-parallelism configurations.

Diagnostic instrumentation is not included in the
primary benchmark timings.

Diagnostic observations are not pooled with the five
retained primary measurements.

### 6.1. PostgreSQL worker selection

![PostgreSQL workers](../figures/parallelism/20261213T115239_777119Z/parallelism_postgresql_workers.png)

The following table reports the maximum launched workers
per Gather observed in the diagnostic executions.

| Dataset | Query | p=1 | p=2 | p=4 | p=8 |
|---|---|---:|---:|---:|---:|
| 100K | Q1 | 0 | 1 | 1 | 1 |
| 100K | Q6 | 0 | 0 | 0 | 0 |
| 100K | Q3 | 0 | 0 | 0 | 0 |
| 1M | Q1 | 0 | 1 | 3 | 3 |
| 1M | Q6 | 0 | 1 | 3 | 3 |
| 1M | Q3 | 0 | 1 | 3 | 3 |

At 100K, the planner selects a parallel execution plan
for Q1 but retains serial plans for Q6 and Q3.

At 1M, all three workloads use parallel execution
when additional workers are permitted.

Increasing the configured worker limit from three to
seven does not increase the observed number of planned
or launched workers.

All planned workers are successfully launched in these
diagnostic executions.

The observed plateau is therefore consistent with the
planner selecting fewer workers than the configured
maximum, rather than a failure to launch planned workers.

The diagnostics do not establish which individual
cost-model parameter determines the selected worker count.

### 6.2. DuckDB profiling evidence

![Native execution diagnostics](../figures/parallelism/20261213T115239_777119Z/parallelism_native_diagnostics.png)

The ratio of profiling CPU time to profiling latency
provides indirect evidence of concurrent execution.

At 1,000,000 lineitems:

| Query | p=1 | p=2 | p=4 | p=8 |
|---|---:|---:|---:|---:|
| Q1 | 0.955 | 1.805 | 3.343 | 6.050 |
| Q6 | 0.874 | 1.597 | 2.865 | 4.295 |
| Q3 | 0.753 | 1.376 | 1.890 | 2.241 |

At 100,000 lineitems, all observed ratios remain below one.

At 1,000,000 lineitems, the ratio increases with
configured parallelism for all three workloads.

This is consistent with greater concurrent processing
at the larger dataset size.

Q1 exhibits the greatest increase, while Q3 exhibits
more limited scaling.

The smaller dataset contains one storage row group
per relation, restricting the available scan-level
parallel work.

Other execution operators can also affect the available
parallelism.

The profiling ratio is not an exact active-thread count,
CPU utilization percentage or direct measurement of
hardware occupancy.

### 6.3. ClickHouse execution evidence

For every workload at both dataset sizes, ClickHouse
reports the same number of rows read across the four
parallelism configurations.

At 1M lineitems, Q1 and Q6 each read 1,000,000 rows,
while Q3 reads 1,269,983 relational rows.

The observed speedups are therefore not explained by
a reduction in the reported number of rows read.

The diagnostic peak thread counts are:

| Query | p=1 | p=2 | p=4 | p=8 |
|---|---:|---:|---:|---:|
| Q1 | 1 | 3 | 5 | 9 |
| Q6 | 1 | 3 | 5 | 9 |
| Q3 | 2 | 3 | 5 | 9 |

These counts are observed at both dataset sizes.

The reported peak can exceed configured max_threads
because additional execution threads may be involved.

Peak thread usage does not establish how many threads
perform useful computation throughout the query.

### 6.4. ClickHouse memory trade-offs

At 1,000,000 lineitems, the diagnostic query memory
measurements are:

| Query | p=1 (MiB) | p=2 (MiB) | p=4 (MiB) | p=8 (MiB) |
|---|---:|---:|---:|---:|
| Q1 | 8.49 | 9.90 | 14.34 | 17.09 |
| Q6 | 5.51 | 6.18 | 7.93 | 8.88 |
| Q3 | 70.81 | 64.46 | 64.37 | 73.77 |

Q1 and Q6 exhibit increasing memory consumption as
configured parallelism increases.

Q3 exhibits a non-monotonic relationship, reflecting
its different execution and intermediate-state requirements.

These measurements illustrate that parallel execution
can introduce memory-performance trade-offs.

They are individual diagnostic observations rather than
statistical estimates of memory consumption.

### 6.5. Interpretation across engines

The native diagnostics measure different quantities:

| Engine | Available execution evidence |
|---|---|
| DuckDB | Profiling CPU time, latency, row groups and operators |
| ClickHouse | Peak threads, read counters and query memory |
| PostgreSQL | Planned workers, launched workers and parallel-aware operators |

These measurements must not be combined into a single
cross-engine actual-thread or CPU utilization metric.

The diagnostic evidence instead provides complementary
architectural explanations for the observed scaling behavior.

## 7. Statistical robustness

![Robustness analysis](../figures/parallelism/20261213T115239_777119Z/parallelism_robustness.png)

All 432 primary executions pass result validation.

The statistical analysis independently reconstructs
720 summary statistic values from the raw measurements.
All reconstructed values match the original summary.

The robustness results are:

| Metric | 100K | 1M |
|---|---:|---:|
| Best configuration agreement | 2/9 | 8/9 |
| Complete configuration ranking agreement | 1/9 | 8/9 |
| Monotonic mean improvement | 0/9 | 7/9 |
| Monotonic median improvement | 1/9 | 6/9 |
| Adjacent performance direction agreement | 18/27 | 26/27 |
| p=8 faster than p=1 by mean | 6/9 | 9/9 |
| p=8 faster than p=1 by median | 6/9 | 9/9 |
| Mean/median agreement on p=8 versus p=1 | 7/9 | 9/9 |
| High-CV configurations | 10/36 | 3/36 |

Overall, 13 of the 72 configurations have CV >= 20%.

The mean-based and median-based fastest configurations
agree in 10 of 18 engine-workload-size groups.

Complete configuration rankings agree in 9 of 18 groups.

The larger dataset exhibits more consistent performance
improvements, fewer high-variability configurations and
greater agreement between descriptive statistics.

At 100K, the observed fastest setting is frequently
sensitive to the choice of mean or median latency.

At 1M, the main parallel scaling conclusions are
considerably more robust to this choice.

These results do not establish statistical significance.
All retained measurements remain included in the analysis.

## 8. Common assessment

The experiment demonstrates that columnar execution
and parallel execution provide complementary performance
mechanisms.

Columnar storage reduces unnecessary attribute access,
while parallel execution can distribute eligible
processing work across concurrent execution resources.

The preceding storage, projection and sorting-key
experiments examine how much work is required.

The parallelism experiment examines how effectively
the engines execute that work under different
parallelism configurations.

DuckDB combines low absolute latency with substantial
parallel speedups at the larger dataset size.

ClickHouse benefits from additional execution streams,
but the benefit depends on the workload and may
introduce additional memory consumption.

PostgreSQL also benefits substantially from parallel
execution. Its cost-based planner may deliberately
select fewer workers than the configured maximum.

The results therefore do not support the claim that
parallel analytical execution is exclusive to
columnar database systems.

Instead, the comparison highlights differences in
storage organization, execution pipelines, operator
behavior, scheduling and optimization decisions.

Increasing nominal parallelism is not universally
beneficial, particularly for smaller workloads.

The appropriate configuration depends on the amount
of available work, the execution plan, the resource
budget and the database engine.

## 9. Limitations

The experiment has the following limitations:

1. Only two dataset sizes and three analytical workloads
   are evaluated.

2. Five retained repetitions per configuration support
   descriptive analysis but provide limited statistical
   evidence.

3. The engines use different deployment models and
   memory budgets.

4. Nominal parallelism settings do not guarantee
   equivalent resource allocation.

5. Exact active-thread counts are unavailable for DuckDB
   through the tested profiling interface.

6. ClickHouse peak threads may include additional
   execution threads.

7. PostgreSQL worker counts describe per-Gather maxima
   and exclude the leader.

8. Native diagnostic metrics have different measurement
   boundaries and are not directly interchangeable.

9. Diagnostic tables are independently reconstructed.
   Their physical layouts may differ from the primary
   benchmark tables.

10. Diagnostic executions are individual observations
    and include instrumentation overhead.

11. Physical layout and background activity checks
    cannot exclude every transient environmental effect.

12. The experiment does not evaluate concurrent clients,
    distributed execution, energy efficiency or
    larger-than-memory workloads.

13. Observed fastest configurations are not universally
    optimal settings.

14. The workload is derived from TPC-H but is not an
    official TPC-H benchmark.

These limitations restrict the generalizability of
the results without invalidating the controlled
descriptive comparisons.

## 10. Reproducibility

### 10.1. Implementations

The experiment is implemented using:

- [Primary benchmark](../scripts/benchmark_parallelism.py)
- [Native diagnostics](../scripts/capture_parallelism_plans.py)
- [Statistical analysis](../scripts/analyze_parallelism_statistics.py)
- [Figure generation](../scripts/plot_parallelism.py)

The implementations reuse the existing canonical dataset,
database connection helpers, relational loading procedures
and result validation functions.

### 10.2. Definitive primary evidence

Directory:

[Primary results](../results/parallelism/20261213T115239_777119Z/)

Important artifacts:

- [Metadata](../results/parallelism/20261213T115239_777119Z/metadata.json)
- [Raw measurements](../results/parallelism/20261213T115239_777119Z/raw.csv)
- [Summary statistics](../results/parallelism/20261213T115239_777119Z/summary.csv)
- [Dataset integrity](../results/parallelism/20261213T115239_777119Z/dataset_integrity.csv)
- [Dataset cardinalities](../results/parallelism/20261213T115239_777119Z/dataset_cardinalities.csv)
- [Validated results](../results/parallelism/20261213T115239_777119Z/validated_results.json)
- [Physical layouts](../results/parallelism/20261213T115239_777119Z/physical_layouts.json)
- [Configuration](../results/parallelism/20261213T115239_777119Z/configuration.json)
- [Background activity](../results/parallelism/20261213T115239_777119Z/background_activity.json)

### 10.3. Definitive diagnostic evidence

Directory:

[Execution diagnostics](../results/parallelism_plans/20261213T115936_142031Z/)

Important artifacts:

- [Diagnostic metadata](../results/parallelism_plans/20261213T115936_142031Z/metadata.json)
- [DuckDB runtime](../results/parallelism_plans/20261213T115936_142031Z/duckdb_runtime.csv)
- [DuckDB operators](../results/parallelism_plans/20261213T115936_142031Z/duckdb_operators.csv)
- [DuckDB row groups](../results/parallelism_plans/20261213T115936_142031Z/duckdb_row_groups.csv)
- [ClickHouse runtime](../results/parallelism_plans/20261213T115936_142031Z/clickhouse_runtime.csv)
- [PostgreSQL runtime](../results/parallelism_plans/20261213T115936_142031Z/postgresql_runtime.csv)
- [PostgreSQL operators](../results/parallelism_plans/20261213T115936_142031Z/postgresql_operators.csv)

Native execution plans, profiles and query-log evidence
are preserved in the same directory.

### 10.4. Definitive statistical evidence

Directory:

[Statistical analysis](../results/parallelism_statistics/20261213T120650_062281Z/)

Artifacts:

- [Metadata](../results/parallelism_statistics/20261213T120650_062281Z/metadata.json)
- [Descriptive statistics](../results/parallelism_statistics/20261213T120650_062281Z/descriptive_statistics.csv)
- [Observed fastest configurations](../results/parallelism_statistics/20261213T120650_062281Z/optimal_configurations.csv)
- [Marginal scaling](../results/parallelism_statistics/20261213T120650_062281Z/marginal_scaling.csv)
- [Dataset size comparison](../results/parallelism_statistics/20261213T120650_062281Z/dataset_size_comparison.csv)
- [Execution diagnostic synthesis](../results/parallelism_statistics/20261213T120650_062281Z/execution_diagnostics.csv)
- [Robustness summary](../results/parallelism_statistics/20261213T120650_062281Z/robustness_summary.csv)

### 10.5. Reproduction commands

From the repository root, with the required Python
environment, database services and canonical dataset
available:

    python scripts/benchmark_parallelism.py --rows 100000 1000000

    python scripts/capture_parallelism_plans.py --rows 100000 1000000

    python scripts/analyze_parallelism_statistics.py

    python scripts/plot_parallelism.py

The primary benchmark and diagnostic scripts create
timestamped output directories.

The downstream scripts use pinned definitive evidence
directories to preserve provenance.

To analyze a newly generated experiment, update the
corresponding reference paths consistently throughout
the downstream pipeline.

The plotting script can regenerate the published figures
directly from the existing definitive statistical artifacts.

The [figure provenance file](../figures/parallelism/20261213T115239_777119Z/source.txt)
records source, implementation and generated figure
SHA-256 digests.

Both PNG and PDF versions of all seven figures are
available in the
[figure directory](../figures/parallelism/20261213T115239_777119Z/).

## 11. Conclusion

Parallel execution substantially improves analytical
query performance at the larger tested dataset size.

The benefit depends on the workload, available work,
execution architecture and optimizer decisions.

Native diagnostics demonstrate why configured parallelism
must be distinguished from actual execution behavior.

The experiment complements the preceding columnar storage,
projection, sorting-key and join analyses by examining
another important dimension of analytical database
performance.

The results support workload-aware configuration and
careful interpretation of database benchmarks rather
than a universal recommendation to maximize thread counts.
