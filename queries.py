"""The four benchmark queries, written for MySQL and MongoDB."""
import statistics
from collections import Counter
from datetime import datetime

DESCRIPTIONS = {
    'Q1': 'Order history of one customer, newest first',
    'Q2': 'Top 20 returned orders of 2025 by value',
    'Q3': 'Delivered sales per category in one quarter',
    'Q4': 'Returned electronics per city in 2025 (join)',
}
QUERIES = list(DESCRIPTIONS)

YEAR = (datetime(2025, 1, 1), datetime(2026, 1, 1))
QUARTER = (datetime(2025, 4, 1), datetime(2025, 7, 1))


def typical_customer(orders):
    """Return the customer whose number of orders is the median."""
    counts = sorted((n, customer) for customer, n in
                    Counter(order[1] for order in orders).items())
    middle = statistics.median_low(n for n, _ in counts)
    return next(customer for n, customer in counts if n == middle)


def mysql_queries(table, customer_id):
    return {
        'Q1': (f'''SELECT order_id, order_date, status, total_cents
                   FROM {table}
                   WHERE customer_id = %s
                   ORDER BY order_date DESC''', (customer_id,)),
        'Q2': (f'''SELECT order_id, customer_id, total_cents
                   FROM {table}
                   WHERE status = %s AND order_date >= %s AND order_date < %s
                   ORDER BY total_cents DESC
                   LIMIT 20''', ('Returned', *YEAR)),
        'Q3': (f'''SELECT category, COUNT(*) AS orders, SUM(total_cents) AS sales
                   FROM {table}
                   WHERE status = %s AND order_date >= %s AND order_date < %s
                   GROUP BY category
                   ORDER BY category''', ('Delivered', *QUARTER)),
        'Q4': (f'''SELECT c.city, COUNT(*) AS orders, SUM(o.total_cents) AS value
                   FROM {table} o
                   JOIN customers c ON c.customer_id = o.customer_id
                   WHERE o.category = %s AND o.status = %s
                     AND o.order_date >= %s AND o.order_date < %s
                   GROUP BY c.city
                   ORDER BY c.city''', ('Electronics', 'Returned', *YEAR)),
    }


def mongo_queries(customer_id):
    year = {'$gte': YEAR[0], '$lt': YEAR[1]}
    quarter = {'$gte': QUARTER[0], '$lt': QUARTER[1]}
    return {
        'Q1': [{'$match': {'customer_id': customer_id}},
               {'$sort': {'order_date': -1}},
               {'$project': {'order_date': 1, 'status': 1, 'total_cents': 1}}],
        'Q2': [{'$match': {'status': 'Returned', 'order_date': year}},
               {'$sort': {'total_cents': -1}},
               {'$limit': 20},
               {'$project': {'customer_id': 1, 'total_cents': 1}}],
        'Q3': [{'$match': {'status': 'Delivered', 'order_date': quarter}},
               {'$group': {'_id': '$category', 'orders': {'$sum': 1},
                           'sales': {'$sum': '$total_cents'}}},
               {'$sort': {'_id': 1}}],
        'Q4': [{'$match': {'category': 'Electronics', 'status': 'Returned',
                           'order_date': year}},
               {'$lookup': {'from': 'customers', 'localField': 'customer_id',
                            'foreignField': '_id', 'as': 'customer'}},
               {'$unwind': '$customer'},
               {'$group': {'_id': '$customer.city', 'orders': {'$sum': 1},
                           'value': {'$sum': '$total_cents'}}},
               {'$sort': {'_id': 1}}],
    }


def comparable(query, rows):
    """Put results from either database into the same form so they can be compared."""
    rows = [tuple(row.values()) if isinstance(row, dict) else row for row in rows]
    if query == 'Q2':
        # Orders with equal totals can be returned in any order.
        return [int(row[2]) for row in rows]
    return [tuple(v if isinstance(v, (str, datetime)) else int(v) for v in row)
            for row in rows]
