# Multi-Table Analytical Joins

## 1. Motivation

The original analytical benchmark evaluates two single-table
TPC-H-derived queries, Q1 and Q6. These workloads demonstrate
the performance of filtering, projection and aggregation, but
do not evaluate joins between related tables.

Columnar storage can reduce the amount of data accessed during
analytical queries. However, multi-table query performance also
depends on join algorithms, join ordering, predicate pushdown,
cardinality estimation, intermediate results and memory usage.

This supplementary experiment evaluates an adapted TPC-H Q3
workload across DuckDB, ClickHouse and PostgreSQL using three
related tables: customer, orders and lineitem.

The original analytical and write benchmark results remain
unchanged.

## 2. Research questions

- How does multi-table analytical query latency change as
  the dataset grows?
- Do the columnar systems retain their performance advantages
  when the workload includes relational joins?
- Which physical execution strategies are observed in each
  database system?
- How do filtering, join orientation and cardinality estimation
  relate to the execution of the query?
- Are the observed performance rankings consistent when using
  mean and median latency?

## 3. Technical foundations

### Hash joins

An equijoin can be implemented using a hash join.

The build phase constructs a hash table from one input relation
using the join attributes as hash keys. The probe phase processes
the other input relation and searches the hash table for matching
keys.

For an in-memory hash join, the expected processing cost is
approximately linear in the input cardinalities, assuming
effective hashing and excluding potentially large join outputs.

The build-side cardinality and projected row width influence
memory requirements. Building on a smaller input is often
beneficial, although physical execution costs also depend on
data representation, filtering, parallelism and implementation
details.

### Join ordering and predicate pushdown

Inner joins can generally be reordered without changing their
logical result. Different join orders may produce substantially
different intermediate cardinalities.

Predicate pushdown evaluates applicable filters before later
operators, reducing the number of records that participate in
joins and aggregations.

Logical join ordering and physical build/probe orientation are
distinct optimizer decisions.

### Cardinality estimation

Query optimizers estimate the number of records produced by
operators to compare alternative execution plans.

Estimation errors may affect join ordering, algorithm selection
and memory requirements. An estimation error does not, by itself,
demonstrate that the selected execution plan is suboptimal.

### Columnar execution

Column-oriented systems can access only the attributes required
for filtering, joining and aggregation.

Columnar storage does not eliminate the cost of constructing
hash tables or processing intermediate results. Join performance
therefore depends on more than the underlying storage layout.

## 4. Dataset construction

The experiment reuses the canonical TPC-H dataset generated
at scale factor 0.2 in data/tpch_scaling.duckdb.

The original deterministic lineitem prefixes are preserved:

- 1,000 records.
- 10,000 records.
- 100,000 records.
- 1,000,000 records.

For each prefix, the orders relation contains exactly the orders
referenced by the selected lineitems. The customer relation
contains exactly the customers referenced by those orders.

The construction preserves the relationships:

    customer.c_custkey = orders.o_custkey
    orders.o_orderkey = lineitem.l_orderkey

All 33 attributes of the three source relations are retained.

### Relation cardinalities

| Lineitems | Customers | Orders | Total records |
|---:|---:|---:|---:|
| 1,000 | 252 | 255 | 1,507 |
| 10,000 | 2,371 | 2,516 | 14,887 |
| 100,000 | 13,705 | 24,896 | 138,601 |
| 1,000,000 | 19,996 | 249,987 | 1,269,983 |

Dataset size refers to the number of lineitems, not the combined
number of records across all participating relations.

The subsets are deterministic nested prefixes, not independent
random samples. Orders at prefix boundaries may be represented
by only a subset of their original lineitems.

Consequently, the workload is derived from TPC-H but is not
an official or audited TPC-H benchmark.

## 5. Query definition

The adapted Q3 workload identifies the highest-revenue orders
for customers in the BUILDING market segment, subject to order
and shipment date predicates.

The logical SQL query is:

```sql
SELECT
    l.l_orderkey,
    SUM(
        l.l_extendedprice * (1 - l.l_discount)
    ) AS revenue,
    o.o_orderdate,
    o.o_shippriority
FROM customer AS c
JOIN orders AS o
    ON c.c_custkey = o.o_custkey
JOIN lineitem AS l
    ON o.o_orderkey = l.l_orderkey
WHERE c.c_mktsegment = 'BUILDING'
    AND o.o_orderdate < DATE '1995-03-15'
    AND l.l_shipdate > DATE '1995-03-15'
GROUP BY
    l.l_orderkey,
    o.o_orderdate,
    o.o_shippriority
ORDER BY
    revenue DESC,
    o.o_orderdate,
    l.l_orderkey
LIMIT 10;
```

