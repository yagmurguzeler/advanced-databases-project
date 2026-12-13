# Physical Storage and Query Execution in Columnar Databases

## 1. Objectives

This document complements [technical_notes.md](technical_notes.md) by investigating physical storage consumption, compression, projection-width sensitivity and the alignment of filter predicates with the ClickHouse sorting key. The original analytical and write benchmarks remain the primary team results. The additional experiments use the same TPC-H-derived sales reporting application.

## 2. Experimental environment

The experiments were conducted on 12 December 2026.

| Component | Configuration |
| --- | --- |
| Processor | Apple M5 Pro, 18 physical and logical cores |
| Host memory | 24 GiB |
| Operating system | macOS 26.7.3, ARM64 |
| Python | 3.12.14 |
| Docker | 29.7.2, AArch64, 18 CPUs, approximately 7.75 GiB RAM |
| DuckDB | 1.4.4 |
| ClickHouse | 25.8.33.6 |
| PostgreSQL | 17.12 |
| Python clients | clickhouse-connect 0.15.1; psycopg 3.2.13 |
| Plotting | matplotlib 3.11.2 |

DuckDB runs inside the host Python process; ClickHouse and PostgreSQL run inside Docker, with HTTP and TCP client connections respectively. Neither container has an explicit individual CPU quota, affinity or memory limit. For the experiments described in this document, DuckDB uses one configured thread, ClickHouse uses `max_threads = 1` with result caching disabled, and PostgreSQL parallel workers and JIT are disabled. These settings do not guarantee that all execution activity is restricted to a single thread. The separate [parallel execution experiment](parallel_execution.md) investigates higher configured parallelism levels. Psycopg automatic preparation is disabled. DuckDB uses a 1 GB memory limit in the projection experiment. These settings do not equalize resource boundaries, transport overhead or background activity.

## 3. Dataset and independent reproduction

DuckDB's TPC-H generator at scale factor 0.2 produces 1,199,969 lineitem records. Four nested subsets contain 1,000, 10,000, 100,000 and 1,000,000 records, selected in `(l_orderkey, l_linenumber)` order. Each has 16 attributes. This is an adapted workload, not an official TPC-H benchmark.

An independent reproduction of the original Q1/Q6 scaling experiment produced 144 raw observations and 24 summaries. All four dataset SHA-256 digests matched the original metadata, and the relative engine ordering was reproduced for every query and size.

| Query | Engine | Original mean (ms) | Reproduction mean (ms) |
| --- | --- | ---: | ---: |
| Q1 | DuckDB | 36.851 | 26.913 |
| Q1 | ClickHouse | 55.837 | 56.590 |
| Q1 | PostgreSQL | 388.156 | 306.270 |
| Q6 | DuckDB | 8.974 | 6.337 |
| Q6 | ClickHouse | 17.446 | 17.305 |
| Q6 | PostgreSQL | 52.418 | 43.728 |

These one-million-row timings are not pooled. Hardware, software, cache state and system activity can influence absolute latency.

Independent reproduction evidence: [metadata, raw observations, and statistical summary](../results/reproduction/20261212T104700_697597Z/).

## 4. Physical storage architecture

### DuckDB

Native tables are organized into row groups and column segments. Allocation blocks are distinct from row groups and execution vectors. The observed block size is 256 KiB; the million-row table contains nine row groups and 328 segments including validity segments. Storage inspection identifies BitPacking for numeric and date values, Dictionary compression for low-cardinality strings, FSST for comment text at larger sizes, and Constant compression for validity information. Bit packing reduces the bits required for suitable values; dictionaries replace repeated values with references; FSST encodes frequently occurring byte sequences. The smallest subset uses uncompressed comment segments. Vectorized execution processes vectors in data chunks and is distinct from columnar storage itself.

### ClickHouse

The MergeTree tables use `ORDER BY (l_orderkey, l_linenumber)`. Inserts create sorted parts, which background merges can combine. The sorting key supplies the sparse primary index in this configuration; it identifies candidate granules rather than enforcing uniqueness. Configured index granularity is 8,192 rows, but actual granule sizes depend on part boundaries and settings. Wide parts store columns in separate files; Compact parts share a data file. The million-row snapshot has three Wide parts (900,000 rows) and five Compact parts (100,000 rows).

### PostgreSQL

The analytical baseline uses ordinary heap tables without secondary indexes. Attributes of a record are stored together in tuples on 8 KiB pages. Sequential scans access heap pages even when only a subset of attributes is needed. The separate indexed write configuration is not the analytical or storage baseline.

## 5. Storage efficiency and compression

