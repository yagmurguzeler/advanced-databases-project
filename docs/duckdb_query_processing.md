# Columnar Query Processing and DuckDB Execution: Scoped Audit and Analysis

## 1. Contribution scope and audit

This document covers the technology foundations, DuckDB execution, and Q1/Q6/scaling/projection evaluation assigned to this contribution. It uses the project's Retail Sales and Order Analytics application: the sales analytics and decision-support scenario over TPC-H-derived customer, order, and lineitem data described in [plan.md](plan.md) and [technical_notes.md](technical_notes.md).

The audit found substantial existing evidence. The additions complete missing explanations and calculations; they do not change experimental methodology, run database queries, or replace teammates' experiments.

| Assigned topic | Existing coverage | Work completed here |
| --- | --- | --- |
| Column projection | Projection benchmark, speedups, normalized latency figures, and read-volume figures. | Distinguish storage column pruning from expression projection; join existing latency, accessed-column, and diagnostic evidence in one validated table. |
| Vectorization | Brief explanation in technical notes and architectural discussion in the parallelism study. | Explain batching, operator overhead, and the difference between vectors, SIMD, and threads. |
| SIMD and operator overhead | No developed explanation or instruction-level measurements. | Add a general cost explanation with an explicit unmeasured-mechanism boundary. |
| Aggregation | Q1/Q6 SQL and retained plans; parallel and join investigations. | Explain aggregate state and the actual perfect-hash versus ungrouped operators observed here. |
| Selection vectors and late materialization | No developed account. | Explain position selection and deferred materialization; distinguish a general mechanism from what these plans establish. |
| DuckDB planning, DataChunks, vectors, and push execution | General execution overview; no complete account of these distinctions. | Add version-scoped implementation references and an execution walkthrough. |
| Predicate pushdown and zonemaps | Scan filters and general skipping discussion. | Explain integrated scan filters, output-versus-filter attributes, and the limits of pruning evidence. |
| Parallel execution | Extensive dedicated benchmark, native diagnostics, statistics, and figures. | Reuse that study and explain its relevance; do not repeat it. |
| Q1/Q6 scaling | Raw timings, means/SD, reproduction, and x-log/latency-linear charts. | Add consecutive growth ratios, local empirical exponents, mean/median regressions, fit diagnostics, and log-log plots with proportional references. |
| Application interpretation | Sales-reporting scope and validated report outputs. | Connect the assigned workloads to explicit reporting/correctness/growth/access requirements. |

Existing descriptive statistics are implemented by [analyze_benchmark_statistics.py](../scripts/analyze_benchmark_statistics.py); the new [analyze_query_scaling.py](../scripts/analyze_query_scaling.py) imports its validator rather than duplicating raw-repetition analysis. Existing [projection figures](../figures/projection/20261212T105654_039887Z/source.txt) and [read-volume figures](../figures/query_plans/20261212T110613_843663Z/source.txt) remain the primary visualizations for those properties. Q3 joins, writes, storage architecture, sorting-key experiments, and parallelism remain in their separate project studies.

## 2. Evidence categories

- **General mechanism:** a conceptual property of analytical query processing, not a measured cause of this project's latency.
- **DuckDB implementation:** a behavior documented for the 1.4 series or supported by source tagged `v1.4.4`, matching the retained engine version.
- **Observed execution:** an operator, cardinality, expression, or metric printed in a saved plan/profile.
- **Derived result:** a new calculation over unchanged historical benchmark observations.
- **Unverified:** a property not established by the available artifacts, including SIMD instructions executed, exact late-materialization behavior, original-run DuckDB device I/O, and original-run row groups skipped.

The original Q1/Q6, independent reproduction, projection timings, and diagnostic plans were collected in separate runs. New offline calculations do not make those runs simultaneous or resource-equivalent. No result below is a new benchmark measurement.

## 3. General columnar query-processing foundations

### 3.1. Column projection and expression projection

Storage column pruning avoids accessing attributes irrelevant to a query. An analytical report can scan many records while needing only a few of their attributes. In the project's PostgreSQL heap baseline, a sequential scan still accesses the containing heap pages even when few attributes are requested. The columnar engines can select relevant columns, although filters may need attributes absent from the returned output.