The additional order-key tie-breaker ensures deterministic
ordering when revenue and order date are equal.

The query references ten distinct attributes across the three
relations and combines filtering, two equijoins, decimal
arithmetic, grouped aggregation, ordering and a result limit.

Revenue is calculated over the selected lineitem subset.
For partially represented boundary orders, this may differ
from revenue calculated over the complete canonical order.

## 6. Experimental methodology

### Database implementations

| Database | Version | Physical organization |
|---|---|---|
| DuckDB | 1.4.4 | Disk-backed sorted CTAS tables |
| ClickHouse | 25.8.33.6 | MergeTree tables |
| PostgreSQL | 17.12 | Heap tables without indexes |

DuckDB runs as an embedded database accessed through Python.
ClickHouse and PostgreSQL run in Docker and are accessed
through their respective client libraries.

ClickHouse uses the following sorting keys:

- customer: c_custkey.
- orders: o_orderkey.
- lineitem: (l_orderkey, l_linenumber).

The configured index_granularity is 8192. Adaptive granularity
and background part merges remain possible.

The PostgreSQL baseline deliberately uses unindexed heap
tables, consistent with the original analytical benchmark.

### Execution settings

| Setting | Value |
|---|---|
| DuckDB threads | 1 |
| DuckDB memory limit | 1 GB |
| ClickHouse max_threads | 1 |
| ClickHouse use_query_cache | 0 |
| ClickHouse use_uncompressed_cache | 0 |
| PostgreSQL parallel query workers | 0 |
| PostgreSQL JIT | Off |
| Psycopg automatic preparation | Disabled |

These settings reduce differences in query parallelism but
do not guarantee identical actual thread usage or equivalent
memory budgets.

### Timing protocol

Each database executes the query six times at each scale.
The first execution is discarded as warm-up.

The database execution order is rotated across repetitions.

Python perf_counter measures client wall time, including
query execution and result retrieval.

Loading, validation, cleanup and execution-plan instrumentation
are excluded from the timed interval.

The experiment contains:

- 4 dataset sizes.
- 3 database systems.
- 12 configurations.
- 72 timed executions.
- 12 warm-up executions.
- 60 measured executions.

All five measured repetitions per configuration are retained.

### Isolation

Experimental tables are constructed separately from the original
benchmark tables.

Unique scratch table names prevent naming collisions.
Temporary DuckDB databases and server-side scratch tables
are removed after the experiments.

The original benchmark tables are not modified.

## 7. Correctness validation

The canonical source was checked for duplicate logical keys
and orphaned relationships before constructing the subsets.

For each scale, the unfiltered three-table join produces
exactly one output record per selected lineitem.

The complete ordered SHA-256 digest of every experimental
relation is compared with the corresponding canonical digest.

All twelve relation-and-scale combinations are validated
across the three database systems.

The four lineitem digests also match the original analytical
benchmark metadata.

Query outputs are compared against canonical DuckDB reference
results using exact decimal revenue equality, order keys,
order dates, shipping priorities and deterministic ordering.

The 1,000-lineitem subset produces two result rows.
Each larger subset produces ten result rows.

All 72 timed query executions pass result validation.

The diagnostic experiment independently reconstructs the
relations and verifies their digests and query outputs against
the primary benchmark evidence.

Independent checks additionally verify the saved measurements,
statistical calculations, engine execution order and cleanup.

## 8. Performance results

Mean client wall time and sample standard deviation, in
milliseconds, calculated from five measured repetitions:

| Lineitems | DuckDB mean | DuckDB SD | ClickHouse mean | ClickHouse SD | PostgreSQL mean | PostgreSQL SD |
|---:|---:|---:|---:|---:|---:|---:|
| 1,000 | 0.802 | 0.110 | 3.465 | 0.139 | 0.698 | 0.179 |
| 10,000 | 0.841 | 0.060 | 3.226 | 0.559 | 1.336 | 0.042 |
| 100,000 | 1.291 | 0.062 | 6.655 | 0.435 | 6.871 | 0.512 |
| 1,000,000 | 5.325 | 0.237 | 38.185 | 0.680 | 72.379 | 3.554 |

