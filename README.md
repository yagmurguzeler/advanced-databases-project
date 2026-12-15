# Columnar Databases: DuckDB and ClickHouse

**INFO-H415 — Advanced Databases**

A comparative study of DuckDB and ClickHouse for analytical workloads, with PostgreSQL as a row-oriented baseline. The project examines query performance, small batch inserts, targeted updates, physical storage efficiency, column projection, and query execution mechanisms as data volume increases. Dataset integrity, experimental configuration, and statistical robustness are examined through reproducible methodology audits. Additional controlled experiments examine PostgreSQL index trade-offs and ClickHouse sorting-key selection. A supplementary multi-table analytical experiment investigates join performance, physical join orientation, and cardinality estimation. A supplementary parallel execution experiment examines workload-dependent scaling and native execution behavior.

## Team

- Helin Mazı
- Renata Espinosa
- Utku Nanto
- Yağmur Güzeler

## Database Systems

| System | Version | Deployment |
| --- | --- | --- |
| DuckDB | 1.4.4 | Embedded Python library |
| ClickHouse | 25.8.33.6 | Docker |
| PostgreSQL | 17.12 | Docker |

## Benchmark

The workload uses data from the TPC-H generator provided by DuckDB. Four nested subsets of the `lineitem` table contain **1,000, 10,000, 100,000, and 1,000,000 rows**.

- **Original analytical queries:** TPC-H Q1 and Q6.
- **Supplementary analytical query:** adapted TPC-H Q3, joining customers, orders, and lineitems.
- **Inserts:** a batch of 100 held-out records.
- **Updates:** changes to the comments of 100 records selected by key.
- **Index comparison:** PostgreSQL writes are measured with and without a B-tree index on `(l_orderkey, l_linenumber)`.

Each operation runs six times. The first run is excluded; the remaining five determine the mean and sample standard deviation. Query results and affected records are validated across systems. Write trials use fresh table copies, with setup and validation excluded from timing.

These are adapted TPC-H experiments, not official TPC-H benchmark results. Measurements include client overhead, and the systems use different deployment models and physical layouts. ClickHouse updates use `ALTER TABLE UPDATE` with local completion awaited.

## Additional Experiments

The original analytical and write benchmarks are complemented by
three additional investigations:

- **Physical storage and compression:** storage footprints across
  all four dataset sizes, DuckDB segment compression methods,
  and ClickHouse table-level and column-level compression statistics.
- **Column projection:** five nested workloads accessing 1, 2, 4,
  8, and 16 attributes, evaluated across all four dataset sizes.
- **Execution analysis:** execution plans and runtime diagnostics
  for nine workloads, including a comparison of sorting-key and
  non-sorting-key predicates with approximately equal selectivity.

The original analytical scaling benchmark was also independently
reproduced. All four dataset checksums matched, and the relative
engine rankings were reproduced for every query and dataset size.

### Selected Findings

At one million records:

| Measurement | DuckDB | ClickHouse | PostgreSQL |
| --- | ---: | ---: | ---: |
| Measured storage footprint (MiB) | 26.75 | 45.58 | 144.20 |
| One-column projection mean (ms) | 0.777 | 6.091 | 43.783 |
| Sixteen-column projection mean (ms) | 35.973 | 78.189 | 277.996 |

DuckDB and ClickHouse have measured storage footprints 81.45%
and 68.39% smaller than the unindexed PostgreSQL baseline,
respectively.

ClickHouse reports 94.83% less logical read volume for the
one-column projection than for the sixteen-column projection.

For two predicates matching approximately 1% of the records,
the sorting-key predicate selects only 2 of 100 recorded
granules, while the non-sorting-key predicate selects all 100.

These results describe the tested configurations. Storage
measurement boundaries, deployment models, physical layouts,
and execution mechanisms differ between systems.

## Methodology and Statistical Robustness

The experimental methodology was independently audited to
verify dataset integrity, database configuration, and the
robustness of the observed performance rankings.

- All four dataset sizes match the intended canonical
  TPC-H prefixes, the three database systems, and the
  original committed SHA-256 reference digests.
