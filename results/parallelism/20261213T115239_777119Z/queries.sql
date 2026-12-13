-- 100,000 lineitems / Q1
SELECT l_returnflag, l_linestatus,
               sum(l_quantity) AS sum_qty,
               sum(l_extendedprice) AS sum_base_price,
               sum(l_extendedprice * (1 - l_discount)) AS sum_disc_price,
               sum(l_extendedprice * (1 - l_discount) * (1 + l_tax)) AS sum_charge,
               avg(l_quantity) AS avg_qty,
               avg(l_extendedprice) AS avg_price,
               avg(l_discount) AS avg_disc,
               count(*) AS count_order
        FROM adb_join_ef0c9812a5d5457a_lineitem
        WHERE l_shipdate <= DATE '1998-09-02'
        GROUP BY l_returnflag, l_linestatus
        ORDER BY l_returnflag, l_linestatus;

-- 100,000 lineitems / Q6
SELECT sum(l_extendedprice * l_discount) AS revenue
        FROM adb_join_ef0c9812a5d5457a_lineitem
        WHERE l_shipdate >= DATE '1994-01-01'
          AND l_shipdate < DATE '1995-01-01'
          AND l_discount BETWEEN 0.05 AND 0.07
          AND l_quantity < 24;

-- 100,000 lineitems / Q3
SELECT
            l.l_orderkey,
            SUM(
                l.l_extendedprice * (1 - l.l_discount)
            ) AS revenue,
            o.o_orderdate,
            o.o_shippriority
        FROM adb_join_ef0c9812a5d5457a_customer c
        JOIN adb_join_ef0c9812a5d5457a_orders o
            ON c.c_custkey = o.o_custkey
        JOIN adb_join_ef0c9812a5d5457a_lineitem l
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

-- 1,000,000 lineitems / Q1
SELECT l_returnflag, l_linestatus,
               sum(l_quantity) AS sum_qty,
               sum(l_extendedprice) AS sum_base_price,
               sum(l_extendedprice * (1 - l_discount)) AS sum_disc_price,
               sum(l_extendedprice * (1 - l_discount) * (1 + l_tax)) AS sum_charge,
               avg(l_quantity) AS avg_qty,
               avg(l_extendedprice) AS avg_price,
               avg(l_discount) AS avg_disc,
               count(*) AS count_order
        FROM adb_join_9fcb5925db6e4dc4_lineitem
        WHERE l_shipdate <= DATE '1998-09-02'
        GROUP BY l_returnflag, l_linestatus
        ORDER BY l_returnflag, l_linestatus;

-- 1,000,000 lineitems / Q6
SELECT sum(l_extendedprice * l_discount) AS revenue
        FROM adb_join_9fcb5925db6e4dc4_lineitem
        WHERE l_shipdate >= DATE '1994-01-01'
          AND l_shipdate < DATE '1995-01-01'
          AND l_discount BETWEEN 0.05 AND 0.07
          AND l_quantity < 24;

-- 1,000,000 lineitems / Q3
SELECT
            l.l_orderkey,
            SUM(
                l.l_extendedprice * (1 - l.l_discount)
            ) AS revenue,
            o.o_orderdate,
            o.o_shippriority
        FROM adb_join_9fcb5925db6e4dc4_customer c
        JOIN adb_join_9fcb5925db6e4dc4_orders o
            ON c.c_custkey = o.o_custkey
        JOIN adb_join_9fcb5925db6e4dc4_lineitem l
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