![Q3 latency scaling](../figures/joins/20261213T000000_780600Z/q3_scaling.png)

PostgreSQL has the lowest observed mean latency at 1,000
lineitems. DuckDB has the lowest observed mean latency at
all three larger scales.

ClickHouse is slower than PostgreSQL at the two smallest
scales, approximately comparable at 100,000 lineitems, and
faster at one million lineitems.

The small difference between ClickHouse and PostgreSQL at
100,000 lineitems should not be interpreted as a statistically
established performance advantage.

### Relative performance

Speedup is defined as baseline latency divided by evaluated
engine latency. Values above one favor the evaluated engine.

| Lineitems | DuckDB vs PostgreSQL | ClickHouse vs PostgreSQL | DuckDB vs ClickHouse |
|---:|---:|---:|---:|
| 1,000 | 0.87x | 0.20x | 4.32x |
| 10,000 | 1.59x | 0.41x | 3.84x |
| 100,000 | 5.32x | 1.03x | 5.16x |
| 1,000,000 | 13.59x | 1.90x | 7.17x |

![Q3 relative performance](../figures/joins/20261213T000000_780600Z/q3_speedups.png)

At one million lineitems, DuckDB reduces mean elapsed time
by 92.64% relative to PostgreSQL. ClickHouse reduces it
by 47.24%.

### Scaling behavior

Increasing the number of lineitems from 1,000 to 1,000,000
produces the following latency growth factors:

| Database | Mean latency growth | Median latency growth |
|---|---:|---:|
| DuckDB | 6.638x | 6.127x |
| ClickHouse | 11.021x | 11.189x |
| PostgreSQL | 103.666x | 111.413x |

These observations demonstrate different scaling behavior
over the tested range.

They do not establish asymptotic complexity classes.
Fixed execution overhead, caching, changing relation
cardinalities and physical execution strategies contribute
to the observed latency growth.

## 9. Statistical robustness

The statistical analysis independently recomputes descriptive
statistics from the raw timing observations.

The saved statistics include the mean, median, sample standard
deviation, minimum, maximum, quartiles, interquartile range
and coefficient of variation.

The coefficient of variation is defined as:

    CV (%) = 100 * sample standard deviation / mean

A threshold of 20% is used as an exploratory variability flag,
not as a statistical significance criterion.

| Lineitems | Mean ranking | Median ranking | Maximum CV |
|---:|---|---|---:|
| 1,000 | PostgreSQL > DuckDB > ClickHouse | Same | 25.70% |
| 10,000 | DuckDB > PostgreSQL > ClickHouse | Same | 17.31% |
| 100,000 | DuckDB > ClickHouse > PostgreSQL | Same | 7.45% |
| 1,000,000 | DuckDB > ClickHouse > PostgreSQL | Same | 4.91% |

Rankings are ordered from lowest to highest latency.

All four mean-based rankings agree with their median-based
counterparts.

Only one of twelve configurations exceeds the exploratory
20% CV threshold: PostgreSQL at 1,000 lineitems.

At one million lineitems, the median speedups relative to
PostgreSQL are 13.74x for DuckDB and 1.87x for ClickHouse,
consistent with the mean-based findings.

![Individual Q3 measurements](../figures/joins/20261213T000000_780600Z/q3_distributions.png)

![Q3 measurement variability](../figures/joins/20261213T000000_780600Z/q3_variability.png)

No additional outlier exclusions are applied.

Five measured repetitions provide descriptive evidence but
are insufficient for strong statistical significance claims.

## 10. Logical query cardinalities

The diagnostic experiment independently calculates the
cardinalities of filtered relations and logical join outputs.

| Lineitems | Filtered customers | Filtered orders | Filtered lineitems | Customer-orders join | Final join | Order groups |
|---:|---:|---:|---:|---:|---:|---:|
| 1,000 | 43 | 126 | 535 | 23 | 8 | 2 |
| 10,000 | 461 | 1,206 | 5,451 | 252 | 47 | 21 |
| 100,000 | 2,748 | 12,005 | 54,037 | 2,364 | 506 | 196 |
| 1,000,000 | 4,081 | 121,234 | 539,727 | 24,771 | 5,157 | 1,925 |

