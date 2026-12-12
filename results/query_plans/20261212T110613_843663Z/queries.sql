-- Q1
SELECT l_returnflag, l_linestatus,
               sum(l_quantity) AS sum_qty,
               sum(l_extendedprice) AS sum_base_price,
               sum(l_extendedprice * (1 - l_discount)) AS sum_disc_price,
               sum(l_extendedprice * (1 - l_discount) * (1 + l_tax)) AS sum_charge,
               avg(l_quantity) AS avg_qty,
               avg(l_extendedprice) AS avg_price,
               avg(l_discount) AS avg_disc,
               count(*) AS count_order
        FROM scale_lineitem_1000000
        WHERE l_shipdate <= DATE '1998-09-02'
        GROUP BY l_returnflag, l_linestatus
        ORDER BY l_returnflag, l_linestatus;

-- Q6
SELECT sum(l_extendedprice * l_discount) AS revenue
        FROM scale_lineitem_1000000
        WHERE l_shipdate >= DATE '1994-01-01'
          AND l_shipdate < DATE '1995-01-01'
          AND l_discount BETWEEN 0.05 AND 0.07
          AND l_quantity < 24;

-- P1
SELECT SUM(l_extendedprice) AS a0 FROM scale_lineitem_1000000;

-- P2
SELECT SUM(l_extendedprice) AS a0, SUM(l_quantity) AS a1 FROM scale_lineitem_1000000;

-- P4
SELECT SUM(l_extendedprice) AS a0, SUM(l_quantity) AS a1, SUM(l_discount) AS a2, SUM(l_tax) AS a3 FROM scale_lineitem_1000000;

-- P8
SELECT SUM(l_extendedprice) AS a0, SUM(l_quantity) AS a1, SUM(l_discount) AS a2, SUM(l_tax) AS a3, SUM(l_orderkey) AS a4, SUM(l_partkey) AS a5, SUM(l_suppkey) AS a6, SUM(l_linenumber) AS a7 FROM scale_lineitem_1000000;

-- P16
SELECT SUM(l_extendedprice) AS a0, SUM(l_quantity) AS a1, SUM(l_discount) AS a2, SUM(l_tax) AS a3, SUM(l_orderkey) AS a4, SUM(l_partkey) AS a5, SUM(l_suppkey) AS a6, SUM(l_linenumber) AS a7, SUM(EXTRACT(YEAR FROM l_shipdate)) AS a8, SUM(EXTRACT(YEAR FROM l_commitdate)) AS a9, SUM(EXTRACT(YEAR FROM l_receiptdate)) AS a10, SUM(LENGTH(l_returnflag)) AS a11, SUM(LENGTH(l_linestatus)) AS a12, SUM(LENGTH(l_shipinstruct)) AS a13, SUM(LENGTH(l_shipmode)) AS a14, SUM(LENGTH(l_comment)) AS a15 FROM scale_lineitem_1000000;

-- F_KEY
SELECT COUNT(*) AS matching_rows, SUM(l_extendedprice) AS revenue FROM scale_lineitem_1000000 WHERE l_orderkey <= 10052;

-- F_DATE
SELECT COUNT(*) AS matching_rows, SUM(l_extendedprice) AS revenue FROM scale_lineitem_1000000 WHERE l_shipdate <= DATE '1992-03-17';