- The canonical source contains 1,199,969 records with
  no duplicate composite key groups.
- All 140 benchmark configurations and 700 measured
  observations were independently validated against
  their saved summaries.
- Mean and median performance rankings agree for
  136 of 140 configurations.
- All 24 analytical configuration ranks were reproduced
  in an independent execution of the scaling benchmark.
- 31 of 140 configurations have a coefficient of
  variation of at least 20%. All measured observations
  are retained.

The configuration audit confirms the intended analytical
session controls but also identifies differences in
deployment, memory configuration, physical organization,
and write durability policies.

Consequently, the results describe the tested database
configurations rather than a fully resource-matched or
durability-equivalent comparison.

See the [methodology audit](docs/benchmark_methodology_audit.md)
for detailed evidence, statistical figures, and limitations.

## PostgreSQL Update Execution Analysis

The original write benchmark is complemented by eight
instrumented PostgreSQL update execution plans covering
all four dataset sizes, with and without the composite
B-tree index.

At one million records:

| Diagnostic measurement | Unindexed | Indexed |
| --- | ---: | ---: |
| Execution time (ms) | 304.323 | 0.482 |
| Shared buffer hits + reads | 18,733 | 911 |
| WAL bytes | 23,567 | 34,847 |
| Index footprint (MiB) | 0 | 30.094 |

The unindexed configuration uses a sequential scan,
whereas the indexed configuration uses a bitmap heap
scan supported by 100 bitmap index scans.

The indexed configuration reports 95.14% fewer buffer
access events, but generates 47.86% more WAL bytes.

These are single instrumented executions, not repeated
client-side latency benchmarks. The original repeated
write measurements remain the principal latency results.

See the [PostgreSQL update execution analysis](docs/postgresql_update_execution.md)
for execution mechanisms, figures, and limitations.

## ClickHouse Sorting-Key Analysis

A controlled MergeTree experiment compares two physical layouts:

- Order-key sorting: `(l_orderkey, l_linenumber)`.
- Ship-date sorting: `(l_shipdate, l_orderkey, l_linenumber)`.

Five workloads are evaluated across all four dataset sizes.
A supplementary million-row experiment uses fixed granularity,
with 123 searchable granules in both layouts.

Fixed-granularity results at one million records:

| Query | Order key (ms) | Ship date (ms) | Preferred layout |
| --- | ---: | ---: | --- |
| Q1 | 52.564 | 52.252 | No substantial difference |
| Q6 | 12.835 | 5.535 | Ship date |
| P1 | 5.184 | 5.222 | No substantial difference |
| F_KEY | 1.843 | 9.015 | Order key |
| F_DATE | 5.180 | 1.912 | Ship date |

Ship-date sorting achieves speedups of 2.32x for Q6 and
2.71x for F_DATE. Order-key sorting achieves a 4.89x
speedup for F_KEY.

Both selective filters eliminate 121 of 123 searchable
granules when aligned with the leading sorting-key attribute,
reducing the number of records read by 98.36%.

The ship-date layout requires approximately 0.66% more
active-part storage in the fixed-granularity experiment.

The two experiments contain 250 measured executions across
50 configurations. The findings demonstrate workload-specific
physical-design trade-offs rather than a universally optimal
sorting key.

See the [ClickHouse sorting-key analysis](docs/clickhouse_sorting_keys.md)
for execution evidence, granularity controls, figures, and limitations.

## Multi-Table Analytical Joins

A supplementary experiment extends the original single-table
analytical workloads with an adapted TPC-H Q3 query joining
customers, orders, and lineitems.

The four dataset sizes retain the original lineitem prefixes
and include their associated orders and customers.
All relation contents and query outputs are validated across
the three database systems.

Mean client wall time in milliseconds:

| Lineitems | DuckDB | ClickHouse | PostgreSQL |
| ---: | ---: | ---: | ---: |
| 1,000 | 0.802 | 3.465 | 0.698 |
| 10,000 | 0.841 | 3.226 | 1.336 |
| 100,000 | 1.291 | 6.655 | 6.871 |
| 1,000,000 | 5.325 | 38.185 | 72.379 |