The final join selectivity relative to the lineitem relation
is 0.800%, 0.470%, 0.506% and 0.5157%, respectively.

At one million lineitems, the three filtered relations
contain 4,081 customers, 121,234 orders and 539,727 lineitems.

Combining the customer and order predicates produces 24,771
qualifying orders. Joining these orders with the filtered
lineitems produces 5,157 records.

Aggregation reduces these records to 1,925 order groups.
The query returns the ten highest-ranked groups.

![Logical Q3 cardinalities](../figures/joins/20261213T000000_780600Z/q3_cardinalities.png)

These are logical cardinalities, not a claim that every
database materializes each intermediate relation.

## 11. Physical execution evidence

The execution-plan collector reconstructs the validated
experimental relations separately from the primary benchmark.

It captures 24 plan files across the four dataset sizes,
together with runtime counters, logical cardinalities,
relation integrity evidence and physical layout information.

The diagnostic execution times are not included in the
primary latency summaries.

### PostgreSQL

All four captured PostgreSQL plans contain:

- Three sequential scans.
- Two hash joins.
- Aggregation.
- Ordering and a result limit.

The absence of indexes in the analytical baseline means
that sequential scans are expected for the participating
relations.

| Lineitems | Shared hits | Shared reads | Total shared buffer events | Diagnostic execution (ms) |
|---:|---:|---:|---:|---:|
| 1,000 | 32 | 0 | 32 | 0.200 |
| 10,000 | 384 | 0 | 384 | 2.065 |
| 100,000 | 2,688 | 0 | 2,688 | 12.671 |
| 1,000,000 | 5,400 | 18,088 | 23,488 | 93.197 |

The million-lineitem diagnostic reports substantially more
shared buffer activity than the smaller configurations.

No temporary block reads or writes are reported in these
four executions.

The root-level buffer counters include descendant activity.
Summing counters across all plan nodes would therefore
double-count some activity.

Shared reads do not necessarily correspond to physical
storage reads because the operating system may cache data.

The text and JSON EXPLAIN ANALYZE plans are collected using
separate executions.

### ClickHouse

ClickHouse execution evidence includes EXPLAIN PLAN,
EXPLAIN PIPELINE and a separately tagged query-log execution.

| Lineitems | Rows read | Logical read bytes | Selected marks | Diagnostic duration (ms) |
|---:|---:|---:|---:|---:|
| 1,000 | 1,507 | 36,903 | 3/3 | 3 |
| 10,000 | 14,887 | 364,571 | 3/3 | 2 |
| 100,000 | 138,601 | 3,390,736 | 15/15 | 5 |
| 1,000,000 | 1,269,983 | 30,999,600 | 131/131 | 44 |

The reported read-row counts equal the combined cardinality
of the three relations at every scale.

All reported searchable marks are selected. Thus, the
natural-key sorting configurations do not provide observable
sparse-index granule elimination for this workload.

This does not mean that predicate filtering is absent.
Filters still reduce the records participating in subsequent
join and aggregation operations.

The query references ten distinct attributes rather than
all 33 stored attributes.

At one million lineitems, the query log reports:

- 30,999,600 logical read bytes.
- 14,105,376 compressed read bytes.
- 56,783,552 bytes of reported memory usage.
- Two peak execution threads.
- No query-result cache usage.

The read counters cover all participating relations and
must not be interpreted as lineitem-only measurements.

The reported memory usage is an engine-specific counter,
not a directly comparable cross-engine peak-memory metric.

The observed peak thread count also demonstrates that
max_threads=1 does not necessarily constrain every execution
activity to a single thread.

All twelve relation-and-scale combinations retain unchanged
active-part layouts between the diagnostic snapshots.

This establishes layout stability during the observed
diagnostic intervals, not equivalence to the physical
layouts of the earlier primary benchmark.

### DuckDB

DuckDB execution evidence is retained as textual
EXPLAIN and EXPLAIN ANALYZE output for each dataset size.

The plans provide evidence of column projection, filtering,
hash joins, aggregation and result ordering.

The execution profiles are used to inspect the physical
operators and their output cardinalities.

Operator output cardinality must not be interpreted as the
number of physical records read from storage.

The embedded execution model also avoids the client/server
transport used by the other two systems.

## 12. Physical join orientation

The million-lineitem execution plans reveal a common logical
join sequence but different physical hash-table build sides.

