"""Capture current benchmark configuration without modifying benchmark tables."""
import json
import os
import platform
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from contextlib import ExitStack
import importlib.metadata
import duckdb
import psycopg
import clickhouse_connect

ROOT = Path(__file__).resolve().parents[1]
TABLE = 'scale_lineitem_1000000'

def command(*args):
    try:
        return {'status': 'ok', 'output': subprocess.check_output(args, text=True, stderr=subprocess.STDOUT, timeout=30).strip()}
    except (OSError, subprocess.SubprocessError) as exc:
        return {'status': 'unavailable', 'error': str(exc)}

def main():
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S_%fZ')
    evidence = {'status': 'complete', 'timestamp_utc': stamp, 'scope': 'Live configuration snapshot, not historical proof. Session controls explicitly applied for analytical audit; no benchmark timings.', 'host': {'platform': platform.platform(), 'python': platform.python_version(), 'logical_cpus': os.cpu_count(), 'packages': {p: importlib.metadata.version(p) for p in ('duckdb','psycopg','clickhouse-connect','matplotlib')}, 'hardware': command('sysctl','hw.model','hw.physicalcpu','hw.logicalcpu','hw.memsize','machdep.cpu.brand_string'), 'os': command('sw_vers'), 'docker': command('docker','info','--format','Architecture={{.Architecture}} CPUs={{.NCPU}} MemoryBytes={{.MemTotal}}'), 'container_limits': command('docker','inspect','--format','{{.Name}} Memory={{.HostConfig.Memory}} NanoCPUs={{.HostConfig.NanoCpus}} CPUQuota={{.HostConfig.CpuQuota}} CPUPeriod={{.HostConfig.CpuPeriod}} CPUSet={{.HostConfig.CpusetCpus}}','adb-postgres','adb-clickhouse')}}
    with ExitStack() as stack:
        d = stack.enter_context(duckdb.connect(str(ROOT/'data/tpch_scaling.duckdb'), read_only=True))
        d.execute('SET threads=1')
        d.execute("SET memory_limit='1GB'")
        def dq(q):
            c=d.execute(q); return [dict(zip([x[0] for x in c.description],r)) for r in c.fetchall()]
        evidence['duckdb']={'version': duckdb.__version__, 'settings': dq("SELECT name,value FROM duckdb_settings() WHERE name IN ('access_mode','checkpoint_threshold','default_block_size','force_compression','memory_limit','preserve_insertion_order','threads','wal_autocheckpoint') ORDER BY name"), 'schema': dq(f'DESCRIBE {TABLE}'), 'indexes': dq(f"SELECT index_name FROM duckdb_indexes() WHERE table_name='{TABLE}'")}
        p=stack.enter_context(psycopg.connect(host=os.getenv('PGHOST','localhost'),port=int(os.getenv('PGPORT','5433')),dbname=os.getenv('PGDATABASE','benchmark'),user=os.getenv('PGUSER','benchmark'),password=os.getenv('PGPASSWORD','benchmark_local'),autocommit=True,prepare_threshold=None,connect_timeout=10))
        p.execute('SET default_transaction_read_only=on'); p.execute('SET max_parallel_workers_per_gather=0'); p.execute('SET jit=off')
        def pq(q):
            c=p.execute(q); return [dict(zip([x.name for x in c.description],r)) for r in c.fetchall()]
        evidence['postgresql']={'version': p.execute('SELECT version()').fetchone()[0], 'settings': pq("SELECT name,setting,unit,source FROM pg_settings WHERE name IN ('autovacuum','block_size','checkpoint_timeout','default_transaction_isolation','default_transaction_read_only','effective_cache_size','effective_io_concurrency','fsync','full_page_writes','jit','maintenance_work_mem','max_parallel_workers','max_parallel_workers_per_gather','max_wal_size','max_worker_processes','random_page_cost','seq_page_cost','shared_buffers','synchronous_commit','wal_compression','wal_level','work_mem') ORDER BY name"), 'schema': pq(f"SELECT column_name,data_type,numeric_precision,numeric_scale,is_nullable FROM information_schema.columns WHERE table_schema='public' AND table_name='{TABLE}' ORDER BY ordinal_position"), 'indexes': pq(f"SELECT indexname,indexdef FROM pg_indexes WHERE schemaname='public' AND tablename='{TABLE}'"), 'table_properties': pq(f"SELECT relname,relpersistence,relkind,reloptions,pg_relation_size(oid) AS heap_bytes,pg_total_relation_size(oid) AS total_bytes FROM pg_class WHERE oid='public.{TABLE}'::regclass")}
        ch=clickhouse_connect.get_client(host=os.getenv('CLICKHOUSE_HOST','localhost'),port=8123,username=os.getenv('CLICKHOUSE_USER','benchmark'),password=os.getenv('CLICKHOUSE_PASSWORD','benchmark_local'),database='benchmark')
        stack.callback(ch.close)
        def cq(q):
            r=ch.query(q,settings={'max_threads':1,'use_query_cache':0}); return [dict(zip(r.column_names,row)) for row in r.result_rows]
        evidence['clickhouse']={'version':ch.query('SELECT version()').result_rows[0][0], 'settings':cq("SELECT name,value,changed FROM system.settings WHERE name IN ('async_insert','insert_quorum','max_block_size','max_bytes_before_external_group_by','max_bytes_before_external_sort','max_insert_block_size','max_insert_threads','max_memory_usage','max_threads','mutations_sync','use_query_cache','use_uncompressed_cache','wait_for_async_insert') ORDER BY name"), 'mergetree_defaults':cq("SELECT name,value FROM system.merge_tree_settings WHERE name IN ('enable_mixed_granularity_parts','fsync_after_insert','fsync_part_directory','index_granularity','index_granularity_bytes','min_bytes_for_wide_part','min_rows_for_wide_part') ORDER BY name"), 'table_definition':ch.query(f'SHOW CREATE TABLE {TABLE}').result_rows[0][0], 'schema':cq(f"SELECT name,type,compression_codec FROM system.columns WHERE database=currentDatabase() AND table='{TABLE}' ORDER BY position"), 'active_parts':cq(f"SELECT name,part_type,rows,marks,bytes_on_disk FROM system.parts WHERE database=currentDatabase() AND table='{TABLE}' AND active ORDER BY name"), 'active_merges':cq("SELECT table,elapsed,progress,num_parts FROM system.merges WHERE database=currentDatabase()"), 'unfinished_mutations':cq("SELECT table,mutation_id,parts_to_do FROM system.mutations WHERE database=currentDatabase() AND is_done=0")}
    for engine in ('duckdb','postgresql','clickhouse'):
        if len(evidence[engine]['schema']) != 16:
            raise RuntimeError(f'{engine}: unexpected schema width')
    if sum(r['rows'] for r in evidence['clickhouse']['active_parts']) != 1000000:
        raise RuntimeError('Unexpected active part row count')
    out=ROOT/'results/methodology_audit'/f'configuration_{stamp}'
    out.mkdir(parents=True,exist_ok=False)
    (out/'configuration.json').write_text(json.dumps(evidence,indent=2,default=str)+'\n')
    print(json.dumps(evidence,indent=2,default=str))
    print('CONFIGURATION AUDIT COMPLETE:',out.relative_to(ROOT))

if __name__=='__main__':
    main()
