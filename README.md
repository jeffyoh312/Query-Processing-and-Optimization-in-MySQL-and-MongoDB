# Query Processing and Optimization in MySQL and MongoDB

## 1. About the Project

This project measures how index design and optimizer plan choice affect query performance in MySQL and MongoDB. The same synthetic online store data is loaded into both databases, and the same four queries are run with three index strategies:

| Strategy | Description |
| --- | --- |
| No index | Only the primary key. Every query has to scan the full table or collection. |
| Single-column indexes | One index on each of the five columns used by the queries. This is the common approach. |
| Compound indexes | One index designed for each query. Equality columns come first, then the sort column, then the range column. This is the proposed approach. |

There are two experiments and one supporting check:

1. **Index strategies:** query time for each strategy with 1,000, 10,000, 100,000 and 500,000 orders, together with the storage and insertion cost of the indexes.
2. **Optimizer plan choice:** whether each optimizer picks the faster plan as a filter matches more rows. MySQL estimates the cost of each plan, while MongoDB tries candidate plans for a short period and keeps the best one.
3. **Integrity and access control:** whether both databases reject invalid orders and block changes from a read-only user.

## 2. Repository Structure

| File | Description |
| --- | --- |
| `generate_dataset.py` | Creates the customers and orders data |
| `databases.py` | Connections, schemas, index strategies and data loading |
| `queries.py` | The four queries in SQL and as MongoDB pipelines |
| `plans.py` | Reads the execution plan chosen by each optimizer |
| `benchmark.py` | Runs both experiments and saves the results |
| `integrity_access_check.py` | Runs the integrity and access control checks |
| `plot_results.py` | Draws the figures |
| `dataset/` | Generated data, one folder per dataset size |
| `results/` | Results used in the report |
| `screenshots/` | Captures of the scripts, result tables and execution plans |

## 3. Software

| Software | Version tested |
| --- | --- |
| Python | 3.11.9 |
| MySQL | 8.0.44 |
| MongoDB Community | 9.0.9 |

The Python packages are listed in `requirements.txt`:

```bash
python -m pip install -r requirements.txt
```

## 4. Reproducing the Experiments

1. Start both servers on their standard ports. We kept the default settings apart from the memory cache, which was set to 1 GB on each side so that neither database had an advantage:

   ```bash
   mysqld --innodb-buffer-pool-size=1G
   mongod --dbpath <data folder> --wiredTigerCacheSizeGB 1
   ```

2. Try a short run on the smallest dataset first. It asks for the MySQL password unless `MYSQL_PASSWORD` is set.

   ```bash
   python benchmark.py --quick
   ```

   ![Quick benchmark run](screenshots/01_benchmark_quick_run.png)

3. Run the full experiment, then draw the figures:

   ```bash
   python benchmark.py
   python plot_results.py
   ```

4. Run the integrity and access control checks:

   ```bash
   python integrity_access_check.py
   ```

The dataset is already included. `python generate_dataset.py` creates the same files again because the random seed is fixed.

The connection can be changed with the environment variables `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD` and `MONGO_URI`. The benchmark creates its own database called `query_optimization_benchmark` and replaces it on each run. The checks use a temporary database and user, which are removed at the end.

## 5. Dataset

Each dataset has one customer for every ten orders. Orders are dated from January 2023 to December 2025. The values are deliberately uneven, as they would be in a real store: most orders are delivered, sales rise in November and December, some customers order much more often than others, and prices depend on the category.

| Table | Fields |
| --- | --- |
| `customers` | `customer_id`, `name`, `email`, `city`, `segment` |
| `orders` | `order_id`, `customer_id`, `order_date`, `status`, `category`, `quantity`, `total_cents` |

Money is stored in cents to avoid rounding errors. All names and emails are made up.

## 6. Queries

| Query | Purpose | Operations tested | Compound index |
| --- | --- | --- | --- |
| Q1 | Order history of one customer, newest first | Equality, sort | `customer_id, order_date` |
| Q2 | Top 20 returned orders of 2025 by value | Equality, range, sort, limit | `status, total_cents, order_date` |
| Q3 | Delivered sales per category in one quarter | Equality, range, grouping | `status, order_date, category, total_cents` |
| Q4 | Returned electronics per city in 2025 | Equality, range, join, grouping | `category, status, order_date, customer_id, total_cents` |

## 7. Measurement Method

- Each case has 3 warm-up runs and 20 measured runs. The cases are run in a new random order in every round.
- Time is measured with `time.perf_counter()` from sending the query until all rows are received. Loading data and creating indexes are not included.
- After every run, the result is compared with the result from the other strategies and the other database. The benchmark stops if they differ.
- In the plan choice experiment, the filter `total_cents <= X` matches from 0.1% to 100% of the orders. Each optimizer's choice is compared with a forced full scan and a forced index scan.
- Insertion cost is the time to insert 1,000 new orders in one batch. They are removed again after each run.

## 8. Results

The results are in `results/20261226_203627/`. All 1,920 measured query runs and 1,320 measured plan choice runs returned matching results in both databases.

### Index strategies

Mean time in milliseconds with 500,000 orders, with the speedup over no index in brackets:

| Database | Query | No index | Single-column | Compound |
| --- | --- | ---: | ---: | ---: |
| MySQL | Q1 | 754.4 | 3.3 (232×) | 3.7 (205×) |
| MySQL | Q2 | 857.6 | 11.7 (73.5×) | 16.3 (52.5×) |
| MySQL | Q3 | 1,228.0 | 2,550.4 (0.5×) | 203.8 (6.0×) |
| MySQL | Q4 | 1,067.1 | 118.4 (9.0×) | 16.9 (63.2×) |
| MongoDB | Q1 | 1,125.2 | 4.8 (233×) | 4.1 (275×) |
| MongoDB | Q2 | 1,169.8 | 15.8 (74.0×) | 5.1 (228×) |
| MongoDB | Q3 | 1,340.7 | 240.6 (5.6×) | 107.2 (12.5×) |
| MongoDB | Q4 | 1,338.0 | 290.4 (4.6×) | 172.5 (7.8×) |

![Query time by dataset size](results/20261226_203627/figures/fig1_query_time_by_size.png)

- Compound indexes were faster than no index in every case. They were also faster than single-column indexes in every MongoDB query and in MySQL Q3 and Q4.
- Single-column indexes were slightly faster in MySQL Q1 and Q2 at this size, so compound indexes are not always the best choice.
- In MySQL Q3, single-column indexes were slower than no index. The optimizer estimated that 249,721 orders were delivered, but the real number was 360,515, and it chose the `status` index instead of the date index.

The MySQL plans for Q3 show this. The `key` column is the index that was chosen and `rows` is the estimated number of rows to read:

![MySQL plans for Q3](screenshots/05_mysql_q3_plans.png)

MongoDB chose the date index for the same query:

![MongoDB plans for Q3](screenshots/06_mongodb_q3_plans.png)

### Optimizer plan choice

![Optimizer plan choice](results/20261226_203627/figures/fig3_plan_choice.png)

- MySQL picked the faster plan at all 11 filter sizes. It changed from the index to a full scan between 10% and 20% of the rows.
- MongoDB always used the index. This was the slower plan from 40% of the rows onwards, and 2.84 times slower when every row matched.

### Cost of the indexes

| Database | Strategy | Index size (MB) | Time to insert 1,000 orders (ms) |
| --- | --- | ---: | ---: |
| MySQL | No index | 0 | 234.6 |
| MySQL | Single-column | 45.6 | 1,121.1 |
| MySQL | Compound | 70.2 | 3,022.7 |
| MongoDB | No index | 0 | 45.2 |
| MongoDB | Single-column | 16.9 | 149.5 |
| MongoDB | Compound | 37.1 | 156.0 |

Compound indexes used the most storage and made insertion slower, especially in MySQL. The MySQL insertion times also varied a lot between runs (see `stddev_insert_ms` in `index_costs.csv`).

### Integrity and access control

Both databases rejected all five invalid orders. MySQL also blocked the read-only user from inserting and deleting orders. MongoDB only blocked this user when it was started with `--auth`, because access control is turned off by default.

![Integrity and access checks with the default MongoDB settings](screenshots/02_integrity_access_check.png)

## 9. Result Files

| File | Description |
| --- | --- |
| `query_raw.csv` | Every measured run of the index strategy experiment |
| `query_summary.csv` | Mean, standard deviation, speedup, rows examined and index used for each case |
| `plan_choice_raw.csv` | Every measured run of the plan choice experiment |
| `plan_choice_summary.csv` | Forced plans compared with the plan picked by the optimizer |
| `index_costs.csv` | Index size, build time and insertion time |
| `execution_plans.json` | Execution plans from both optimizers |
| `experiment_settings.json` | The exact setup behind the results: software versions, cache sizes, indexes and seeds |
| `figures/` | The four figures |
| `integrity_access.csv` | Checks with the default MongoDB settings |
| `integrity_access_with_mongodb_auth.csv` | Checks with MongoDB access control turned on |

## 10. Screenshots

| File | Shows |
| --- | --- |
| [`01_benchmark_quick_run.png`](screenshots/01_benchmark_quick_run.png) | A short `--quick` run with 1,000 orders |
| [`02_integrity_access_check.png`](screenshots/02_integrity_access_check.png) | Integrity and access checks with the default MongoDB settings |
| [`03_query_results_500k.png`](screenshots/03_query_results_500k.png) | Recorded index strategy results for 500,000 orders |
| [`04_plan_choice_results.png`](screenshots/04_plan_choice_results.png) | Recorded plan choice results |
| [`05_mysql_q3_plans.png`](screenshots/05_mysql_q3_plans.png) | MySQL plans for Q3 with each index strategy |
| [`06_mongodb_q3_plans.png`](screenshots/06_mongodb_q3_plans.png) | MongoDB plans for Q3 with each index strategy |

## 11. Limitations

- The data is synthetic and the tests ran on one laptop with a single client, so the results do not cover concurrent users or distributed databases.
- All data fitted in memory. Results may differ when data has to be read from disk.
- Times include the Python drivers, which matters most for queries that take only a few milliseconds.
- Timings with 500,000 orders varied more than with the smaller datasets.
- The databases are compared with one set of versions and settings. Other configurations may give different results.

## 12. Contributors

This was a group project for SEG2102 Database Management Systems at Sunway University.

| Contributor | GitHub |
| --- | --- |
| Khaled Morshed | [@jeffyoh312](https://github.com/jeffyoh312) |
| Douglas J. Sibert | [@DouglasJohnSibert](https://github.com/DouglasJohnSibert) |
| Eric Sia Sze Pin | [@ericqaspiel](https://github.com/ericqaspiel) |