All three systems first combine customers with orders and
then join the resulting records with lineitems.

However, DuckDB and PostgreSQL build their first hash table
from filtered customers and their second hash table from
the customer-orders intermediate result.

ClickHouse instead uses filtered orders and filtered
lineitems as the respective build-side inputs.

The ClickHouse EXPLAIN PIPELINE output contains two
FillingRightJoinSide operators, confirming the right-side
build orientation observed in the physical plan.

The following table associates the observed build sides
with independently calculated logical cardinalities.

| Database | First build input | Logical rows | Second build input | Logical rows |
|---|---|---:|---|---:|
| DuckDB | Filtered customers | 4,081 | Customer-orders result | 24,771 |
| ClickHouse | Filtered orders | 121,234 | Filtered lineitems | 539,727 |
| PostgreSQL | Filtered customers | 4,081 | Customer-orders result | 24,771 |

![Physical join orientation](../figures/joins/20261213T000000_780600Z/q3_join_orientation.png)

The logical input associated with the first ClickHouse
build side contains approximately 29.71 times as many
rows as the corresponding DuckDB and PostgreSQL input.

For the second build side, the corresponding ratio is
approximately 21.79.

These ratios describe logical input cardinalities.
They do not measure actual hash-table entry counts,
allocated memory or physical scan volume.

Hash-table memory consumption also depends on key width,
payload representation, duplicate keys, implementation
details and allocation strategies.

### DuckDB execution details

The million-lineitem DuckDB profile contains two HASH_JOIN
operators, HASH_GROUP_BY and TOP_N.

The customer scan produces 4,081 rows, the orders scan
produces 121,215 rows and the lineitem scan produces
539,618 rows.

The latter two values are slightly below the independently
calculated predicate-only cardinalities of 121,234 and
539,727.

These differences are consistent with additional execution
or optimizer-level filtering, but the precise mechanism
has not been isolated by this experiment.

The two hash joins produce 24,771 and 5,157 rows,
respectively. Hash aggregation produces 1,925 groups,
and TOP_N returns ten rows.

### PostgreSQL execution details

The million-lineitem textual PostgreSQL execution plan
reports two single-batch hash tables.

The first contains 4,081 input rows and reports 192 kB
of memory usage.

The second contains 24,771 input rows and reports 1,418 kB
of memory usage.

The three smaller scales use hash-based aggregation,
whereas the million-lineitem plan uses GroupAggregate
with an additional sorting operation.

At the largest scale, the sort preceding GroupAggregate
uses quicksort with 434 kB of reported memory usage.

The final top-N heapsort uses 26 kB.

No temporary block reads or writes are observed in the
captured PostgreSQL diagnostic executions.

### ClickHouse execution details

The smaller-scale ClickHouse plans report HashJoin.
At one million lineitems, both joins are represented
as ConcurrentHashJoin.

All three relation predicates are applied through PREWHERE
in the million-lineitem plan.

The natural-key sorting configurations do not eliminate
searchable granules for these predicates.

The larger logical build-side inputs provide a plausible
contributing explanation for the observed performance
difference between ClickHouse and DuckDB.

However, the experiment does not independently control
join orientation, hash-table implementation, transport
overhead or other execution characteristics.

Consequently, the observed latency difference cannot be
causally attributed to join orientation alone.

## 13. Cardinality estimation

PostgreSQL exposes estimated and actual operator
cardinalities through EXPLAIN ANALYZE.

For the two hash joins and aggregation operator, estimation
accuracy is evaluated using:

    estimation ratio = estimated rows / actual rows

A ratio of one indicates an exact estimate.
Values above one indicate overestimation, and values below
one indicate underestimation.

All relevant operators execute with one loop in the
captured plans.

| Lineitems | First join estimate / actual | Second join estimate / actual | Aggregation estimate / actual |
|---:|---:|---:|---:|
| 1,000 | 0.9565 | 5.7500 | 23.0000 |
| 10,000 | 0.9325 | 10.8511 | 24.2857 |
| 100,000 | 1.0173 | 10.3814 | 26.8010 |
| 1,000,000 | 0.9928 | 10.3200 | 27.6468 |

![PostgreSQL cardinality estimation](../figures/joins/20261213T000000_780600Z/q3_estimation_errors.png)

The first hash join is estimated accurately at every
tested scale.

