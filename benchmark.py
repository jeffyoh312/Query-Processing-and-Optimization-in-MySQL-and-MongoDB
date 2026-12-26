"""Measure how index design and plan choice affect query time in MySQL and MongoDB."""
import argparse
import csv
import json
import os
import platform
import random
import statistics
import time
from datetime import datetime
from pathlib import Path

import mysql.connector
import pymongo

from databases import (DATABASE, INDEXES, STRATEGIES, connect_mongo, connect_mysql,
                       create_mongo_indexes, create_mysql_indexes, drop_mongo_indexes,
                       drop_mysql_indexes, insert_mysql, load_mongo, load_mysql,
                       orders_table, read_dataset, to_documents)
from generate_dataset import ORDER_FIELDS, SEED, SIZES, generate_orders
from plans import mongo_plan, mysql_plan
from queries import QUERIES, comparable, mongo_queries, mysql_queries, typical_customer

RESULTS_DIR = Path(__file__).parent / 'results'
ORDER_SEED = 2026
WRITE_BATCH = 1000
SELECTIVITIES = [0.1, 1, 5, 10, 20, 30, 40, 50, 60, 80, 100]


def timed(action):
    start = time.perf_counter()
    result = action()
    return (time.perf_counter() - start) * 1000, result


def summarise(times):
    return {'runs': len(times),
            'mean_ms': round(statistics.mean(times), 4),
            'stddev_ms': round(statistics.stdev(times), 4) if len(times) > 1 else '',
            'median_ms': round(statistics.median(times), 4),
            'min_ms': round(min(times), 4),
            'max_ms': round(max(times), 4)}


def save_csv(path, rows):
    with path.open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


