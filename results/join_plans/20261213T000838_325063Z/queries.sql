-- 1,000 lineitems
SELECT
            l.l_orderkey,
            SUM(
                l.l_extendedprice * (1 - l.l_discount)
            ) AS revenue,
            o.o_orderdate,
            o.o_shippriority
        FROM adb_join_fbc4d72182724b3c_customer c
        JOIN adb_join_fbc4d72182724b3c_orders o
            ON c.c_custkey = o.o_custkey
        JOIN adb_join_fbc4d72182724b3c_lineitem l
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
        FROM adb_join_44f42a0212ee4163_customer c
        JOIN adb_join_44f42a0212ee4163_orders o
            ON c.c_custkey = o.o_custkey
        JOIN adb_join_44f42a0212ee4163_lineitem l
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
        FROM adb_join_c983327e1f5f4727_customer c
        JOIN adb_join_c983327e1f5f4727_orders o
            ON c.c_custkey = o.o_custkey
        JOIN adb_join_c983327e1f5f4727_lineitem l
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
        FROM adb_join_28be0c24155e4db0_customer c
        JOIN adb_join_28be0c24155e4db0_orders o
            ON c.c_custkey = o.o_custkey
        JOIN adb_join_28be0c24155e4db0_lineitem l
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