At one million lineitems, the three relations contain
1,269,983 records in total.

DuckDB and ClickHouse achieve mean speedups of approximately
13.59x and 1.90x relative to the unindexed PostgreSQL baseline.

The experiment retains 60 measured observations across
12 configurations. Mean and median rankings agree at all
four dataset sizes.

Separate execution diagnostics reveal differences in physical
join orientation:

- DuckDB and PostgreSQL build their hash tables from filtered
  customers and the customer-orders intermediate result.
- ClickHouse builds its hash tables from filtered orders and
  filtered lineitems in the observed million-lineitem plan.
- PostgreSQL overestimates the second join and aggregation
  cardinalities by approximately 10.32x and 27.65x,
  respectively, at the largest scale.

These findings illustrate the importance of physical join
strategies and optimizer decisions alongside columnar storage.

The experiment does not isolate the causal contribution of
individual execution mechanisms. The results are specific
to the tested query, physical designs, and deployment settings.

See the [multi-table analytical join investigation](docs/multi_table_joins.md)
for methodology, execution plans, statistical analysis,
figures, and limitations.

## Parallel Analytical Query Execution

A supplementary experiment evaluates Q1, Q6, and adapted Q3
at 100,000 and 1,000,000 lineitems under four nominal
parallelism configurations: 1, 2, 4, and 8.

The experiment contains 72 configurations, 432 timed
executions, and 360 retained measurements.

Mean speedup at nominal parallelism eight relative to one,
at one million lineitems:

| Query | DuckDB | ClickHouse | PostgreSQL |
| --- | ---: | ---: | ---: |
| Q1 | 3.609x | 2.741x | 3.657x |
| Q6 | 2.766x | 2.052x | 3.050x |
| Q3 | 1.805x | 2.717x | 2.836x |

All nine engine-workload combinations achieve greater
mean-based speedup at one million lineitems than at
100,000 lineitems.

Separate native execution diagnostics demonstrate that
configured parallelism does not guarantee equivalent
actual execution resources:

- DuckDB profiling provides indirect evidence of concurrent
  processing through the CPU-time-to-latency ratio.
- ClickHouse reports peak thread counts that may exceed
  configured max_threads.
- PostgreSQL selects three workers per Gather at the largest
  dataset size for both nominal levels four and eight.

The observed fastest configurations agree between mean
and median latency in eight of nine groups at one million
lineitems, compared with two of nine at 100,000 lineitems.

These findings demonstrate workload-dependent parallel
scaling rather than a universal benefit from maximizing
thread counts.

See the [parallel execution investigation](docs/parallel_execution.md)
for methodology, execution diagnostics, statistical analysis,
figures, and limitations.

## Setup

Requires Python 3.9 or later and Docker Desktop. Python 3.11 or later is recommended for a new environment.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip install matplotlib
```

For a new local setup, start the database containers:

```bash
docker run -d --name adb-clickhouse \
  -p 127.0.0.1:8123:8123 \
  -e CLICKHOUSE_DB=benchmark \
  -e CLICKHOUSE_USER=benchmark \
  -e CLICKHOUSE_PASSWORD=benchmark_local \
  -v adb-clickhouse-data:/var/lib/clickhouse \
  --ulimit nofile=262144:262144 \
  clickhouse/clickhouse-server:25.8

docker run -d --name adb-postgres \
  -p 127.0.0.1:5433:5432 \
  -e POSTGRES_DB=benchmark \
  -e POSTGRES_USER=benchmark \
  -e POSTGRES_PASSWORD=benchmark_local \
  -v adb-postgres-data:/var/lib/postgresql/data \
  postgres:17
```

For an existing setup, use `docker start adb-clickhouse adb-postgres`. The credentials above are local development defaults. Docker tags may resolve to newer patch releases; each benchmark records the actual engine versions.

## Run

Run from the project directory after both database services are ready:

```bash
# Prepare matching datasets and measure Q1 and Q6
python scripts/run_scaling.py