class Benchmark:
    def __init__(self, args, out):
        self.args = args
        self.out = out
        self.rng = random.Random(ORDER_SEED)
        self.connection = connect_mysql()
        self.cursor = self.connection.cursor()
        self.client = connect_mongo()
        self.db = None
        self.index_costs = []
        self.query_raw = []
        self.query_summary = []
        self.sweep_raw = []
        self.sweep_summary = []
        self.plans = []

    def close(self):
        self.cursor.close()
        self.connection.close()
        self.client.close()

    def run_mysql(self, sql, params):
        self.cursor.execute(sql, params)
        return self.cursor.fetchall()

    def run_mongo(self, collection, pipeline, hint=None):
        options = {'hint': hint} if hint else {}
        return list(self.db[collection].aggregate(pipeline, **options))

    def rounds(self, cases):
        """Yield every case once per round in random order. Round 0 and below are warm-ups."""
        for run in range(1 - self.args.warmups, self.args.repeats + 1):
            order = list(cases)
            self.rng.shuffle(order)
            for case in order:
                yield run, case

    # Preparation and index cost

    def analyze_tables(self):
        """Refresh the statistics used by the MySQL optimizer."""
        tables = ', '.join(['customers', *map(orders_table, STRATEGIES)])
        self.cursor.execute(f'ANALYZE TABLE {tables}')
        self.cursor.fetchall()

    def index_sizes_mb(self, strategy):
        table = orders_table(strategy)
        self.cursor.execute(
            '''SELECT COALESCE(SUM(stat_value * @@innodb_page_size), 0)
               FROM mysql.innodb_index_stats
               WHERE database_name = %s AND table_name = %s
                 AND stat_name = 'size' AND index_name <> 'PRIMARY' ''', (DATABASE, table))
        mysql_size = float(self.cursor.fetchone()[0])
        self.client.admin.command('fsync')
        sizes = self.db.command('collStats', table)['indexSizes']
        mongo_size = sum(size for name, size in sizes.items() if name != '_id_')
        return mysql_size / 1024 ** 2, mongo_size / 1024 ** 2

    def prepare(self, size, customers, orders):
        print(f'\nLoading {size:,} orders into both databases')
        load_mysql(self.cursor, customers, orders)
        self.db = load_mongo(self.client, customers, orders)

        build_times = {}
        for strategy in STRATEGIES:
            mysql_times, mongo_times = [], []
            for attempt in range(self.args.build_repeats if INDEXES[strategy] else 0):
                if attempt:
                    drop_mysql_indexes(self.cursor, strategy)
                    drop_mongo_indexes(self.db, strategy)
                mysql_times.append(timed(lambda: create_mysql_indexes(self.cursor, strategy))[0])
                mongo_times.append(timed(lambda: create_mongo_indexes(self.db, strategy))[0])
            build_times[strategy] = (mysql_times, mongo_times)
        self.analyze_tables()
        index_sizes = {strategy: self.index_sizes_mb(strategy) for strategy in STRATEGIES}
        writes = self.measure_writes(size, len(customers))
        self.analyze_tables()

        for strategy in STRATEGIES:
            for database, times, index_mb in zip(('MySQL', 'MongoDB'), build_times[strategy],
                                                 index_sizes[strategy]):
                insert_times = writes[database, strategy]
                self.index_costs.append({
                    'database': database, 'orders': size, 'strategy': strategy,
                    'index_count': len(INDEXES[strategy]),
                    'index_size_mb': round(index_mb, 3),
                    'mean_build_ms': round(statistics.mean(times), 2) if times else 0,
                    'insert_batch': WRITE_BATCH,
                    'mean_insert_ms': round(statistics.mean(insert_times), 3),
                    'stddev_insert_ms': (round(statistics.stdev(insert_times), 3)
                                         if len(insert_times) > 1 else '')})

    def measure_writes(self, size, customer_count):
        """Time the insertion of 1,000 new orders, removing them again after each run."""
        rows = generate_orders(WRITE_BATCH, customer_count, random.Random(SEED), size + 1)
        documents = to_documents(rows, ORDER_FIELDS)
        cases = [(database, strategy) for database in ('MySQL', 'MongoDB')
                 for strategy in STRATEGIES]
        times = {case: [] for case in cases}
        for run, (database, strategy) in self.rounds(cases):
            table = orders_table(strategy)
            if database == 'MySQL':
                elapsed, _ = timed(lambda: insert_mysql(self.cursor, table, ORDER_FIELDS, rows))
                self.cursor.execute(f'DELETE FROM {table} WHERE order_id > %s', (size,))
                removed = self.cursor.rowcount
            else:
                elapsed, _ = timed(lambda: self.db[table].insert_many(documents))
                removed = self.db[table].delete_many({'_id': {'$gt': size}}).deleted_count
            if removed != WRITE_BATCH:
                raise RuntimeError(f'{database} {table}: expected {WRITE_BATCH} new orders, '
                                   f'found {removed}')
            if run > 0:
                times[database, strategy].append(elapsed)
        return times

    # Experiment 1: index strategies

    def measure_queries(self, size, orders):
        print(f'Experiment 1: index strategies with {size:,} orders')
        customer_id = typical_customer(orders)
        sql = {s: mysql_queries(orders_table(s), customer_id) for s in STRATEGIES}
        pipelines = mongo_queries(customer_id)
        cases = [(database, query, strategy) for database in ('MySQL', 'MongoDB')
                 for query in QUERIES for strategy in STRATEGIES]
        times = {case: [] for case in cases}
        expected = {}

        for run, case in self.rounds(cases):
            database, query, strategy = case
            if database == 'MySQL':
                elapsed, rows = timed(lambda: self.run_mysql(*sql[strategy][query]))
            else:
                elapsed, rows = timed(lambda: self.run_mongo(orders_table(strategy),
                                                             pipelines[query]))
            # Every strategy in both databases must return the same answer.
            result = comparable(query, rows)
            if expected.setdefault(query, result) != result:
                raise RuntimeError(f'{database} {query} {strategy}: result does not match')
            if run > 0:
                times[case].append(elapsed)
                self.query_raw.append({'database': database, 'orders': size, 'query': query,
                                       'strategy': strategy, 'run': run,
                                       'time_ms': round(elapsed, 4)})

        for case in cases:
            database, query, strategy = case
            if database == 'MySQL':
                plan = mysql_plan(self.cursor, *sql[strategy][query])
            else:
                plan = mongo_plan(self.db, orders_table(strategy), pipelines[query])
            baseline = statistics.mean(times[database, query, 'none'])
            summary = summarise(times[case])
            self.query_summary.append({
                'database': database, 'orders': size, 'query': query, 'strategy': strategy,
                **summary,
                'speedup_vs_no_index': round(baseline / statistics.mean(times[case]), 2),
                'rows_returned': len(expected[query]), 'rows_examined': plan['examined'],
                'index_used': plan['index_used'], 'index_only': plan['index_only']})
            self.plans.append({'experiment': 'index strategies', 'database': database,
                               'orders': size, 'query': query, 'strategy': strategy,
                               'plan': plan['plan']})

    # Experiment 2: optimizer plan choice

    def measure_plan_choice(self, size, orders):
        """Compare the plan each optimizer picks with a forced scan and a forced index."""
        print(f'Experiment 2: optimizer plan choice with {size:,} orders')
        table = orders_table('single')
        totals = sorted(order[6] for order in orders)
        hints = {'full scan': 'USE INDEX ()', 'index': 'FORCE INDEX (idx_total)',
                 'optimizer': ''}
        mongo_hints = {'full scan': {'$natural': 1}, 'index': 'idx_total', 'optimizer': None}
        limits = {s: totals[max(round(len(totals) * s / 100), 1) - 1] for s in SELECTIVITIES}

        def sql(plan, limit):
            return (f'SELECT COUNT(*), SUM(quantity) FROM {table} {hints[plan]} '
                    f'WHERE total_cents <= %s', (limit,))

        def pipeline(limit):
            return [{'$match': {'total_cents': {'$lte': limit}}},
                    {'$group': {'_id': None, 'orders': {'$sum': 1},
                                'items': {'$sum': '$quantity'}}},
                    {'$project': {'_id': 0}}]

        cases = [(database, selectivity, plan) for database in ('MySQL', 'MongoDB')
                 for selectivity in SELECTIVITIES for plan in hints]
        times = {case: [] for case in cases}
        expected = {}
        for run, case in self.rounds(cases):
            database, selectivity, plan = case
            limit = limits[selectivity]
            if database == 'MySQL':
                elapsed, rows = timed(lambda: self.run_mysql(*sql(plan, limit)))
                result = tuple(int(value) for value in rows[0])
            else:
                # Make MongoDB choose a plan again instead of reusing a cached one.
                self.db.command('planCacheClear', table)
                elapsed, rows = timed(lambda: self.run_mongo(table, pipeline(limit),
                                                             mongo_hints[plan]))
                result = tuple(rows[0].values())
            if expected.setdefault(selectivity, result) != result:
                raise RuntimeError(f'{database} {selectivity}% {plan}: result does not match')
            if run > 0:
                times[case].append(elapsed)
                self.sweep_raw.append({'database': database, 'orders': size,
                                       'selectivity_percent': selectivity, 'plan': plan,
                                       'run': run, 'time_ms': round(elapsed, 4)})

        for database in ('MySQL', 'MongoDB'):
            for selectivity in SELECTIVITIES:
                limit = limits[selectivity]
                if database == 'MySQL':
                    chosen = mysql_plan(self.cursor, *sql('optimizer', limit))
                else:
                    chosen = mongo_plan(self.db, table, pipeline(limit))
                means = {p: statistics.mean(times[database, selectivity, p]) for p in hints}
                best = min(('full scan', 'index'), key=means.get)
                picked = 'full scan' if chosen['index_used'] == 'full scan' else 'index'
                self.sweep_summary.append({
                    'database': database, 'orders': size, 'selectivity_percent': selectivity,
                    'rows_matched': expected[selectivity][0],
                    'full_scan_ms': round(means['full scan'], 4),
                    'index_ms': round(means['index'], 4),
                    'optimizer_ms': round(means['optimizer'], 4),
                    'optimizer_choice': picked, 'fastest_plan': best,
                    'chose_fastest': picked == best,
                    'slowdown_vs_fastest': round(means[picked] / means[best], 2)})
                self.plans.append({'experiment': 'plan choice', 'database': database,
                                   'orders': size, 'selectivity_percent': selectivity,
                                   'plan': chosen['plan']})

    # Output

    def settings(self):
        self.cursor.execute('SELECT VERSION(), @@innodb_buffer_pool_size, '
                            '@@innodb_flush_log_at_trx_commit, @@sync_binlog, @@log_bin')
        version, buffer_pool, flush, sync_binlog, log_bin = self.cursor.fetchone()
        status = self.client.admin.command('serverStatus')
        return {
            'dataset_sizes': self.args.sizes, 'dataset_seed': SEED, 'order_seed': ORDER_SEED,
            'measured_runs': self.args.repeats, 'warmup_runs': self.args.warmups,
            'index_build_runs': self.args.build_repeats,
            'indexes': INDEXES, 'selectivity_percent': SELECTIVITIES,
            'mysql_version': version, 'mysql_buffer_pool_mb': buffer_pool // 1024 ** 2,
            'mysql_innodb_flush_log_at_trx_commit': flush, 'mysql_sync_binlog': sync_binlog,
            'mysql_log_bin': log_bin,
            'mongodb_version': status['version'],
            'mongodb_cache_mb':
                status['wiredTiger']['cache']['maximum bytes configured'] // 1024 ** 2,
            'mysql_connector_version': mysql.connector.__version__,
            'pymongo_version': pymongo.version, 'python_version': platform.python_version(),
            'os': platform.platform(), 'processor': platform.processor(),
            'logical_cpu_count': os.cpu_count(), 'timer': 'time.perf_counter',
        }

    def run(self):
        for size in self.args.sizes:
            customers, orders = read_dataset(size)
            self.prepare(size, customers, orders)
            self.measure_queries(size, orders)
            if size == max(self.args.sizes):
                self.measure_plan_choice(size, orders)

        self.out.mkdir(parents=True)
        save_csv(self.out / 'query_raw.csv', self.query_raw)
        save_csv(self.out / 'query_summary.csv', self.query_summary)
        save_csv(self.out / 'plan_choice_raw.csv', self.sweep_raw)
        save_csv(self.out / 'plan_choice_summary.csv', self.sweep_summary)
        save_csv(self.out / 'index_costs.csv', self.index_costs)
        (self.out / 'execution_plans.json').write_text(
            json.dumps(self.plans, indent=2, default=str), encoding='utf-8')
        (self.out / 'experiment_settings.json').write_text(
            json.dumps(self.settings(), indent=2), encoding='utf-8')
        print(f'\nFinished. Results saved to {self.out}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sizes', nargs='+', type=int, default=SIZES)
    parser.add_argument('--repeats', type=int, default=20, help='measured runs per test case')
    parser.add_argument('--warmups', type=int, default=3, help='unmeasured runs per test case')
    parser.add_argument('--build-repeats', type=int, default=3, help='index builds to average')
    parser.add_argument('--quick', action='store_true',
                        help='check the setup with 1,000 orders and 2 runs')
    args = parser.parse_args()
    if args.quick:
        args.sizes, args.repeats, args.warmups, args.build_repeats = [1000], 2, 1, 1
    if min(*args.sizes, args.repeats, args.build_repeats) < 1 or args.warmups < 0:
        parser.error('sizes, repeats and build repeats must be at least 1')
    args.sizes.sort()

    benchmark = Benchmark(args, RESULTS_DIR / datetime.now().strftime('%Y%m%d_%H%M%S'))
    try:
        benchmark.run()
    finally:
        benchmark.close()


if __name__ == '__main__':
    main()