DuckDB storage is measured as the checkpointed standalone database file minus its empty-file size; each copied subset is validated against the original digest. ClickHouse storage is the sum of active-part bytes on disk from `system.parts`, with active-part consistency checked during collection. PostgreSQL storage is the total relation size of the unindexed table. These boundaries differ and are not uniform filesystem allocation or whole-server disk usage measurements.

| Rows | DuckDB (MiB) | ClickHouse (MiB) | PostgreSQL (MiB) |
| ---: | ---: | ---: | ---: |
| 1,000 | 0.500 | 0.050 | 0.164 |
| 10,000 | 0.500 | 0.464 | 1.484 |
| 100,000 | 3.000 | 4.629 | 14.664 |
| 1,000,000 | 26.750 | 45.585 | 144.195 |

![Storage scaling](../figures/storage/20261212T105133_145151Z/storage_scaling.png)

At one million rows, DuckDB and ClickHouse have measured footprints 81.45% and 68.39% smaller than PostgreSQL, respectively (5.39x and 3.16x size ratios). Different representations, metadata and allocation units also contribute; the differences cannot be attributed exclusively to columnar organization.

![Storage at one million rows](../figures/storage/20261212T105133_145151Z/storage_one_million.png)

| Rows | DuckDB bytes/row | ClickHouse bytes/row | PostgreSQL bytes/row |
| ---: | ---: | ---: | ---: |
| 1,000 | 524.29 | 52.64 | 172.03 |
| 10,000 | 52.43 | 48.67 | 155.65 |
| 100,000 | 31.46 | 48.54 | 153.76 |
| 1,000,000 | 28.05 | 47.80 | 151.20 |

![Bytes per row](../figures/storage/20261212T105133_145151Z/bytes_per_row.png)

DuckDB allocates two 256 KiB blocks at both smallest sizes, after subtracting the empty file. At one million rows it allocates 107 blocks, with 106 distinct primary blocks referenced by inspected segments. Fixed allocation overhead is amortized as the dataset grows.

ClickHouse's internal compression ratio (uncompressed data bytes divided by compressed data bytes) increases from 2.360 to 2.507 across the tested sizes. At one million rows, 119,788,948 uncompressed bytes become 47,779,544 compressed bytes, a 60.11% reduction. Active-part bytes on disk total 47,798,986. Internal compression and cross-engine footprint reduction are distinct metrics.

| Column | Compression ratio |
| --- | ---: |
| l_linenumber | 7.210 |
| l_shipinstruct | 5.378 |
| l_orderkey | 4.690 |
| l_linestatus | 4.133 |
| l_discount | 2.922 |
| l_comment | 2.213 |
| l_extendedprice | 1.590 |
| l_shipdate | 0.996 |

![ClickHouse column compression](../figures/storage/20261212T105133_145151Z/clickhouse_column_compression.png)

Per-column statistics cover only Wide parts (90% of the largest subset). Compact parts do not expose usable separate column-byte statistics here; zero values do not imply zero storage. Table-level ratios include all active parts. Repeated values can compress well, whereas date columns show slight expansion in this snapshot.

## 6. Column projection benchmark

Five nested full-table aggregate workloads return one row each, avoiding large result transfers. P1 sums extended price; P2 adds quantity; P4 adds discount and tax; P8 adds four integer identifiers; P16 adds year extraction for three dates and length aggregates for five strings. P1/P2/P4 share decimal input types and are the more controlled comparison. Wider projections also change computation and output width.

There are 60 configurations, six executions each, with the first excluded: 360 raw observations and 300 measured observations. Engine and projection orders rotate. Cross-engine results, repeated results and nested aggregate prefixes are validated. Mean, median, sample standard deviation, range and coefficient of variation are retained. Previously checksum-validated tables are reused; full digests are not recomputed during projection runs.

| Projection | DuckDB mean ms | ClickHouse mean ms | PostgreSQL mean ms |
| --- | ---: | ---: | ---: |
| P1 | 0.777 | 6.091 | 43.783 |
| P2 | 1.618 | 8.745 | 52.311 |
| P4 | 3.982 | 17.182 | 78.681 |
| P8 | 6.925 | 30.324 | 97.888 |
| P16 | 35.973 | 78.189 | 277.996 |

![Projection latency](../figures/projection/20261212T105654_039887Z/projection_latency_1m.png)

DuckDB has the lowest mean latency in all 20 size/width combinations; ClickHouse beats PostgreSQL in 11, including every projection at 100,000 and one million rows. At one million rows, speedups relative to PostgreSQL are:

| Projection | DuckDB | ClickHouse |
| --- | ---: | ---: |
| P1 | 56.34x | 7.19x |
| P2 | 32.32x | 5.98x |
| P4 | 19.76x | 4.58x |
| P8 | 14.14x | 3.23x |
| P16 | 7.73x | 3.56x |

![Projection speedup](../figures/projection/20261212T105654_039887Z/projection_speedup_1m.png)

The narrowest projection gives the largest relative advantage. P16/P1 latency ratios are 46.29x, 12.84x and 6.35x for DuckDB, ClickHouse and PostgreSQL. Large proportional increases from small baselines do not imply worse absolute performance. Additional aggregation work and data types prevent attributing the differences solely to column pruning.

![Normalized projection latency](../figures/projection/20261212T105654_039887Z/projection_normalized_1m.png)

![P1 scaling](../figures/projection/20261212T105654_039887Z/projection_scaling_p1.png)

![P16 scaling](../figures/projection/20261212T105654_039887Z/projection_scaling_p16.png)

Seventeen configurations have coefficients of variation of at least 20%. For example, million-row DuckDB P2 has mean 1.618 ms, median 1.178 ms, sample SD 0.931 ms and CV 57.54%. No measured observations are selectively excluded. Four sizes and five measured runs do not establish asymptotic complexity.

## 7. Execution plans and runtime evidence

Nine workloads at one million rows are diagnosed: Q1, Q6, P1/P2/P4/P8/P16, F_KEY and F_DATE. DuckDB EXPLAIN and EXPLAIN ANALYZE, ClickHouse plans/index information/pipelines and query logs, and PostgreSQL EXPLAIN ANALYZE with BUFFERS and JSON output are retained. Unique log comments identify ClickHouse executions. These are separate single diagnostic observations, not repeated latency benchmarks.

| Query | ClickHouse referenced columns | Read rows | Logical MB | Selected marks |
| --- | ---: | ---: | ---: | ---: |
| Q1 | 7 | 1,000,000 | 52 | 100/100 |
| Q6 | 4 | 1,000,000 | 26 | 100/100 |

Neither shipment-date workload aligns with the leading sorting-key attribute. Both select all recorded marks but require fewer than 16 columns. PostgreSQL sequential scans examine one million rows in each query: Q1 retains 985,844 and Q6 retains 19,254. Both access 18,448 shared heap blocks. Selectivity alone does not determine scan volume.

## 8. Column pruning evidence

| Projection | ClickHouse logical MB | ClickHouse compressed-read MB | PostgreSQL shared heap blocks |
| --- | ---: | ---: | ---: |
| P1 | 8.000 | 5.032 | 18,448 |
| P2 | 16.000 | 7.982 | 18,448 |
| P4 | 32.000 | 13.404 | 18,448 |
| P8 | 64.000 | 23.674 | 18,448 |
| P16 | 154.789 | 47.780 | 18,448 |

All projections read one million records in ClickHouse. P1 reports 94.83% less logical read volume than P16. P1 through P8 access eight-byte logical representations; P16 adds dates and variable-length strings. MB here denotes decimal megabytes.

![ClickHouse projection read volume](../figures/query_plans/20261212T110613_843663Z/clickhouse_projection_read_volume.png)

![PostgreSQL heap blocks](../figures/query_plans/20261212T110613_843663Z/postgresql_projection_heap_blocks.png)

PostgreSQL accesses 18,448 × 8,192 bytes = 144.125 MiB of heap-page volume in each sequential scan, matching the main heap size. Additional expressions still increase latency. Shared blocks include hits and reads; OS caching may satisfy reads. Logical bytes, compressed-read counters and buffer accesses are not directly comparable physical disk I/O measurements. DuckDB plans are retained for further operator inspection; the quantitative read-volume comparison uses ClickHouse and PostgreSQL.

## 9. Sorting-key alignment and granule pruning

Two predicates are chosen from first-percentile boundaries. Both queries compute COUNT(*) and SUM(l_extendedprice) over the million-row table. F_KEY uses `l_orderkey <= 10052`; F_DATE uses `l_shipdate <= DATE '1992-03-17'`. Their results are validated across engines.

| Metric | F_KEY | F_DATE |
| --- | ---: | ---: |
| Matching rows | 10,005 | 10,208 |
| Selectivity | 1.0005% | 1.0208% |
| ClickHouse read rows | 20,000 | 1,000,000 |
| Selected parts | 1/8 | 8/8 |
| Selected marks | 2/100 | 100/100 |
| Logical read MB | 0.320 | 10.000 |
| Compressed-read MB | 0.135 | 7.040 |
| PostgreSQL rows examined | 1,000,000 | 1,000,000 |
| PostgreSQL shared heap blocks | 18,448 | 18,448 |