# Measure inserts and updates, including both PostgreSQL index configurations
python scripts/benchmark_writes_fair.py

# Generate analytical query charts
python scripts/plot_results.py
```

Raw timings, summaries, and run metadata are saved in `results/`. Data files are stored in `data/`. The `scripts` directory also contains the initial connection, loading, and comparison experiments.

### Additional experiments

After preparing the validated datasets with `run_scaling.py`:

```bash
python scripts/benchmark_storage.py
python scripts/benchmark_projection.py
python scripts/capture_query_plans.py
```

The scripts create timestamped result directories.

To reproduce the figures associated with the saved experiments:

```bash
python scripts/plot_storage.py --source results/storage/20261212T105133_145151Z
python scripts/plot_projection.py --source results/projection/20261212T105654_039887Z
python scripts/plot_query_plans.py --source results/query_plans/20261212T110613_843663Z
```

For new experiments, substitute the corresponding completed
result directory in the plotting commands.

The execution collector checks its query definitions against
the committed reference metadata. Its runtime measurements
are diagnostic observations rather than repeated latency
benchmarks.

### Methodology audits and statistical analysis

With the validated benchmark datasets and database
services available:

```bash
python scripts/audit_dataset_integrity.py
python scripts/audit_database_configuration.py
```

The statistical analysis uses the committed reference
benchmark files and does not require database connections:

```bash
python scripts/analyze_benchmark_statistics.py
python scripts/plot_benchmark_statistics.py --source results/statistics/20261212T155333_396202Z
```

To plot a newly generated statistical analysis, substitute
its completed result directory.

The configuration audit records the current environment,
not historical proof of every original benchmark setting.
The statistical analysis is descriptive and retains all
five measured repetitions per configuration.

### Q1/Q6 scaling and DuckDB query processing

The focused [query-processing study](docs/duckdb_query_processing.md)
connects columnar foundations and the retained DuckDB Q1/Q6 plans
to the retail analytics workload. Its offline analysis reuses
the existing measurements and validation helpers:

```bash
python scripts/analyze_query_scaling.py
python -m unittest discover -s tests -p test_query_scaling_analysis.py -v
```

It calculates consecutive growth ratios, empirical exponents,
separate mean/median fits and goodness of fit, and log-log figures
with proportional reference lines. It also joins projection
latencies, accessed columns, and engine-specific read diagnostics.
No database connections or new benchmark timings are involved.
Four dataset sizes support finite-range observations rather
than asymptotic complexity claims. Retained derived evidence is
in `results/query_processing_analysis/20261215T221146_213628Z/`.

### PostgreSQL update execution diagnostics

With the validated datasets and database services available:

```bash
python scripts/capture_postgresql_update_plans.py
python scripts/plot_postgresql_update_plans.py --source results/postgresql_update_plans/20261212T160545_148492Z
```

The collector uses fresh scratch tables and retains
execution plans, buffer and WAL counters, and validation
results. Original benchmark tables are not updated.

For a new experiment, substitute its completed result
directory in the plotting command.

### ClickHouse sorting-key experiments

With the validated datasets and ClickHouse service available:

```bash
python scripts/benchmark_clickhouse_sorting.py

python scripts/benchmark_clickhouse_sorting.py --rows 1000000 --fixed-granularity

python scripts/plot_clickhouse_sorting.py \
  --source results/clickhouse_sorting/20261212T163151_867470Z \
  --fixed results/clickhouse_sorting_fixed/20261212T171018_253652Z
```

Both experiments use isolated scratch tables and validate
their contents against the canonical dataset digests.
The original benchmark tables are not modified.

For new experiments, substitute the corresponding completed
result directories in the plotting command.

### Multi-table analytical join experiments

With the canonical TPC-H dataset and both database
services available:

```bash
python scripts/benchmark_joins.py --rows 1000 10000 100000 1000000

python scripts/capture_join_plans.py --rows 1000 10000 100000 1000000

python scripts/analyze_join_statistics.py
```

To regenerate the figures associated with the retained evidence:

```bash
python scripts/plot_joins.py \
  --source results/joins/20261213T000000_780600Z \
  --statistics results/join_statistics/20261213T003245_337866Z \
  --plans results/join_plans/20261213T000838_325063Z
