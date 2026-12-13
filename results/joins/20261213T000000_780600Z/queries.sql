-- 1,000 lineitems
SELECT
            l.l_orderkey,
            SUM(
                l.l_extendedprice * (1 - l.l_discount)
            ) AS revenue,
            o.o_orderdate,
            o.o_shippriority
        FROM adb_join_72259320ed1e480b_customer c
        JOIN adb_join_72259320ed1e480b_orders o
            ON c.c_custkey = o.o_custkey
        JOIN adb_join_72259320ed1e480b_lineitem l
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

-- 10,000 lineitems
SELECT
            l.l_orderkey,
            SUM(
                l.l_extendedprice * (1 - l.l_discount)
            ) AS revenue,
            o.o_orderdate,
            o.o_shippriority
        FROM adb_join_633e73017fca43b7_customer c
        JOIN adb_join_633e73017fca43b7_orders o
            ON c.c_custkey = o.o_custkey
        JOIN adb_join_633e73017fca43b7_lineitem l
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

-- 100,000 lineitems
SELECT
            l.l_orderkey,
            SUM(
                l.l_extendedprice * (1 - l.l_discount)
            ) AS revenue,
            o.o_orderdate,
            o.o_shippriority
        FROM adb_join_0b21860f63ec475c_customer c
        JOIN adb_join_0b21860f63ec475c_orders o
            ON c.c_custkey = o.o_custkey
        JOIN adb_join_0b21860f63ec475c_lineitem l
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

-- 1,000,000 lineitems
SELECT
            l.l_orderkey,
            SUM(
                l.l_extendedprice * (1 - l.l_discount)
            ) AS revenue,
            o.o_orderdate,
            o.o_shippriority
        FROM adb_join_4137a43cff4a4c40_customer c
        JOIN adb_join_4137a43cff4a4c40_orders o
            ON c.c_custkey = o.o_custkey
        JOIN adb_join_4137a43cff4a4c40_lineitem l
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