![Granule pruning](../figures/query_plans/20261212T110613_843663Z/clickhouse_granule_pruning.png)

F_KEY reads 98% fewer rows, selects 98% fewer marks and reports 96.80% lower logical read volume than F_DATE. The sparse index selects candidate granules rather than individual records, explaining why more records are read than match. The counts describe the captured part layout.

![Filter scan comparison](../figures/query_plans/20261212T110613_843663Z/filter_scan_comparison.png)

The PostgreSQL baseline lacks supporting indexes. An indexed configuration could behave differently. The comparison illustrates physical design, not columnar storage in isolation. Alternative ClickHouse sorting keys can change pruning, compression and write behavior. A subsequent [controlled sorting-key investigation](clickhouse_sorting_keys.md) evaluates a shipment-date-oriented layout and includes a fixed-granularity control. Ingestion and merge costs remain outside the scope of that investigation.

## 10. Overall assessment

DuckDB provides the lowest measured analytical latency and smallest million-row footprint in this project, with embedded execution and segment-level compression. Small tables incur allocation overhead; the original parameterized 100-row insert test does not establish maximum bulk-ingestion throughput.

ClickHouse combines compression, selective column access and sparse-index pruning with low native batch-insert latency in the original benchmark. HTTP overhead, part layout, sorting-key selection and background merges influence behavior. Its original synchronous ALTER TABLE UPDATE result describes that mutation method, not every available update mechanism.

PostgreSQL remains competitive for some small analytical queries and supports efficient targeted updates with an appropriate B-tree in the original write benchmark. Its unindexed heap baseline consumes more storage and scans complete heap pages even for narrow projections. The indexed update access path is outside the scope of these analytical plans but is examined separately in the [PostgreSQL update execution analysis](postgresql_update_execution.md).

The findings support workload-specific physical design: columnar organization and compression benefit analytical scans, sorting keys determine opportunities for granule pruning, and record-location and write mechanisms matter for targeted updates. No system is universally superior.

## 11. Limitations

- Embedded versus Docker client/server deployment and different resource boundaries.
- Engine-specific storage boundaries, type representations and allocation overhead; no uniform whole-server disk measurement.
- Per-column ClickHouse compression statistics cover Wide parts only.
- Projection width changes aggregation work, data types and result width.
- Warm caches, uncontrolled background activity and limited repetitions; physical device I/O is not isolated.
- Single diagnostic executions are not latency benchmarks.
- Filter predicates differ in type and distribution despite similar selectivity; PostgreSQL analytical tables are unindexed.
- Existing validated tables are reused; full digests are not recomputed for every workload.
- This storage and execution study does not evaluate joins. A subsequent [multi-table analytical join investigation](multi_table_joins.md) examines an adapted TPC-H Q3 workload across all four lineitem scales. Concurrent-user workloads, distributed scaling, sustained ingestion and larger lineitem scales remain outside the project's experimental scope; no asymptotic complexity claims are made.

## 12. Reproducibility

Follow [README.md](../README.md) for database setup and dependencies. Prepare the validated subsets if necessary:

```bash
python scripts/run_scaling.py
```

Run the additional experiments:

```bash
python scripts/benchmark_storage.py
python scripts/benchmark_projection.py
python scripts/capture_query_plans.py
```

Reproduce the figures from the saved evidence:

```bash
python scripts/plot_storage.py --source results/storage/20261212T105133_145151Z
python scripts/plot_projection.py --source results/projection/20261212T105654_039887Z
python scripts/plot_query_plans.py --source results/query_plans/20261212T110613_843663Z
```

New executions produce timestamped directories; use the corresponding completed source directory when plotting new results. Physical layouts and runtime counters may vary between runs.

Evidence: [storage results](../results/storage/20261212T105133_145151Z/), [projection results](../results/projection/20261212T105654_039887Z/), [execution evidence](../results/query_plans/20261212T110613_843663Z/). Each figure directory contains source.txt documenting provenance and measurement boundaries. PNG and PDF versions are retained.

### Technical references

- [DuckDB storage internals](https://duckdb.org/docs/1.4/internals/storage)
- [DuckDB execution format](https://duckdb.org/docs/current/internals/vector)
- [ClickHouse MergeTree](https://clickhouse.com/docs/engines/table-engines/mergetree-family/mergetree)
- [ClickHouse sparse primary indexes](https://clickhouse.com/docs/guides/best-practices/sparse-primary-indexes)
- [PostgreSQL page layout](https://www.postgresql.org/docs/17/storage-page-layout.html)