The second join is consistently overestimated, with
ratios ranging from 5.75 to approximately 10.85.

The aggregation output is overestimated by factors
ranging from 23.00 to approximately 27.65.

At one million lineitems:

| Operator | Estimated rows | Actual rows |
|---|---:|---:|
| First hash join | 24,593 | 24,771 |
| Second hash join | 53,220 | 5,157 |
| Aggregation | 53,220 | 1,925 |

The individual relation scan estimates are comparatively
accurate at this scale.

The substantial estimation error therefore emerges
primarily at the second join and subsequent aggregation.

Correlation between order dates and shipment dates is
one plausible contributing explanation because these
predicates involve related records across two relations.

However, the precise source of the estimation error has
not been experimentally isolated.

Cardinality estimates influence optimizer cost calculations,
join ordering, algorithm selection and aggregation strategy.

The observed estimation errors illustrate an important
challenge in optimizing multi-relation analytical queries.

They do not establish that the selected PostgreSQL plan
is suboptimal or that correcting the estimates would
necessarily improve its execution time.

The final sort and limit operators are excluded from this
estimation comparison because early termination can make
their observed output cardinalities misleading.

## 14. Experimental limitations

### Workload coverage

The experiment evaluates one adapted three-relation
analytical query derived from TPC-H Q3.

It does not establish general performance rankings for
arbitrary joins, join graphs, data distributions or
analytical workloads.

The results should be interpreted together with the
original Q1 and Q6 benchmarks, storage measurements,
projection experiments and physical-design analyses.

### Dataset construction

The scale parameter denotes the number of lineitems,
not the combined number of records across all relations.

The orders and customers relations grow according to
the relationships present in each selected lineitem prefix.

The resulting subsets are referentially consistent but
may contain partially represented boundary orders.

The experiment is not an official TPC-H benchmark.

### Deployment differences

DuckDB is embedded in the Python process, whereas
ClickHouse and PostgreSQL run in Docker.

Client wall time includes different transport,
serialization and execution overheads.

These differences are particularly relevant for
sub-millisecond and low-millisecond workloads.

The memory budgets and internal execution resources
of the systems are not strictly equivalent.

### Physical design

PostgreSQL uses unindexed heap tables in this experiment.

Alternative PostgreSQL indexing strategies, clustering,
materialized views or configuration tuning could change
the observed results.

ClickHouse uses natural-key sorting rather than a
workload-specific sorting configuration.

The experiment does not exhaustively tune any engine.

### Parallelism and caching

The separate [parallel execution investigation](parallel_execution.md)
extends adapted Q3 with four nominal parallelism configurations
at 100,000 and 1,000,000 lineitems. Those measurements are
supplementary and do not replace the controlled join benchmark
reported here.

The configured execution settings limit query parallelism
but do not guarantee identical actual thread usage.

The million-lineitem ClickHouse diagnostic reports two
peak execution threads despite max_threads being set to one.

The first timed repetition is discarded as warm-up.

Operating-system caches and engine-level caches are not
fully cleared between measured repetitions.

The experiment therefore does not represent a controlled
cold-cache comparison.

### Statistical limitations

Five measured repetitions are retained per configuration.

The descriptive statistics quantify observed variability
but do not establish statistical significance.

The exploratory coefficient-of-variation threshold is
not an inferential statistical test.

Small latency differences should be interpreted cautiously.

### Diagnostic limitations

Execution plans are captured in a separate experiment
using independently reconstructed relations.

Instrumentation overhead and cache state can differ
from the primary timing experiment.

The diagnostic execution times must not replace the
repeated client wall-time measurements.

ClickHouse logical read bytes, compressed read bytes,
PostgreSQL buffer counters and DuckDB operator output
cardinalities measure different quantities.

They cannot be treated as directly equivalent physical
storage traffic measurements.

### Causal interpretation

The experiment observes differences in physical join
orientation and cardinality estimation.

It does not independently manipulate these factors.

Their individual causal contributions to execution
latency therefore remain unquantified.

## 15. Reproducibility

The multi-table join experiment is implemented using
four separate scripts.

| Script | Purpose |
|---|---|
| scripts/benchmark_joins.py | Construct, validate and benchmark the three-relation datasets |
| scripts/capture_join_plans.py | Capture execution plans, runtime counters and logical cardinalities |
| scripts/analyze_join_statistics.py | Independently analyze the saved repeated timing measurements |
| scripts/plot_joins.py | Generate figures from the validated experimental evidence |

