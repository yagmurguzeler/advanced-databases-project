# Columnar Databases: DuckDB and ClickHouse

**INFO-H415 — Advanced Databases**

A comparative study of DuckDB and ClickHouse for analytical workloads, with PostgreSQL as a row-oriented baseline. The project examines query performance, small batch inserts, and targeted updates as data volume increases.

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

## References

- [DuckDB TPC-H extension](https://duckdb.org/docs/current/core_extensions/tpch)
- [TPC-H benchmark](https://www.tpc.org/tpch/)
- [ClickHouse documentation](https://clickhouse.com/docs)
- [PostgreSQL documentation](https://www.postgresql.org/docs/17/)
