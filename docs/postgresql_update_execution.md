# PostgreSQL update execution and index trade-offs

## 1. Motivation

The original write benchmark demonstrated that a composite
B-tree index substantially improves targeted PostgreSQL
updates at larger dataset sizes.

This supplementary experiment investigates the execution
mechanisms responsible for that improvement. Its objective
is to explain the observed performance rather than introduce
another independent latency benchmark.

The investigation addresses four questions:

- How does indexing change the update execution plan?
- How does buffer activity scale with table size?
- What additional WAL activity accompanies indexed updates?
- What storage overhead does the composite index introduce?

## 2. Experimental methodology

The experiment uses the existing validated TPC-H lineitem
subsets containing 1,000, 10,000, 100,000, and 1,000,000
records.

For each dataset size, two PostgreSQL configurations are
examined:

- A heap table without a secondary index.
- A heap table with a composite B-tree index on
  (l_orderkey, l_linenumber).

Both configurations update the comments of the first
100 records ordered by the composite key, matching the
selection strategy of the original write benchmark.

Each diagnostic execution uses a fresh scratch table.
The indexed configuration additionally constructs the
B-tree before execution. Table preparation, index creation,
statistics collection, and result validation are separate
from the reported execution time.

Execution plans are captured using EXPLAIN ANALYZE with
buffer and WAL instrumentation. PostgreSQL parallel query
execution and JIT compilation are disabled. Sequential,
index, and bitmap scan mechanisms remain enabled.

The optimizer therefore chooses the observed access paths
without explicitly disabling competing scan mechanisms.

All eight executions successfully validated the affected
records and total table counts. Subsequent cleanup checks
confirmed that no diagnostic scratch tables remained and
that the original benchmark tables retained their expected
row counts and contained no benchmark update markers.

## 3. Execution-plan comparison

### Unindexed configuration

All four dataset sizes produced the following plan:

    ModifyTable
      Seq Scan

The sequential scan examines the heap and evaluates the
update predicate against its tuples.

At one million records, 100 tuples satisfy the predicate
and 999,900 tuples are removed by the filter.

The amount of examined data therefore increases with
table size even though the number of updated records
remains fixed.

### Indexed configuration

All four dataset sizes produced the following plan:

    ModifyTable
      Bitmap Heap Scan
        BitmapOr
          Bitmap Index Scan
          ...
          Bitmap Index Scan

The complete indexed plan contains 100 Bitmap Index Scan
nodes, one for each composite-key condition, combined
through a BitmapOr node.

The bitmap identifies candidate tuple locations, which
are subsequently accessed through the Bitmap Heap Scan.

The composite B-tree supports efficient identification
of the target records without requiring a sequential
scan of the entire heap.

Although the indexed plan contains more execution nodes,
it performs substantially less buffer activity at larger
dataset sizes.

Plan node count alone is therefore not a reliable measure
of execution cost.

## 4. Diagnostic execution time

| Rows | Unindexed (ms) | Indexed (ms) | Speedup |
| ---: | ---: | ---: | ---: |
| 1,000 | 0.482 | 1.661 | 0.29x |
| 10,000 | 3.234 | 0.492 | 6.57x |
| 100,000 | 30.538 | 0.435 | 70.20x |
| 1,000,000 | 304.323 | 0.482 | 631.38x |

![Diagnostic execution scaling](../figures/postgresql_update_plans/20261212T160545_148492Z/update_execution_scaling.png)

The unindexed execution time increases substantially
with table size. Indexed execution remains approximately
constant between 10,000 and 1,000,000 records in these
diagnostic observations.

At 1,000 records, the indexed execution is slower.
For a small table, the additional work associated with
the bitmap access path and index maintenance can outweigh
the benefit of avoiding a full sequential scan.

This result does not establish a universal crossover
point because the experiment contains only four dataset
sizes and one diagnostic execution per configuration.

### Relationship to the original benchmark

The original repeated client-side write benchmark reported
approximately 317.79 ms for unindexed PostgreSQL and
2.22 ms for indexed PostgreSQL at one million records.

This corresponds to an approximately 143-fold improvement.

The supplementary diagnostic experiment reports a larger
execution-time ratio of approximately 631-fold.

These measurements must not be treated as interchangeable.
The original benchmark measures acknowledged client-side
completion over five measured repetitions, whereas the
diagnostic experiment reports a single instrumented
server-side execution time.

The original repeated benchmark remains the principal
source of update latency results. The diagnostic experiment
provides complementary evidence explaining its scaling
behavior.

## 5. Buffer activity

| Rows | Unindexed hits + reads | Indexed hits + reads |
| ---: | ---: | ---: |
| 1,000 | 333 | 711 |
| 10,000 | 493 | 711 |
| 100,000 | 2,157 | 911 |
| 1,000,000 | 18,733 | 911 |

![Update buffer activity](../figures/postgresql_update_plans/20261212T160545_148492Z/update_buffer_accesses.png)

At one million records, the indexed configuration
reports 95.14% fewer shared buffer hits plus reads.

This supports the execution-plan explanation: the index
reduces the work needed to locate a small set of target
records in a large heap.

At the two smallest dataset sizes, however, the indexed
configuration reports more buffer activity than the
unindexed configuration.