```

The benchmark constructs referentially consistent relations
from the original lineitem prefixes and verifies their
contents across all three systems.

The diagnostic and statistical scripts use explicit retained
primary benchmark references. To analyze a newly generated
benchmark, update the corresponding reference constants
consistently before collecting and plotting new evidence.

The diagnostic executions are separate from the repeated
latency measurements. Original benchmark tables are preserved.

### Parallel analytical query experiments

With the canonical TPC-H dataset and both database
services available:

```bash
python scripts/benchmark_parallelism.py --rows 100000 1000000

python scripts/capture_parallelism_plans.py --rows 100000 1000000

python scripts/analyze_parallelism_statistics.py

python scripts/plot_parallelism.py
```

The primary benchmark and diagnostic collector use isolated
experimental tables and validate their contents against
the historical canonical datasets.

Diagnostic executions are separate from the repeated
client-side latency measurements.

The downstream scripts use pinned definitive evidence
directories. For newly generated experiments, update
the corresponding reference constants consistently.

Configured parallelism levels are not equivalent
guarantees of actual CPU resource allocation.

### Repository organization

| Location | Contents |
| --- | --- |
| `docs/` | Project plan and technical documentation |
| `scripts/` | Dataset preparation, benchmarks, execution analysis, and plotting |
| `results/` | Original analytical and write benchmark evidence |
| `results/reproduction/` | Independent reproduction of the analytical scaling benchmark |
| `results/storage/` | Physical storage and compression measurements |
| `results/projection/` | Projection benchmark observations and summaries |
| `results/query_plans/` | Execution plans, query logs, and runtime statistics |
| `results/statistics/` | Descriptive statistics and reproduction comparisons |
| `results/methodology_audit/` | Dataset integrity and configuration evidence |
| `results/postgresql_update_plans/` | Indexed and unindexed update execution diagnostics |
| `results/clickhouse_sorting/` | Sorting-key experiments across four dataset sizes |
| `results/clickhouse_sorting_fixed/` | Million-row fixed-granularity control |
| `results/joins/` | Multi-table join benchmark measurements and validation evidence |
| `results/join_plans/` | Join execution plans, runtime counters, and logical cardinalities |
| `results/join_statistics/` | Descriptive statistics and join ranking robustness |
| `results/parallelism/` | Parallel execution benchmark measurements and validation |
| `results/parallelism_plans/` | Native parallel execution plans and runtime diagnostics |
| `results/parallelism_statistics/` | Parallel scaling statistics and robustness analysis |
| `figures/` | Write, storage, projection, execution, statistical, update, sorting-key, join, and parallelism figures |
| `data/` | Local generated datasets and preliminary smoke tests; ignored by Git |

The original analytical and write benchmark results are retained
separately from the independent reproduction and additional
experiments.

### Documentation

- [Project plan](docs/plan.md)
- [Technical foundations and original benchmarks](docs/technical_notes.md)
- [Columnar query processing, DuckDB plans, and Q1/Q6 scaling](docs/duckdb_query_processing.md)
- [Physical storage and query execution](docs/storage_and_execution.md)
- [Methodology audit and statistical robustness](docs/benchmark_methodology_audit.md)
- [PostgreSQL update execution and index trade-offs](docs/postgresql_update_execution.md)
- [ClickHouse sorting keys, sparse indexes and granularity](docs/clickhouse_sorting_keys.md)
- [Multi-table analytical joins and optimizer behavior](docs/multi_table_joins.md)
- [Parallel analytical query execution](docs/parallel_execution.md)
- [Independent scaling reproduction](results/reproduction/20261212T104700_697597Z/)

## References

- [DuckDB TPC-H extension](https://duckdb.org/docs/current/core_extensions/tpch)
- [TPC-H benchmark](https://www.tpc.org/tpch/)
- [ClickHouse documentation](https://clickhouse.com/docs)
- [PostgreSQL documentation](https://www.postgresql.org/docs/17/)
