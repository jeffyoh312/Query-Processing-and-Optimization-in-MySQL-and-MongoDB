"""Connections, schemas, indexes and data loading for MySQL and MongoDB."""
import csv
import getpass
import os
from datetime import datetime

import mysql.connector
from pymongo import MongoClient

from generate_dataset import CUSTOMER_FIELDS, DATASET_DIR, ORDER_FIELDS

DATABASE = 'query_optimization_benchmark'
LOAD_BATCH = 5000

# The three index strategies being compared.
INDEXES = {
    'none': {},
    'single': {
        'idx_customer': ['customer_id'],
        'idx_status': ['status'],
        'idx_date': ['order_date'],
        'idx_category': ['category'],
        'idx_total': ['total_cents'],
    },
    # One index per query. Equality columns come first, then the sort column, then the
    # range column. Remaining columns are added so Q3 and Q4 can be read from the index.
    'compound': {
        'idx_q1': ['customer_id', 'order_date'],
        'idx_q2': ['status', 'total_cents', 'order_date'],
        'idx_q3': ['status', 'order_date', 'category', 'total_cents'],
        'idx_q4': ['category', 'status', 'order_date', 'customer_id', 'total_cents'],
    },
}
STRATEGIES = list(INDEXES)

CREATE_CUSTOMERS = '''CREATE TABLE customers (
    customer_id INT PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    email VARCHAR(150) NOT NULL UNIQUE,
    city VARCHAR(50) NOT NULL,
    segment VARCHAR(20) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4'''

CREATE_ORDERS = '''CREATE TABLE {table} (
    order_id INT PRIMARY KEY,
    customer_id INT NOT NULL,
    order_date DATETIME NOT NULL,
    status VARCHAR(20) NOT NULL,
    category VARCHAR(30) NOT NULL,
    quantity INT NOT NULL CHECK (quantity > 0),
    total_cents INT NOT NULL CHECK (total_cents >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4'''

# The same rules as the MySQL orders table, written as a MongoDB validator.
ORDER_VALIDATOR = {'$jsonSchema': {
    'bsonType': 'object',
    'required': ['_id', *ORDER_FIELDS[1:]],
    'properties': {
        '_id': {'bsonType': 'int'},
        'customer_id': {'bsonType': 'int'},
        'order_date': {'bsonType': 'date'},
        'status': {'bsonType': 'string'},
        'category': {'bsonType': 'string'},
        'quantity': {'bsonType': 'int', 'minimum': 1},
        'total_cents': {'bsonType': 'int', 'minimum': 0},
    },
}}


def orders_table(strategy):
    return f'orders_{strategy}'


def connect_mysql():
    user = os.getenv('MYSQL_USER', 'root')
    password = os.getenv('MYSQL_PASSWORD')
    if password is None:
        password = getpass.getpass(f'Password for MySQL user "{user}" (leave empty if none): ')
    return mysql.connector.connect(host=os.getenv('MYSQL_HOST', '127.0.0.1'),
                                   port=int(os.getenv('MYSQL_PORT', '3306')),
                                   user=user, password=password, autocommit=True)


def connect_mongo():
    client = MongoClient(os.getenv('MONGO_URI', 'mongodb://127.0.0.1:27017/'),
                         serverSelectionTimeoutMS=10000)
    client.admin.command('ping')
    return client


def read_dataset(size):
    folder = DATASET_DIR / str(size)
    if not (folder / 'orders.csv').exists():
        raise SystemExit(f'Dataset for {size} orders not found. Run: '
                         f'python generate_dataset.py --sizes {size}')
    with (folder / 'customers.csv').open(newline='', encoding='utf-8') as f:
        customers = [(int(r['customer_id']), r['name'], r['email'], r['city'], r['segment'])
                     for r in csv.DictReader(f)]
    with (folder / 'orders.csv').open(newline='', encoding='utf-8') as f:
        orders = [(int(r['order_id']), int(r['customer_id']),
                   datetime.fromisoformat(r['order_date']), r['status'], r['category'],
                   int(r['quantity']), int(r['total_cents']))
                  for r in csv.DictReader(f)]
    return customers, orders


def to_documents(rows, fields):
    """Turn rows into documents, using the first column as the _id."""
    names = ('_id', *fields[1:])
    return [dict(zip(names, row)) for row in rows]


def insert_mysql(cursor, table, fields, rows):
    sql = (f'INSERT INTO {table} ({", ".join(fields)}) '
           f'VALUES ({", ".join(["%s"] * len(fields))})')
    for i in range(0, len(rows), LOAD_BATCH):
        cursor.executemany(sql, rows[i:i + LOAD_BATCH])


def load_mysql(cursor, customers, orders):
    cursor.execute(f'DROP DATABASE IF EXISTS {DATABASE}')
    cursor.execute(f'CREATE DATABASE {DATABASE} CHARACTER SET utf8mb4')
    cursor.execute(f'USE {DATABASE}')
    cursor.execute(CREATE_CUSTOMERS)
    insert_mysql(cursor, 'customers', CUSTOMER_FIELDS, customers)
    for strategy in STRATEGIES:
        cursor.execute(CREATE_ORDERS.format(table=orders_table(strategy)))
        insert_mysql(cursor, orders_table(strategy), ORDER_FIELDS, orders)


def load_mongo(client, customers, orders):
    client.drop_database(DATABASE)
    db = client[DATABASE]
    db.customers.create_index('email', unique=True)
    db.customers.insert_many(to_documents(customers, CUSTOMER_FIELDS))
    documents = to_documents(orders, ORDER_FIELDS)
    for strategy in STRATEGIES:
        db.create_collection(orders_table(strategy), validator=ORDER_VALIDATOR)
        db[orders_table(strategy)].insert_many(documents)
    return db


def create_mysql_indexes(cursor, strategy):
    if INDEXES[strategy]:
        parts = [f'ADD INDEX {name} ({", ".join(columns)})'
                 for name, columns in INDEXES[strategy].items()]
        cursor.execute(f'ALTER TABLE {orders_table(strategy)} {", ".join(parts)}')


def drop_mysql_indexes(cursor, strategy):
    if INDEXES[strategy]:
        parts = [f'DROP INDEX {name}' for name in INDEXES[strategy]]
        cursor.execute(f'ALTER TABLE {orders_table(strategy)} {", ".join(parts)}')


def create_mongo_indexes(db, strategy):
    if INDEXES[strategy]:
        db.command('createIndexes', orders_table(strategy), indexes=[
            {'name': name, 'key': {column: 1 for column in columns}}
            for name, columns in INDEXES[strategy].items()])


def drop_mongo_indexes(db, strategy):
    db[orders_table(strategy)].drop_indexes()
