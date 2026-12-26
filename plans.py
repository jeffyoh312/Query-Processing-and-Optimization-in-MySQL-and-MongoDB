"""Read the execution plans chosen by the MySQL and MongoDB optimizers."""
import json

from bson import json_util

LAST_SELECT = '''SELECT ROWS_EXAMINED
    FROM performance_schema.events_statements_history
    WHERE THREAD_ID = PS_CURRENT_THREAD_ID() AND EVENT_NAME = 'statement/sql/select'
    ORDER BY EVENT_ID DESC LIMIT 1'''


def mysql_plan(cursor, sql, params):
    """Return the index used on the orders table, rows examined and the full plan."""
    cursor.execute(sql, params)
    cursor.fetchall()
    cursor.execute(LAST_SELECT)
    examined = cursor.fetchone()[0]

    cursor.execute('EXPLAIN FORMAT=TRADITIONAL ' + sql, params)
    columns = [column[0] for column in cursor.description]
    steps = [dict(zip(columns, row)) for row in cursor.fetchall()]
    orders = next(s for s in steps if s['table'] != 'customers' and s['table'] != 'c')
    cursor.execute('EXPLAIN ANALYZE ' + sql, params)
    return {'index_used': orders['key'] or 'full scan',
            'index_only': 'Using index' in (orders['Extra'] or '').split('; '),
            'examined': int(examined),
            'plan': cursor.fetchone()[0].strip().split('\n')}


def find_values(node, key):
    """Collect every value stored under a key anywhere in a nested plan."""
    found = []
    if isinstance(node, dict):
        for name, value in node.items():
            if name == key:
                found.append(value)
            found += find_values(value, key)
    elif isinstance(node, list):
        for item in node:
            found += find_values(item, key)
    return found


def mongo_plan(db, collection, pipeline, hint=None):
    """Return the index used on the orders collection, documents examined and the plan."""
    command = {'aggregate': collection, 'pipeline': pipeline, 'cursor': {}}
    if hint:
        command['hint'] = hint
    result = db.command('explain', command, verbosity='executionStats')
    planner = find_values(result, 'queryPlanner')[0]
    stats = find_values(result, 'executionStats')[0]
    winning = planner['winningPlan']
    winning = winning.get('queryPlan', winning)
    stages = find_values(winning, 'stage')
    indexes = find_values(winning, 'indexName')
    keys, documents = stats['totalKeysExamined'], stats['totalDocsExamined']
    return {'index_used': ' + '.join(sorted(set(indexes))) or 'full scan',
            'index_only': bool(indexes) and 'FETCH' not in stages,
            'examined': max(keys, documents),
            'plan': json.loads(json_util.dumps({
                'winningPlan': winning, 'rejectedPlans': len(planner['rejectedPlans']),
                'nReturned': stats['nReturned'], 'totalKeysExamined': keys,
                'totalDocsExamined': documents}))}
