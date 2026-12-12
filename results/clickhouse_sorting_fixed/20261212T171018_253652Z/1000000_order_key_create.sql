CREATE TABLE benchmark.adb_sort_1c00ba48dfe2419e98cf700f73e8a4ae_order_key
(
    `l_orderkey` Int64,
    `l_partkey` Int64,
    `l_suppkey` Int64,
    `l_linenumber` Int64,
    `l_quantity` Decimal(15, 2),
    `l_extendedprice` Decimal(15, 2),
    `l_discount` Decimal(15, 2),
    `l_tax` Decimal(15, 2),
    `l_returnflag` String,
    `l_linestatus` String,
    `l_shipdate` Date,
    `l_commitdate` Date,
    `l_receiptdate` Date,
    `l_shipinstruct` String,
    `l_shipmode` String,
    `l_comment` String
)
ENGINE = MergeTree
ORDER BY (l_orderkey, l_linenumber)
SETTINGS index_granularity = 8192, index_granularity_bytes = 0;