The scripts use the existing canonical DuckDB dataset
and the original benchmark database connections.

The canonical source must contain the customer, orders
and lineitem relations together with the four original
lineitem scaling tables.

The original scaling metadata is required to verify
the lineitem digests.

### Retained evidence

The primary repeated benchmark is stored in:

    results/joins/20261213T000000_780600Z/

The separate diagnostic experiment is stored in:

    results/join_plans/20261213T000838_325063Z/

The descriptive statistical analysis is stored in:

    results/join_statistics/20261213T003245_337866Z/

The generated figures are stored in:

    figures/joins/20261213T000000_780600Z/

The primary benchmark contains raw measurements,
summary statistics, relation digests, cardinalities,
schemas, validated query outputs and query definitions.

The diagnostic evidence additionally contains execution
plans, PostgreSQL operator statistics, ClickHouse query-log
counters and active-part layout snapshots.

The statistical evidence contains descriptive statistics,
scaling growth factors, pairwise comparisons and
ranking robustness summaries.

Seven figures are retained in both PNG and PDF formats.

The figure provenance file records the SHA-256 digests
of the source evidence used to generate them.

### Running the primary benchmark

After preparing the canonical dataset and starting the
database services using the repository setup instructions:

    python scripts/benchmark_joins.py --rows 1000 10000 100000 1000000

This creates a new timestamped result directory.

### Capturing execution plans

    python scripts/capture_join_plans.py --rows 1000 10000 100000 1000000

The diagnostic script uses the retained primary benchmark
as its explicit correctness reference.

It reconstructs the relations, verifies their integrity
and captures diagnostic evidence independently.

### Recomputing descriptive statistics

    python scripts/analyze_join_statistics.py

The statistical analysis uses the retained primary
benchmark as its explicit input.

Independent recomputation produced byte-identical copies
of all four statistical CSV files.

The analysis script creates a new timestamped output
directory without modifying the primary measurements.

### Regenerating figures

    python scripts/plot_joins.py \
        --source results/joins/20261213T000000_780600Z \
        --statistics results/join_statistics/20261213T003245_337866Z \
        --plans results/join_plans/20261213T000838_325063Z

The plotting script verifies source provenance and
evidence coverage before generating the figures.

### Reference selection

The diagnostic and statistical scripts intentionally use
explicit retained reference paths rather than selecting
the most recent result directory automatically.

To analyze a newly generated primary benchmark instead,
the corresponding reference constants must be updated
consistently and the new evidence validated.

This prevents unrelated experimental runs from being
silently combined.

All experimental scripts preserve the original benchmark
tables and use separate experimental relations.

## 16. Conclusions

The multi-table experiment extends the original analytical
comparison from single-relation scans and aggregations to
a workload involving two joins across three relations.

All three database systems produce identical validated
query outputs at every tested scale.

DuckDB achieves the lowest observed mean and median
latencies at the three largest scales.

At one million lineitems, DuckDB achieves an approximately
13.59-fold mean speedup relative to the unindexed
PostgreSQL baseline.

ClickHouse achieves an approximately 1.90-fold mean
speedup relative to PostgreSQL at the same scale.

The mean and median performance rankings agree at all
four scales.

The execution-plan evidence demonstrates that the
physical execution strategies differ despite the common
logical SQL workload.

DuckDB and PostgreSQL build hash tables from smaller
logical inputs than ClickHouse in the observed
million-lineitem plans.

ClickHouse applies predicate pushdown but does not
eliminate searchable granules using the natural-key
sorting configurations for this workload.

PostgreSQL estimates the first join accurately but
substantially overestimates the second join and
aggregation cardinalities.

Together, these findings demonstrate that analytical
performance depends on more than row-oriented versus
column-oriented physical storage.

Column projection, predicate evaluation, hash-table
construction, intermediate cardinalities, aggregation
strategies, optimizer estimates and deployment overhead
all contribute to the observed behavior.

The experiment supports the suitability of columnar
systems for the tested analytical workload while also
demonstrating that different columnar implementations
can exhibit substantially different performance.

The results are specific to the tested data, query,
physical designs, database versions and local
execution environment.

They should not be interpreted as universal rankings
or as an official TPC-H performance comparison.
