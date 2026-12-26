"""Generate the synthetic online store dataset used by the benchmark."""
import argparse
import csv
import random
from datetime import datetime, timedelta
from itertools import accumulate
from pathlib import Path

SIZES = [1000, 10000, 100000, 500000]
SEED = 42
START = datetime(2023, 1, 1)
DAYS = 1096  # 1 Jan 2023 to 31 Dec 2025
DATASET_DIR = Path(__file__).parent / 'dataset'

CUSTOMER_FIELDS = ('customer_id', 'name', 'email', 'city', 'segment')
ORDER_FIELDS = ('order_id', 'customer_id', 'order_date', 'status', 'category',
                'quantity', 'total_cents')

FIRST_NAMES = ['Aisyah', 'Amir', 'Arjun', 'Chloe', 'Daniel', 'Divya', 'Farah', 'Hafiz',
               'Jia Wei', 'Kavitha', 'Li Ting', 'Mei Ling', 'Nurul', 'Priya', 'Ryan',
               'Siti', 'Wei Jie', 'Xin Yi', 'Yusuf', 'Zara']
LAST_NAMES = ['Abdullah', 'Chan', 'Cheong', 'Hassan', 'Ibrahim', 'Kaur', 'Kumar', 'Lee',
              'Lim', 'Nair', 'Ng', 'Ong', 'Rahman', 'Raj', 'Tan', 'Wong', 'Yap', 'Zainal']

# Values and their relative weights.
CITIES = {'Kuala Lumpur': 30, 'Petaling Jaya': 16, 'Johor Bahru': 15, 'George Town': 12,
          'Ipoh': 9, 'Kuching': 8, 'Kota Kinabalu': 6, 'Melaka': 4}
SEGMENTS = {'Regular': 75, 'Member': 20, 'Business': 5}
STATUSES = {'Delivered': 72, 'Shipped': 10, 'Processing': 8, 'Cancelled': 7, 'Returned': 3}
CATEGORIES = {'Fashion': 28, 'Groceries': 22, 'Electronics': 16, 'Home': 14,
              'Beauty': 12, 'Sports': 8}
QUANTITIES = {1: 60, 2: 22, 3: 10, 4: 5, 5: 3}

# Typical price of one item in cents.
BASE_PRICE = {'Fashion': 6000, 'Groceries': 2500, 'Electronics': 45000, 'Home': 9000,
              'Beauty': 4500, 'Sports': 11000}

# Online sales are higher near the end of the year (11.11 and 12.12 campaigns).
MONTH_WEIGHT = {1: 0.9, 2: 0.9, 3: 1.0, 4: 1.0, 5: 1.0, 6: 1.1,
                7: 1.0, 8: 1.0, 9: 1.1, 10: 1.2, 11: 1.7, 12: 1.6}


def pick(rng, options, count):
    return rng.choices(list(options), weights=options.values(), k=count)


def generate_customers(count, rng):
    cities = pick(rng, CITIES, count)
    segments = pick(rng, SEGMENTS, count)
    return [(i, f'{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)}',
             f'customer{i}@example.com', cities[i - 1], segments[i - 1])
            for i in range(1, count + 1)]


def generate_orders(count, customer_count, rng, first_id=1):
    days = [START + timedelta(days=d) for d in range(DAYS)]
    day_weights = list(accumulate(MONTH_WEIGHT[d.month] for d in days))
    dates = sorted(day + timedelta(seconds=rng.randrange(86400))
                   for day in rng.choices(days, cum_weights=day_weights, k=count))
    statuses = pick(rng, STATUSES, count)
    categories = pick(rng, CATEGORIES, count)
    quantities = pick(rng, QUANTITIES, count)

    orders = []
    for i in range(count):
        # Squaring the random value makes some customers order more often than others.
        customer_id = int(customer_count * rng.random() ** 2) + 1
        price = int(BASE_PRICE[categories[i]] * rng.lognormvariate(0, 0.6))
        orders.append((first_id + i, customer_id, dates[i], statuses[i], categories[i],
                       quantities[i], price * quantities[i]))
    return orders


def write_csv(path, fields, rows):
    with path.open('w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f, lineterminator='\n')
        writer.writerow(fields)
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sizes', nargs='+', type=int, default=SIZES,
                        help='number of orders in each dataset')
    args = parser.parse_args()

    for size in args.sizes:
        rng = random.Random(SEED + size)
        customer_count = max(size // 10, 1)
        folder = DATASET_DIR / str(size)
        folder.mkdir(parents=True, exist_ok=True)
        write_csv(folder / 'customers.csv', CUSTOMER_FIELDS,
                  generate_customers(customer_count, rng))
        write_csv(folder / 'orders.csv', ORDER_FIELDS,
                  generate_orders(size, customer_count, rng))
        print(f'{size:,} orders and {customer_count:,} customers saved to {folder}')


if __name__ == '__main__':
    main()
