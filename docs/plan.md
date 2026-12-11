# Implementation plan

## Scope

Technology: columnar storage for analytical queries. Tools: DuckDB and ClickHouse. Baseline: PostgreSQL. Application: sales/order analytics using TPC-H data.

## Work packages

1. Run the DuckDB starter and understand columnar storage, compression and vectorized execution.
2. Freeze engine versions and prepare local ClickHouse and PostgreSQL services.
3. Generate one canonical TPC-H dataset and export it once, recording checksums. Load identical records into each engine and compare row counts.
4. Agree on data scales. The brief suggests 1K, 10K, 100K and 1M objects; TPC-H uses scale factors and multiple related tables. Document fact-table row counts and total row counts; agree on an adaptation with the lecturer rather than presenting scale factors as exact row counts. The starter scale factor 0.01 is only a smoke test.
5. Choose a documented subset of standard queries (start with Q1 and Q6; add a join query). Validate matching results and decimal precision.
6. Add a held-out batch insert and a completed update workload. Reset data before every repetition; include asynchronous completion time where applicable.
7. Collect raw repetitions, means, dispersion, load times and storage sizes. Record client overhead and warm-cache policy; disable result caching where available.
8. Create charts and write findings without assuming either columnar engine must win every workload.

## Suggested division

Two members study DuckDB; two study ClickHouse. Share PostgreSQL, methodology and output validation. Confirm assignments together.

## Deliverables

Reproducible scripts, raw results, figures, written report PDF and 45-minute presentation PDF. Allocate roughly 15 minutes each to foundations, tools and common assessment.

## Administrative check

The supplied brief mixes academic year 2026–27 with an old submission date. Confirm the current deadline with the lecturer.