A physical `PROJECTION` operator is different: it selects, reorders, encodes, or computes expressions over its input. Q6's projection computes `l_extendedprice * l_discount`. Thus finding a `PROJECTION` node does not by itself quantify bytes saved, and counting the scan's output projections does not necessarily count all filter input columns.

The [projection experiment](storage_and_execution.md) returns one aggregate row at every width, reducing result-transfer effects. Its wider queries also add aggregation work, date extraction, and string-length computation. It is an analytical width experiment, not an isolated disk-I/O experiment.

### 3.2. Vectorized execution, SIMD, and operator overhead

**General mechanism:** a tuple-at-a-time operator interface can incur dispatch, interpretation, and function-call work for each record. Processing batches amortizes that work across many values and exposes tight typed loops with opportunities for locality and compiler optimization. This motivates vectorized execution, but does not imply a measured speedup of any fixed magnitude. See the foundational [MonetDB/X100 paper](https://www.cidrdb.org/cidr2005/papers/P19.pdf).

Vectorization and SIMD are distinct. A database execution vector is a software batch; SIMD is a hardware instruction operating on several lanes. A batch-processing loop may use SIMD where types, operations, compiler decisions, and the instruction set permit, but can also contain scalar work. Strings, branches, null handling, decimal representations, and hash lookups complicate the relationship. Parallel execution instead assigns work to concurrent threads or processes.

For illustration only, price `[100, 200, 300, 400]` and quantity `[2, 3, 4, 5]` produce amounts `[200, 600, 1200, 2000]` and sum `4000`. These are explanatory arrays, not TPC-H observations. They illustrate applying an operation over a batch; they do not establish which machine instructions an engine executes.

**Evidence boundary:** this project records neither disassembly nor instruction/branch/cache-miss counters. It cannot attribute a percentage of DuckDB's advantage to SIMD, dispatch elimination, or CPU-cache locality. Cross-engine latency is not an experiment that isolates those factors.

### 3.3. Selection vectors and late materialization

A selection vector identifies surviving positions rather than requiring every filtered value to be copied immediately. For the illustrative arrays above, `quantity < 4` selects positions `[0, 1]`; the same positions select the corresponding prices and quantities. Maintaining alignment is essential: a price must not be multiplied by a different record's quantity.

Late materialization is the broader strategy of delaying reconstruction or fetching of values until needed, retaining column values and positions through earlier processing where possible. Selection vectors can help represent surviving positions, but using a selection vector is not proof of a particular deferred storage-fetch strategy.

**DuckDB implementation:** [`PhysicalFilter` in v1.4.4](https://github.com/duckdb/duckdb/blob/v1.4.4/src/execution/operator/filter/physical_filter.cpp) evaluates `SelectExpression` into a `SelectionVector`. It references the input when all records survive and otherwise slices the chunk using selected positions. This is a concrete implementation example. Q1/Q6's saved filters are integrated into their scans; neither plan contains a separate `FILTER` node, so this source example must not be presented as the exact observed operator path for those queries.

**Evidence boundary:** the saved plans establish relevant columns, integrated filtering, and downstream expressions. They do not prove that extended price was fetched from storage only after all Q6 predicates had been evaluated, or quantify copies avoided through late materialization.

### 3.4. Aggregation

A scalar `SUM` updates an aggregate state while consuming qualifying values, then emits a final value. A grouped aggregate maintains states keyed by group values. `AVG` needs sufficient state to compute an average, such as a sum and non-null count; it is not generally equivalent to summing chunk averages. `COUNT(*)` counts records, which differs from counting non-null attribute values.

Aggregation can reduce millions of records to a small report, but still performs work on its input. Its state can be updated chunk by chunk while final output depends on consuming the input. Group cardinality and representation affect the algorithm and memory needs. Q1's low-cardinality flags and Q6's absence of grouping lead to different observed physical aggregate operators.

## 4. DuckDB-specific query execution

### 4.1. Planning and optimization

SQL is parsed and bound to tables, column types, and expressions. Logical optimization can move filters, eliminate unneeded attributes, and rewrite expressions before physical operators are selected. The physical plan is then organized for execution. The official [optimizer explanation](https://duckdb.org/2024/11/14/optimizers) describes transformations that preserve query semantics.

In this project, evidence for optimization is in the resulting plan: predicates appear inside scans; unused attributes are absent from scan output; Q1 uses internal compact encodings and references an intermediate expression; aggregate operators differ by workload. There is no captured per-rule optimizer trace, so the exact rule sequence or optimization time is unverified. These single-table Q1/Q6 plans do not establish a join-reordering result; see the separate [join study](multi_table_joins.md) for that topic.

`EXPLAIN` displays estimated cardinalities; `EXPLAIN ANALYZE` executes and reports observed operator output. An estimate is not a measurement, and an operator's output count is not necessarily the number of records examined or storage bytes read.

### 4.2. DataChunks and vectors

The [DuckDB 1.4 execution-format documentation](https://duckdb.org/docs/1.4/internals/vector) defines a `Vector` as a typed execution container and a `DataChunk` as a collection of vectors for a batch. The default `STANDARD_VECTOR_SIZE` is 2,048 records; a chunk can contain fewer records. This is not a SIMD lane count, disk block size, or storage row-group size.

Flat vectors store contiguous values. Constant vectors represent repeated values compactly. Dictionary vectors combine child data with position selection; sequence vectors represent an offset and increment. Such representations can avoid expanding some repeated values during execution. They do not imply that every operator runs over fully decompressed flat arrays.

For Q6, conceptually aligned vectors provide discount and extended price to a multiplication expression and then an aggregate. The saved plan does not report chunk counts, actual batch sizes, vector representations used at every stage, or SIMD instructions.

### 4.3. Push-based pipelines and physical operators

The tagged [`PipelineExecutor` source](https://github.com/duckdb/duckdb/blob/v1.4.4/src/parallel/pipeline_executor.cpp) fetches a chunk from a pipeline source and pushes it through intermediate operators toward a sink (`ExecutePushInternal`). Thus push-based processing does not mean that no source-fetch operation exists.

A scan supplies chunks; projections transform them; an aggregate consumes them into state. State combination/finalization and blocking operations create execution dependencies. An aggregate can later supply results to another pipeline. Q1's final ordering operates on aggregate output, not on all incoming lineitems. A displayed physical tree and an execution pipeline are related but are not interchangeable diagrams.

**General mechanism versus implementation:** batch processing, push-based scheduling, and columnar storage are separate design choices. These plans are evidence for DuckDB's selected operators, not a measurement of how much push-based scheduling contributes to latency.

### 4.4. Predicate pushdown, zonemaps, and pruning

Predicate pushdown evaluates applicable conditions closer to the data source, reducing values emitted to later operators. Zonemap pruning is a different mechanism: a min/max range can prove that a storage region cannot match and permit it to be skipped.

DuckDB automatically creates zonemaps for supported general-purpose types. Their effectiveness depends on value distribution and ordering; a range overlapping the predicate cannot be discarded solely because few individual records qualify. See [DuckDB 1.4 indexing guidance](https://duckdb.org/docs/1.4/guides/performance/indexing).

The project's lineitems are ordered by order key and line number, while Q1/Q6 filter by shipment date and other attributes. Their plan filters demonstrate pushdown, but do not expose original-run row-group skipping. `Type: Sequential Scan` does not mean zonemaps are categorically unavailable; nor does a selective filter prove pruning occurred.

The separate [serial parallelism diagnostics](../results/parallelism_plans/20261213T115936_142031Z/duckdb_operators.csv) report `operator_rows_scanned=1000000` for Q1 and Q6 at 1M/p=1, with scan outputs 985,844 and 19,254 respectively. Those are different diagnostic executions on reconstructed tables. They support distinguishing scanned input from filtered output, but are not original-run device-I/O measurements. Higher-parallelism cumulative counters must not be equated to unique physical records or bytes without accounting for profiler aggregation.

### 4.5. Aggregate selection and parallel execution

The [`v1.4.4` aggregate planner](https://github.com/duckdb/duckdb/blob/v1.4.4/src/execution/physical_plan/plan_aggregate.cpp) selects among physical strategies, including ungrouped and perfect-hash aggregation when eligible. Compact bounded group representations can support direct perfect-hash state addressing; general hash aggregation supports other grouping cases. An observed perfect-hash operator must not be relabeled as an ordinary general hash table.

The project's [parallel execution investigation](parallel_execution.md) already evaluates Q1/Q6 under nominal 1/2/4/8 configurations. It reports 1M DuckDB mean speedups of 3.609x for Q1 and 2.766x for Q6 at nominal eight versus one, and distinguishes those timings from profiles. CPU-time/latency ratios provide indirect concurrency evidence, not exact active-thread counts. The original scaling results use `threads=1` and must not be replaced by the parallel timings.

The official [grouped aggregation discussion](https://duckdb.org/2022/03/07/aggregate-hashtable) explains local aggregate state and parallel aggregation mechanisms generally. It is background; the retained Q1 plan specifically shows `PERFECT_HASH_GROUP_BY`. No new parallelism experiment is needed for this contribution.

## 5. Actual retained Q1 and Q6 plans

The primary evidence is the original million-lineitem [Q1 analyzed plan](../results/query_plans/20261212T110613_843663Z/duckdb/Q1_analyze.txt), [Q1 static plan](../results/query_plans/20261212T110613_843663Z/duckdb/Q1_explain.txt), [Q6 analyzed plan](../results/query_plans/20261212T110613_843663Z/duckdb/Q6_analyze.txt), and [Q6 static plan](../results/query_plans/20261212T110613_843663Z/duckdb/Q6_explain.txt). The collector is [capture_query_plans.py](../scripts/capture_query_plans.py). The new [plan-evidence table](../results/query_processing_analysis/20261215T221146_213628Z/duckdb_plan_evidence.csv) extracts only available values and leaves unavailable counters empty.

### 5.1. Q1: sales summary

Read the plan from its scan upward:

1. `TABLE_SCAN` (`SEQ_SCAN` in static output), with `l_shipdate <= DATE '1998-09-02'` integrated into the scan, emits **985,844** qualifying records from the million-record table.
2. The scan output lists six attributes: `l_returnflag`, `l_linestatus`, `l_quantity`, `l_extendedprice`, `l_discount`, and `l_tax`. Shipment date is an additional filter input. Thus seven attributes are logically referenced even though six are emitted by the scan.
3. `PROJECTION` nodes calculate discounted price and charge inputs. One expression computes `l_extendedprice * (1.00 - l_discount)`; an intermediate `#4` is then referenced in the charge expression `#4 * (1.00 + l_tax)`. Other projections compact the flags through `__internal_compress_string_utinyint`.
4. `PERFECT_HASH_GROUP_BY` groups on two inputs. It has four `sum_no_overflow` aggregates, three averages, and `count_star()`, producing **four groups**. The aggregate label does not constitute a test of overflow handling.
5. Internal projections decode/encode values around the final `ORDER_BY` on return flag and line status. Ordering and final projection each output **four records**.

The flag encoding nodes are execution representations. They must not be confused with the separate disk-segment compression measurements.

### 5.2. Q6: discount analysis

The plan is:

```text
TABLE_SCAN with date, discount, and quantity filters
    -> PROJECTION(l_extendedprice * l_discount)
    -> UNGROUPED_AGGREGATE(sum_no_overflow)
    -> one result record
```

The scan integrates the 1994 shipment-date interval, discount from 0.05 through 0.07, and quantity below 24. It emits **19,254** qualifying records. Its output projections are discount and extended price, while shipment date and quantity are also required to evaluate filters: **four** logical input attributes, **two** scan output attributes.

The multiplication projection processes 19,254 output records; the ungrouped aggregate produces one scalar result. No `GROUP BY`, sort, or standalone `FILTER` node is present. The validated revenue value is **19,724,874.8840**, using the existing Q6 formula for the discount component. It is not net sales or profit.

### 5.3. Estimates, timings, and unavailable statistics

| Property | Q1 | Q6 |
| --- | ---: | ---: |
| Table records | 1,000,000 | 1,000,000 |
| Static estimated scan output | approximately 200,000 | approximately 200,000 |
| Actual scan output | 985,844 | 19,254 |
| Final report records | 4 | 1 |
| Single analyzed-plan total, ms | 35.4 | 6.1 |
| Original five-run client mean, ms | 36.851 | 8.974 |

The static Q1 estimate understates output; Q6's overstates it. These estimates do not establish that the chosen plan is suboptimal. Instrumented totals are distinct from client means, and operators printed as `(0.00s)` have rounded timings rather than proven zero cost. The plan does not provide original-run physical read bytes, row groups skipped, SIMD counts, or a decomposition of time into vectorization and other mechanisms.

The [ClickHouse runtime evidence](../results/query_plans/20261212T110613_843663Z/clickhouse_runtime.csv) reports one million rows read and all 100 recorded marks selected for both queries, using seven/four referenced columns and 52/26 million logical bytes respectively. [PostgreSQL diagnostics](../results/query_plans/20261212T110613_843663Z/postgresql_runtime.csv) examine one million rows and access 18,448 shared heap blocks for each. These quantities have different measurement boundaries; they are not a cross-engine physical-I/O ranking.

## 6. New offline scaling analysis

### 6.1. What was missing and the calculation method

The existing [plot_results.py](../scripts/plot_results.py) plots means/SD with logarithmic x spacing and a linear latency axis. Existing benchmark statistics calculate dispersion and speedups. The join study has growth ratios for Q3, outside this contribution. None supplies the complete Q1/Q6 interval-exponent/regression analysis requested here.

For consecutive sizes, the new script calculates:

```text
row growth                 = N_end / N_start
latency growth             = T_end / T_start
per-record latency growth  = latency growth / row growth
local empirical exponent   = ln(latency growth) / ln(row growth)
```

It also fits the descriptive relation `log10(T_ms) = a + b*log10(N)` by ordinary least squares with an intercept. The fitted relation is `T_ms = 10^a * N^b`. It reports log-space R², log-space RMSE, fitted points/residuals, and endpoint exponents. A separate `T_ms = intercept + slope*N` regression reports latency-space R²/RMSE. Log-space and latency-space R² use different responses and must not be compared as interchangeable goodness-of-fit scores.

Each fit uses four equally weighted size summaries. Means and medians are fitted separately, and the original/reproduction runs are fitted separately. The twenty retained timings in a series are not treated as twenty independent dataset sizes. RMSE divides residual squared error by four; it is a descriptive residual size, not a regression standard error or confidence interval. No extrapolation or statistical significance result is produced.

### 6.2. Consecutive growth in the original run

Each interval increases records tenfold. Values below are latency ratios followed by local empirical exponents in parentheses, calculated from retained means.

| Query | Engine | 1K to 10K | 10K to 100K | 100K to 1M |
| --- | --- | ---: | ---: | ---: |
| Q1 | DuckDB | 1.340 (0.127) | 5.541 (0.744) | 7.668 (0.885) |
| Q1 | ClickHouse | 1.115 (0.047) | 2.844 (0.454) | 6.597 (0.819) |
| Q1 | PostgreSQL | 5.664 (0.753) | 8.416 (0.925) | 9.974 (0.999) |
| Q6 | DuckDB | 0.970 (-0.013) | 5.052 (0.704) | 5.213 (0.717) |
| Q6 | ClickHouse | 0.940 (-0.027) | 2.283 (0.358) | 3.485 (0.542) |
| Q6 | PostgreSQL | 2.360 (0.373) | 6.916 (0.840) | 8.844 (0.947) |

Source: [scaling_intervals.csv](../results/query_processing_analysis/20261215T221146_213628Z/scaling_intervals.csv), which also retains median-based and reproduction results.

The slightly falling small-size Q6 latencies are retained. They do not establish that processing more records is inherently faster. Fixed costs, measurement variation, cache state, and execution effects can dominate small workloads; their individual contributions are not isolated.

### 6.3. Four-point descriptive fits

Mean-based log-log fits:

| Query | Engine | Original b | Original log R² | Reproduction b | Reproduction log R² |
| --- | --- | ---: | ---: | ---: | ---: |
| Q1 | DuckDB | 0.601 | 0.921 | 0.520 | 0.856 |
| Q1 | ClickHouse | 0.442 | 0.867 | 0.401 | 0.774 |
| Q1 | PostgreSQL | 0.896 | 0.996 | 0.805 | 0.980 |
| Q6 | DuckDB | 0.493 | 0.885 | 0.399 | 0.777 |
| Q6 | ClickHouse | 0.298 | 0.843 | 0.280 | 0.809 |
| Q6 | PostgreSQL | 0.732 | 0.968 | 0.626 | 0.937 |

Sources: [scaling_regressions.csv](../results/query_processing_analysis/20261215T221146_213628Z/scaling_regressions.csv) and [scaling_fitted_points.csv](../results/query_processing_analysis/20261215T221146_213628Z/scaling_fitted_points.csv). All 24 mean/median fits and their RMSE values are retained.

**Interpretation:** these are empirical slopes over a finite range, not complexity classes. A relation with fixed overhead, such as `T = a + c*N`, can have a log-log slope below one even when its size-dependent term is linear. The slopes vary across intervals and runs. A high R² over four means does not establish a model outside the measured range, identify a causal mechanism, or prove that one engine has a superior asymptotic algorithm.

The plots show both axes logarithmically, observed means with sample-SD error bars, descriptive fitted curves, and a dotted `T proportional to N` line anchored at PostgreSQL's 100K mean in the same run. That reference has slope one on log-log axes and represents a proportional comparison, not a measured algorithmic bound.

![Q1 finite-range scaling](../figures/query_processing_analysis/20261215T221146_213628Z/q1_log_log.png)

![Q6 finite-range scaling](../figures/query_processing_analysis/20261215T221146_213628Z/q6_log_log.png)

PDF versions and [figure provenance](../figures/query_processing_analysis/20261215T221146_213628Z/source.txt) are retained beside the PNG files.

## 7. Projection evaluation: existing results and completed evidence join

### 7.1. Accessed attributes and computation

The [recorded projection SQL](../results/projection/20261212T105654_039887Z/metadata.json) defines nested widths:

| Projection | Accessed attributes |
| --- | --- |
| P1 | `l_extendedprice` |
| P2 | P1 plus `l_quantity` |
| P4 | P2 plus `l_discount`, `l_tax` |
| P8 | P4 plus `l_orderkey`, `l_partkey`, `l_suppkey`, `l_linenumber` |
| P16 | P8 plus `l_shipdate`, `l_commitdate`, `l_receiptdate`, `l_returnflag`, `l_linestatus`, `l_shipinstruct`, `l_shipmode`, `l_comment` |

P1-P8 sum numeric attributes. P16 adds year extraction and string lengths. P1/P2/P4 share decimal input types and provide the more controlled width comparison. Sums of identifiers are technical scan probes, not business revenue reports.

The existing benchmark already validates cross-engine results, repeated results, and nested aggregate prefixes. The new script additionally verifies all saved median/min/max/CV values and both saved ratio fields against the raw observations, checks referenced columns against SQL and ClickHouse logs, and joins the million-record evidence without rerunning queries.

### 7.2. Latencies and speedups

Retained million-record means in milliseconds:

| Projection | DuckDB | ClickHouse | PostgreSQL |
| --- | ---: | ---: | ---: |
| P1 | 0.777 | 6.091 | 43.783 |
| P2 | 1.618 | 8.745 | 52.311 |
| P4 | 3.982 | 17.182 | 78.681 |
| P8 | 6.925 | 30.324 | 97.888 |
| P16 | 35.973 | 78.189 | 277.996 |

Speedup is PostgreSQL latency divided by engine latency for the same width and size. Mean and median calculations remain separate:

| Projection | DuckDB mean speedup | DuckDB median speedup | ClickHouse mean speedup | ClickHouse median speedup |
| --- | ---: | ---: | ---: | ---: |
| P1 | 56.344x | 55.056x | 7.188x | 7.337x |
| P2 | 32.322x | 43.539x | 5.982x | 6.375x |
| P4 | 19.757x | 19.924x | 4.579x | 4.572x |
| P8 | 14.136x | 16.217x | 3.228x | 3.246x |
| P16 | 7.728x | 7.627x | 3.555x | 3.568x |

The new [projection_execution.csv](../results/query_processing_analysis/20261215T221146_213628Z/projection_execution.csv) combines these statistics, dispersion, P1-normalized latency, actual column names, and engine-specific diagnostic counters. At P2, DuckDB's mean of 1.618 ms differs from its median of 1.178 ms; sample SD is 0.931 ms and CV 57.54%. The ratio difference is a reason to report variability, not to exclude observations selectively.

P16/P1 mean latency ratios are 46.293x for DuckDB, 12.836x for ClickHouse, and 6.349x for PostgreSQL. Large proportional growth from a small baseline does not imply greater absolute latency. No new projection chart duplicates the existing [projection figures](../figures/projection/20261212T105654_039887Z/source.txt).

### 7.3. Read-volume evidence and limits

Separate single diagnostic executions at one million records report:

| Projection | ClickHouse logical MB | ClickHouse compressed-read MB | PostgreSQL shared heap blocks |
| --- | ---: | ---: | ---: |
| P1 | 8.000 | 5.032 | 18,448 |
| P2 | 16.000 | 7.982 | 18,448 |
| P4 | 32.000 | 13.404 | 18,448 |
| P8 | 64.000 | 23.674 | 18,448 |
| P16 | 154.789 | 47.780 | 18,448 |

MB is decimal. All ClickHouse projections report one million rows read; P1 reports 94.83% less logical volume than P16. PostgreSQL's 18,448 blocks correspond to 151,126,016 bytes of heap-page volume at 8,192 bytes per block, independent of width. These are complementary indicators of column pruning versus heap access, not directly equivalent device-I/O counters.

The original projection plans do not supply a comparable DuckDB byte counter. Those cells remain empty in the new CSV rather than being filled with zero, file size, an estimate, or another experiment's counters. A narrow projected scan establishes relevant attributes, not measured physical bytes.

**Conclusion:** the largest relative columnar advantage occurs for narrow projections in this configuration, consistent with reduced attribute work and selected-column access. Increasing width also changes aggregation work, types, and output width. The experiment does not isolate a causal percentage due solely to pruning, vectorization, SIMD, or compression.

## 8. Application-specific assessment

The relevant application requirements are restated here so this contribution is self-contained. They are qualitative project requirements, not invented stakeholder SLAs or observed query-frequency weights.

| Application need | Assigned workload/evidence | Supported conclusion and limitation |
| --- | --- | --- |
| Correct, repeatable sales summaries (R01/R02). | Q1 validated outputs and aggregate plans. | All engines produce matching tested summaries; DuckDB Q1 compacts/group-aggregates qualifying lineitems into four groups. Floating-point averages use the existing comparator tolerance. |
| Discount analysis for date/quantity/discount conditions (R03). | Q6 SQL, results, scan filter, projection, ungrouped aggregate. | Correct scalar results are verified. The measure is the discount component; it must not be labeled net sales or profit. |
| Assess growth in historical data (R07). | Four-size Q1/Q6 benchmark and separate reproduction; new interval and regression analysis. | Relative latency/scaling is established over 1K-1M lineitems, not production capacity or asymptotic complexity. |
| Efficient analytical attribute access (R08). | Width experiment, accessed columns, and read-volume evidence. | Narrow reports show the greatest relative advantage; wider expressions also increase work. No response-time acceptance threshold is specified. |
| Appropriate physical/execution configuration (R10). | Existing scan plans and parallelism study. | Filtering, aggregate selection, and available parallel work matter. No universal thread optimum or exact SIMD benefit is demonstrated. |

At one million lineitems the original client means are Q1 **36.851 / 55.837 / 388.156 ms** and Q6 **8.974 / 17.446 / 52.418 ms** for DuckDB / ClickHouse / PostgreSQL respectively. These favor the tested DuckDB configuration for the assigned reporting operations and both columnar configurations over the unindexed baseline at that size. At small sizes, fixed overhead and variation matter; PostgreSQL beats ClickHouse for Q6 at 1K/10K. The [methodology audit](benchmark_methodology_audit.md) cautions that the close DuckDB/PostgreSQL 1K Q6 mean ordering changes under medians.

The [join](multi_table_joins.md), [storage](storage_and_execution.md), [write/update](postgresql_update_execution.md), and [sorting-key](clickhouse_sorting_keys.md) studies supply the rest of the application assessment. This contribution does not replace them or synthesize an overall engine score without a defined workload mix. Embedded DuckDB versus HTTP/TCP Docker deployments, numeric representations, memory settings, warm caches, physical layouts, and background work remain confounders.

## 9. Assignment coverage and remaining unsupported claims

The supplied assignment objective is to benchmark technology against application database needs and explain its foundations, with the application using that technology. The original full handout is absent; [plan.md](plan.md) is a team plan rather than an authoritative rubric. A reporting workload is the clarified application scope; no interface implementation follows from these responsibilities.

| Relevant check | Status |
| --- | --- |
| Columnar foundations and actual DuckDB execution explained technically. | Covered here with separate general, implementation, and observed-evidence statements. |
| Q1/Q6 executed in both columnar systems and PostgreSQL. | Verified in raw/summary/metadata and execution artifacts. |
| Existing data generator. | `run_scaling.prepare_source()` uses DuckDB TPC-H `dbgen(sf=0.2)`; retained source has 1,199,969 lineitems. No custom generator is needed. |
| Four dataset sizes. | Verified as 1K/10K/100K/1M lineitems; total multi-table counts differ. Lecturer acceptance of the object-count adaptation remains unverified. |
| Repetitions and warm-up. | Each analyzed configuration has six runs, run one excluded, five retained. Mean/sample-SD summaries are validated against raw files. |
| Projection widths. | All 1/2/4/8/16 widths at all four sizes and three engines are validated. |
| Updates and other project-wide work. | Existing 100-record write tests are documented elsewhere; no changes or duplicate benchmarks are necessary for the assigned analytical scope. |
| Original query/repetition minima and final report/presentation requirements. | Complete rubric and deliverable acceptance remain unverified. The team plan lists report/presentation PDFs; none are supplied here as a final course deliverable. |

No essential new database experiment was identified for the assigned Q1/Q6/scaling/projection explanation. Instruction-level SIMD attribution, exact late materialization, original-run DuckDB row groups skipped, controlled cold-cache I/O, larger-than-memory scaling, and production concurrency remain unsupported. They are explicit limitations, not implicit requirements to add measurements now. If a verified rubric specifically demands one of those measurements, it would require additional evidence rather than relabeling these artifacts.

Bulk-load timing is listed in the team plan but unmeasured; its mandatory status is unverified and it is outside this focused analytical contribution. No universal complexity class, engine ranking, or SLA compliance is claimed.

## 10. Reproduction and validation

Run the new offline analysis from the repository root with the existing Matplotlib dependency installed:

```bash
python scripts/analyze_query_scaling.py
python -m unittest discover -s tests -p test_query_scaling_analysis.py -v
```

The script imports no database clients and makes no database connections. It reads pinned original scaling, reproduction, projection, and plan artifacts; creates timestamped directories; and checks that source file hashes remain unchanged. No SciPy or additional dependency is required.

The retained analysis is [results/query_processing_analysis/20261215T221146_213628Z/](../results/query_processing_analysis/20261215T221146_213628Z/). Its [metadata](../results/query_processing_analysis/20261215T221146_213628Z/metadata.json) records source/implementation SHA-256 values, calculation definitions, the offline analysis environment, output hashes, and limitations. The analysis runtime is not the environment in which historical benchmarks were measured. Source hashes identify the bytes read in this checkout; line-ending conversion in another checkout can change byte hashes without changing parsed observations.

The [validation record](../results/query_processing_analysis/20261215T221146_213628Z/validation.json) reports:

- 108 source configurations, 648 raw observations, 108 warm-ups excluded, and 540 retained timings across original scaling, reproduction, and projection.
- All source means/sample standard deviations checked through the existing validator; 360 additional projection statistic/ratio checks.
- 72 interval identities, 24 separately fitted series, and 96 fitted points, including independent normal-equation slope checks and reconstructed log-RMSE checks.
- 15 joined projection records and two original DuckDB plan records with explicit unavailable fields.
- Unchanged input hashes after execution.

The numerical tests cover known power laws, a linear relation with fixed overhead, undefined constant-response R², non-decade growth, decreasing timings, invalid inputs, and tampered/duplicated projection evidence. Eight tests passed. Both new plots were inspected for readable labels and clipping. Existing benchmark scripts, observations, and evidence collectors are unchanged.