These counters represent buffer access events, including
potential repeated accesses to the same page. They do
not represent unique pages or physical disk reads.

The reported counters are taken from the root execution
node rather than summed across the plan tree, avoiding
double counting of inclusive parent and child statistics.

## 6. WAL generation and update maintenance

PostgreSQL uses multiversion concurrency control (MVCC).
An UPDATE creates a new tuple version rather than simply
overwriting the existing logical record in place.

Depending on available heap page space and indexed-column
changes, PostgreSQL may perform a heap-only tuple (HOT)
update. When HOT is not possible, additional index entries
may be required even if the indexed attribute values
themselves remain unchanged.

The observed WAL measurements are identical across all
four dataset sizes within each configuration:

| Measurement | Unindexed | Indexed |
| --- | ---: | ---: |
| WAL records | 200 | 307 |
| WAL bytes | 23,567 | 34,847 |
| Full-page images | 0 | 0 |

![WAL overhead](../figures/postgresql_update_plans/20261212T160545_148492Z/update_wal_overhead.png)

The indexed configuration generates approximately 53.50%
more WAL records and 47.86% more WAL bytes.

This is consistent with additional index maintenance
during the observed updates.

The fixed number of updated records also helps explain
why the observed WAL volume remains constant as the
table grows.

However, HOT update counts were not collected. The
experiment therefore cannot establish the exact
contribution of HOT and non-HOT updates to the observed
WAL differences.

WAL counters describe the instrumented statement and
do not represent all transaction activity or a direct
measurement of physical storage writes.

The absence of full-page images in these executions
must not be interpreted as full-page writes being disabled.

## 7. Index storage overhead

| Rows | Composite B-tree size (MiB) |
| ---: | ---: |
| 1,000 | 0.047 |
| 10,000 | 0.320 |
| 100,000 | 3.031 |
| 1,000,000 | 30.094 |

![Index storage overhead](../figures/postgresql_update_plans/20261212T160545_148492Z/update_index_storage.png)

The additional index occupies approximately 30.09 MiB
before the update in the one-million-record configuration.

The index therefore introduces a physical storage cost
in exchange for improved access to highly selective
update targets.

Index construction is excluded from the update execution
measurement, but index maintenance during the statement
is included.

The measurements describe the fresh diagnostic tables
and should not be interpreted as the long-term storage
requirements of an actively updated database.

## 8. Implications for columnar databases

This experiment strengthens the interpretation of the
comparison between PostgreSQL, DuckDB, and ClickHouse.

The original analytical PostgreSQL baseline is an
unindexed row-oriented heap. Its analytical performance
should not be interpreted as representative of every
possible PostgreSQL physical design.

Similarly, the indexed update configuration demonstrates
that an appropriate access path can be more important
than storage orientation for highly selective operations.

PostgreSQL combines heap storage, MVCC, and secondary
indexes. DuckDB combines column-oriented storage with
analytical execution and transactional update mechanisms.
ClickHouse MergeTree organizes data into sorted parts
and uses a different update mechanism for the ALTER
TABLE UPDATE statements evaluated in this project.

These mechanisms have different implications for
record lookup, update maintenance, storage, and
durability.

The comparison consequently supports a workload-specific
assessment rather than a universal ranking of row-oriented
and column-oriented database systems.

## 9. Limitations

- Only one instrumented execution is captured per
  configuration.
- EXPLAIN ANALYZE introduces instrumentation overhead.
- Server execution time is not equivalent to client-side
  acknowledged completion time.
- Commit latency is not separately measured.
- Preparation and validation can warm database caches.
- The number of updated records remains fixed at 100.
  Update selectivity therefore decreases from 10% at
  1,000 rows to 0.01% at one million rows.
- The selected records are clustered by composite key.
  Randomly distributed update targets may behave differently.
- HOT update counts are not collected.
- WAL and buffer counters are not physical disk I/O
  measurements.
- The experiment does not establish equivalent durability
  guarantees across the three database systems.

The findings are descriptive and apply to the observed
PostgreSQL 17.12 configurations.

## 10. Reproducibility

After preparing the validated datasets and starting the
database services, run:

    python scripts/capture_postgresql_update_plans.py

For a preliminary smoke test:

    python scripts/capture_postgresql_update_plans.py --rows 1000

To reproduce the figures associated with the saved full
experiment:

    python scripts/plot_postgresql_update_plans.py --source results/postgresql_update_plans/20261212T160545_148492Z

The complete experiment is retained in
[the execution-plan evidence directory](../results/postgresql_update_plans/20261212T160545_148492Z/).

The original repeated write benchmark remains unchanged.

## 11. Technical references

- [PostgreSQL 17: Using EXPLAIN](https://www.postgresql.org/docs/17/using-explain.html)
- [PostgreSQL 17: Combining Multiple Indexes](https://www.postgresql.org/docs/17/indexes-bitmap-scans.html)
- [PostgreSQL 17: Multicolumn Indexes](https://www.postgresql.org/docs/17/indexes-multicolumn.html)
- [PostgreSQL 17: Heap-Only Tuples](https://www.postgresql.org/docs/17/storage-hot.html)
- [PostgreSQL 17: Write-Ahead Logging](https://www.postgresql.org/docs/17/wal-intro.html)
