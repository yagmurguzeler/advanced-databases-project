# Columnar Databases with DuckDB and ClickHouse

## 1. Scope

This project compares analytical queries and small write batches in DuckDB and ClickHouse, using PostgreSQL as a row-oriented baseline. Its application scenario is sales reporting: summarising order lines, calculating revenue, adding new records, and correcting existing comments.

The original implementation uses adapted TPC-H data and two single-table analytical queries. A supplementary experiment evaluates an adapted TPC-H Q3 query joining customers, orders, and lineitems. The project evaluates a single local deployment of each system; it does not test distributed operation, concurrent users, or the complete TPC-H workload.

## 2. Foundations of Columnar Storage

### Row-oriented and column-oriented layouts

In a row-oriented layout, the attributes belonging to a record are stored together. In a column-oriented layout, values from each attribute are stored together within storage blocks. A query that aggregates prices over many records can therefore read the relevant columns without reading every attribute of every record. Columnar storage still supports relational tables and SQL; physical layout and logical data model are separate choices. [Columnar storage](https://clickhouse.com/resources/engineering/what-is-columnar-storage)

For this project, Q6 needs shipment date, discount, quantity, and extended price. It does not need the comment text or every identifier. This makes it a useful example of an analytical workload involving only part of a table's schema.

### Compression, execution, and skipping

Grouping values by column brings values of the same type together, providing opportunities for compression. Storage blocks can also carry metadata that helps eliminate blocks irrelevant to a filter. These mechanisms reduce work only when the data distribution and query predicates make them useful. They do not imply that every columnar query is faster. [Columnar storage](https://clickhouse.com/resources/engineering/what-is-columnar-storage)

Vectorized execution processes batches of values through operators instead of calling an operator separately for every individual value. DuckDB and ClickHouse both use this execution model. Columnar storage concerns the physical organization of data; vectorization concerns how operators process data in memory. [DuckDB execution format](https://duckdb.org/docs/current/internals/vector), [ClickHouse architecture](https://github.com/ClickHouse/docs-reference/blob/master/docs/en/development/architecture.md)

Small updates introduce a different workload from large scans. Locating the target records, modifying storage, maintaining indexes, and acknowledging the write can matter more than reading a few columns. The benchmark therefore includes writes as well as analytical queries.

## 3. Database Implementations

### DuckDB

DuckDB runs inside the Python process rather than behind a separate database server. Our scripts connect directly to a persistent local `.duckdb` file. There is no client/server network round trip on the query path. [DuckDB deployment](https://duckdb.org/overview/)

Its storage is divided into row groups with columnar data inside them. Row groups support features including compression and parallel processing. During execution, DuckDB operators work on vectors collected into data chunks. Thus an aggregation can combine column scans with batched computation. [DuckDB 1.4 storage](https://www.duckdb.org/docs/1.4/internals/storage), [DuckDB execution format](https://duckdb.org/docs/current/internals/vector)

In the scaling experiments, DuckDB uses one query thread. The tests exercise its native table storage, not direct queries against external CSV or Parquet files. The original scaling experiments do not measure compression ratios or attribute the observed speed to any one internal mechanism. The additional [storage and execution experiments](storage_and_execution.md) inspect DuckDB segment compression methods, storage allocation, and query execution behavior.

### ClickHouse

ClickHouse is accessed through its HTTP interface using `clickhouse-connect`. The server runs in Docker. Its engine processes column batches, while its MergeTree storage organizes records into sorted data parts that can be merged in the background. [ClickHouse architecture](https://github.com/ClickHouse/docs-reference/blob/master/docs/en/development/architecture.md), [MergeTree parts](https://github.com/ClickHouse/ClickHouse/blob/master/docs/get-started/quickstarts/create-your-first-mergetree-table.mdx)

The project tables use:

```sql
ENGINE = MergeTree
ORDER BY (l_orderkey, l_linenumber)
```

This sorting expression determines record order within each part. When no separate primary key is specified, the sorting key also supplies the sparse primary index. That index helps identify ranges that may contain matching records; it does not enforce unique keys. Our order favors identifying order lines, while Q1 and Q6 filter on other attributes. The original benchmark is not a query-specific tuning study. A subsequent [controlled sorting-key experiment](clickhouse_sorting_keys.md) evaluates an alternative ship-date-oriented layout and verifies the main pruning advantages under fixed granularity. [MergeTree organization](https://github.com/ClickHouse/ClickHouse/blob/master/docs/get-started/quickstarts/create-your-first-mergetree-table.mdx), [ClickHouse primary index](https://github.com/ClickHouse/docs-reference/blob/master/docs/en/development/architecture.md)

Inserts use synchronous native batches. Updates use `ALTER TABLE ... UPDATE` with `mutations_sync = 1`, so timing includes completion on the local server. This measures the mutation method chosen by our scripts, rather than every update strategy available in ClickHouse. [Synchronous mutations](https://clickhouse.com/blog/handling-updates-and-deletes-in-clickhouse)

### PostgreSQL baseline

PostgreSQL runs in Docker and is accessed through Psycopg over TCP. Its standard heap tables store rows within fixed-size pages. A B-tree index provides an additional search structure whose leaf entries identify table records. [PostgreSQL page layout](https://www.postgresql.org/docs/17/storage-page-layout.html), [B-tree structure](https://www.postgresql.org/docs/17/btree.html)

Analytical query tests use heap tables without secondary indexes. Write tests include both an unindexed heap and a heap with a B-tree on `(l_orderkey, l_linenumber)`. The index is created before timing, while any work needed to maintain it during insertion remains inside the measured operation. PostgreSQL query parallel workers and JIT are disabled for these runs.

## 4. Experimental Method

### Dataset

DuckDB's existing TPC-H generator produces the canonical dataset at scale factor 0.2. It contains 1,199,969 `lineitem` records. The benchmark uses nested prefixes of 1,000, 10,000, 100,000, and 1,000,000 records, ordered by `(l_orderkey, l_linenumber)`. These prefixes are deterministic subsets, not independent random samples. The same records are loaded into each system. [TPC-H generator](https://duckdb.org/docs/current/core_extensions/tpch)

### Operations

| Operation | Purpose | Definition |
| --- | --- | --- |
| Q1 | Aggregate order-line measures | Filter shipment dates, group by return flag and line status, and compute sums, averages, and counts |
| Q6 | Calculate discounted revenue | Filter shipment dates, discount, and quantity, then sum extended price multiplied by discount |
| Insert | Append a small batch | Add 100 held-out records beyond the one-million-row prefix |
| Update | Correct existing records | Change `l_comment` for the first 100 records in key order |

Q1 uses a fixed date boundary of 2 September 1998. Q6 uses shipment dates in 1994, discount between 0.05 and 0.07, and quantity below 24. Both are adapted standard queries, not a complete or audited TPC-H benchmark.

### Timing and validation

- Execute each operation six times and exclude the first execution.
- Report the arithmetic mean and sample standard deviation of the remaining five timings.
- Measure Python client wall time through result fetching or write acknowledgement.
- Validate complete dataset digests during scaling setup and compare query outputs across engines. Allow small floating-point differences where representations differ.
- For each write trial, construct a fresh copy of the baseline table. Exclude copying, index creation, SQL construction, validation, and cleanup from timing.
- After writes, verify total record count and the contents of the 100 affected records.

The original scaling queries use one DuckDB thread and ClickHouse `max_threads = 1`; PostgreSQL parallel query workers are disabled. This reduces query parallelism differences without limiting every background task. ClickHouse query-result caching is disabled. Data caches remain warm, including from validation, so these are not cold-cache measurements.

## 5. Observed Results

The tables below use the completed four-size scaling run and the completed batch/index write run committed in `results/`. Values are mean client elapsed time in milliseconds, rounded to three decimal places.

### Analytical queries at one million records

| Query | DuckDB | ClickHouse | PostgreSQL, no secondary index |
| --- | ---: | ---: | ---: |
| Q1 | 36.851 | 55.837 | 388.156 |
| Q6 | 8.974 | 17.446 | 52.418 |

DuckDB has the lowest measured latency for both queries in this configuration. At one million records, both columnar systems are faster than the unindexed PostgreSQL baseline. At smaller sizes, connection overhead forms a larger part of the end-to-end time; PostgreSQL is faster than ClickHouse for Q6 at 1,000 and 10,000 records.

Between 100,000 and 1,000,000 records, PostgreSQL's Q1 time rises from 38.918 ms to 388.156 ms, approximately tracking the tenfold increase in table size. DuckDB and ClickHouse also grow, but not by an identical factor. Four data sizes and five measured repetitions do not establish an asymptotic complexity class or justify extrapolation to production scale.

### Writes in a one-million-record table

| Operation | DuckDB | ClickHouse | PostgreSQL, no index | PostgreSQL, indexed |
| --- | ---: | ---: | ---: | ---: |
| Insert 100 records | 78.145 | 2.941 | 6.822 | 6.820 |
| Update 100 records | 5.097 | 98.295 | 317.793 | 2.216 |

The indexed PostgreSQL update is approximately 143 times faster than its unindexed counterpart in this run. The indexed configuration changes how target records can be located. The supplementary [PostgreSQL update execution analysis](postgresql_update_execution.md) confirms that the unindexed configuration uses a sequential scan, whereas the indexed configuration uses a bitmap heap scan supported by 100 bitmap index scans. These diagnostic observations complement rather than replace the repeated latency measurements.

DuckDB's insert latency remains around 78–85 ms across the tested table sizes. Its parameterized statement contains 100 complete records. Python value conversion, statement processing, execution, and commit all contribute to the measured time; this experiment does not isolate those components. It therefore does not measure DuckDB's maximum bulk-ingestion throughput.

### Evidence files

- [Analytical query summary](../results/scaling_20261211T130700_729251Z_summary.csv)
- [Analytical query metadata](../results/scaling_20261211T130700_729251Z_metadata.json)
- [Batch/index write summary](../results/writes_batch_index_20261211T131807_025472Z_summary.csv)
- [Batch/index write metadata](../results/writes_batch_index_20261211T131807_025472Z_metadata.json)

The matching `_raw.csv` files retain individual trial timings. Earlier smoke tests and the original write method are separate experiments and should not be pooled with these runs.

## 6. Interpretation and Limitations

The supplementary [PostgreSQL update execution analysis](postgresql_update_execution.md)
captures actual indexed and unindexed update plans across
all four dataset sizes. It provides evidence of sequential
scans, bitmap index access, buffer activity, WAL generation,
and additional B-tree storage requirements.

These single instrumented executions help explain the
original repeated write benchmark but do not replace its
latency measurements.

The supplementary [methodology audit](benchmark_methodology_audit.md)
independently verifies the canonical dataset prefixes, cross-engine
data integrity, current database configurations, and descriptive
statistics for the original benchmarks, analytical reproduction,
and projection experiments.

The audit supports the robustness of the principal analytical
rankings while documenting timing variability and differences
in memory configuration, deployment, and write durability.
These differences limit causal attribution of performance
advantages solely to row-oriented or column-oriented storage.

The measurements support a workload-specific assessment: DuckDB performed well for local analytical queries, ClickHouse had low latency for its native 100-record insert batch, and indexed PostgreSQL performed well for targeted comment updates.

They do not isolate columnar layout as the sole cause. Embedded versus client/server execution, HTTP versus TCP transport, Docker, data types, statement processing, physical ordering, and durability defaults differ. A PostgreSQL index is a separate configuration, not an additional database engine. A fixed batch of 100 writes also becomes a smaller fraction of the table as table size increases.

The original analytical workload has two single-table queries. The additional experiments extend the investigation with storage measurements, five projection workloads, two selective-filter workloads, and a three-relation analytical join workload. The largest join dataset contains one million lineitems and their associated orders and customers. A supplementary [parallel execution experiment](parallel_execution.md) evaluates Q1, Q6, and adapted Q3 at 100,000 and 1,000,000 lineitems under four nominal parallelism configurations. It distinguishes configured parallelism, native execution behavior, and measured speedup. The project does not evaluate concurrent clients, sustained ingestion, distributed scaling, broader join workloads, or larger lineitem scales. Compression and vectorization explain relevant architectural choices, but their individual contributions cannot be fully isolated by the current experimental design.

The additional [physical storage and query execution study](storage_and_execution.md) provides analytical execution plans, additional query workloads, and the hardware and Docker resource configuration for the independent reproduction and extension experiments. The indexed PostgreSQL update access path is investigated separately in the supplementary update execution study, which also examines buffer activity, WAL generation, and index storage overhead. All results should be presented with their recorded settings, measurement boundaries, and variability rather than as a universal ranking.

The supplementary [multi-table analytical join investigation](multi_table_joins.md)
evaluates an adapted TPC-H Q3 query at all four lineitem scales.

At one million lineitems, the observed mean client wall times
are 5.325 ms for DuckDB, 38.185 ms for ClickHouse, and
72.379 ms for unindexed PostgreSQL.

Separate execution diagnostics examine hash-table build
orientation, intermediate cardinalities, predicate evaluation,
and PostgreSQL cardinality estimation.

The findings demonstrate that analytical performance depends
on physical execution strategies as well as storage layout.
They do not isolate the causal contribution of individual
execution mechanisms.
