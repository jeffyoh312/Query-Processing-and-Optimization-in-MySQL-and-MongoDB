"""Check data integrity rules and read-only access in MySQL and MongoDB."""
import argparse
import csv
import secrets
from datetime import datetime
from pathlib import Path

import mysql.connector
from pymongo import MongoClient
from pymongo.errors import OperationFailure, PyMongoError

from databases import (CREATE_ORDERS, ORDER_VALIDATOR, connect_mongo, connect_mysql,
                       insert_mysql, to_documents)
from generate_dataset import ORDER_FIELDS

DATABASE = 'integrity_access_check'
READER = 'report_reader'
VALID = (1, 10, datetime(2025, 5, 1), 'Delivered', 'Home', 2, 15000)
NEW_ORDER = (2, 11, datetime(2025, 5, 2), 'Shipped', 'Beauty', 1, 4500)
INVALID_ORDERS = {
    'Duplicate order ID': VALID,
    'Missing customer ID': (3, None, *VALID[2:]),
    'Quantity of zero': (4, 10, *VALID[2:5], 0, 15000),
    'Negative total': (5, 10, *VALID[2:6], -500),
    'Text in a number field': (6, 10, *VALID[2:5], 'two', 15000),
}


def attempt(action):
    try:
        action()
        return 'Allowed', ''
    except (mysql.connector.Error, PyMongoError) as error:
        code = error.errno if isinstance(error, mysql.connector.Error) else error.code
        return 'Rejected', code


def check_mysql(connection):
    cursor = connection.cursor()
    password = secrets.token_urlsafe(16) + 'aA1!'
    rows = []
    try:
        cursor.execute(f'CREATE DATABASE {DATABASE} CHARACTER SET utf8mb4')
        cursor.execute(f'USE {DATABASE}')
        cursor.execute(CREATE_ORDERS.format(table='orders'))
        insert_mysql(cursor, 'orders', ORDER_FIELDS, [VALID])
        for name, order in INVALID_ORDERS.items():
            rows.append(('Integrity', name, *attempt(
                lambda: insert_mysql(cursor, 'orders', ORDER_FIELDS, [order]))))

        cursor.execute(f"CREATE USER '{READER}'@'%' IDENTIFIED BY '{password}'")
        cursor.execute(f"GRANT SELECT ON {DATABASE}.* TO '{READER}'@'%'")
        reader = mysql.connector.connect(host=connection.server_host,
                                         port=connection.server_port, user=READER,
                                         password=password, database=DATABASE,
                                         autocommit=True)
        with reader, reader.cursor() as reader_cursor:
            rows.append(('Access', 'Read-only user reads orders', *attempt(
                lambda: (reader_cursor.execute('SELECT * FROM orders'),
                         reader_cursor.fetchall()))))
            rows.append(('Access', 'Read-only user inserts an order', *attempt(
                lambda: insert_mysql(reader_cursor, 'orders', ORDER_FIELDS, [NEW_ORDER]))))
            rows.append(('Access', 'Read-only user deletes orders', *attempt(
                lambda: reader_cursor.execute('DELETE FROM orders'))))
    finally:
        cursor.execute(f"DROP USER IF EXISTS '{READER}'@'%'")
        cursor.execute(f'DROP DATABASE IF EXISTS {DATABASE}')
        cursor.close()
    return rows


def check_mongo(client):
    db = client[DATABASE]
    password = secrets.token_urlsafe(16)
    rows = []
    try:
        orders = db.create_collection('orders', validator=ORDER_VALIDATOR)
        orders.insert_many(to_documents([VALID], ORDER_FIELDS))
        for name, order in INVALID_ORDERS.items():
            document = to_documents([order], ORDER_FIELDS)[0]
            rows.append(('Integrity', name, *attempt(lambda: orders.insert_one(document))))

        db.command('createUser', READER, pwd=password, roles=['read'])
        host, port = client.address
        with MongoClient(host, port, username=READER, password=password,
                         authSource=DATABASE) as reader:
            reader_orders = reader[DATABASE].orders
            rows.append(('Access', 'Read-only user reads orders', *attempt(
                lambda: list(reader_orders.find()))))
            document = to_documents([NEW_ORDER], ORDER_FIELDS)[0]
            rows.append(('Access', 'Read-only user inserts an order', *attempt(
                lambda: reader_orders.insert_one(document))))
            rows.append(('Access', 'Read-only user deletes orders', *attempt(
                lambda: reader_orders.delete_many({}))))
    finally:
        try:
            db.command('dropUser', READER)
        except OperationFailure:
            pass
        client.drop_database(DATABASE)
    return rows


def mongo_access_control(client):
    options = client.admin.command('getCmdLineOpts')['parsed']
    enabled = options.get('security', {}).get('authorization') == 'enabled'
    return 'enabled' if enabled else 'disabled'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path,
                        default=Path(__file__).parent / 'results' / 'integrity_access.csv')
    args = parser.parse_args()

    connection, client = connect_mysql(), connect_mongo()
    try:
        results = [('MySQL', 'enabled', *row) for row in check_mysql(connection)]
        access_control = mongo_access_control(client)
        results += [('MongoDB', access_control, *row) for row in check_mongo(client)]
    finally:
        connection.close()
        client.close()

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(('database', 'access_control', 'check', 'action', 'outcome',
                         'error_code'))
        writer.writerows(results)
    for database, _, _, action, outcome, code in results:
        print(f'{database:8} {action:34} {outcome} {code}')
    print(f'Saved to {args.output}')


if __name__ == '__main__':
    main()
