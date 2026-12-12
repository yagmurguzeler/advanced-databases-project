# Columnar Databases: DuckDB and ClickHouse

**INFO-H415 — Advanced Databases**

A comparative study of DuckDB and ClickHouse for analytical workloads, with PostgreSQL as a row-oriented baseline. The project examines query performance, small batch inserts, targeted updates, physical storage efficiency, column projection, and query execution mechanisms as data volume increases. Dataset integrity, experimental configuration, and statistical robustness are examined through reproducible methodology audits. Additional controlled experiments examine PostgreSQL index trade-offs and ClickHouse sorting-key selection.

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

- **Analytical queries:** TPC-H Q1 and Q6.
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
| `figures/` | Write, storage, projection, execution, statistical, update, and sorting-key figures |
| `data/` | Local generated datasets and preliminary smoke tests; ignored by Git |

The original analytical and write benchmark results are retained
separately from the independent reproduction and additional
experiments.

### Documentation

- [Project plan](docs/plan.md)
- [Technical foundations and original benchmarks](docs/technical_notes.md)
- [Physical storage and query execution](docs/storage_and_execution.md)
- [Methodology audit and statistical robustness](docs/benchmark_methodology_audit.md)
- [PostgreSQL update execution and index trade-offs](docs/postgresql_update_execution.md)
- [ClickHouse sorting keys, sparse indexes and granularity](docs/clickhouse_sorting_keys.md)
- [Independent scaling reproduction](results/reproduction/20261212T104700_697597Z/)

## References

- [DuckDB TPC-H extension](https://duckdb.org/docs/current/core_extensions/tpch)
- [TPC-H benchmark](https://www.tpc.org/tpch/)
- [ClickHouse documentation](https://clickhouse.com/docs)
- [PostgreSQL documentation](https://www.postgresql.org/docs/17/)
