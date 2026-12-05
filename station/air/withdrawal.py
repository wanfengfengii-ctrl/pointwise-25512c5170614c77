from station.air.load import read_air_run, store_edition
from station.air.position import read_air_position
from station.db import Problem, transaction


def init_air_withdrawals(connection):
    connection.execute('''
        CREATE TABLE IF NOT EXISTS withdrawal_level (
            source_id TEXT PRIMARY KEY NOT NULL,
            request_id TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('pending', 'withdrawn'))
        )
    ''')


def level_rows(connection):
    return connection.execute(
        'SELECT source_id, request_id, status FROM withdrawal_level ORDER BY source_id').fetchall()


def set_level(connection, entries):
    """Store the program's authoritative level and apply settled removals to loaded runs."""
    with transaction(connection):
        connection.execute('DELETE FROM withdrawal_level')
        connection.executemany('INSERT INTO withdrawal_level VALUES (?, ?, ?)',
                               ((entry['source_id'], entry['request_id'], entry['status'])
                                for entry in entries if entry['status'] in ('pending', 'withdrawn')))
        settled = {row['source_id']: row['request_id']
                   for row in level_rows(connection) if row['status'] == 'withdrawn'}
        for (run_id,) in connection.execute('SELECT run_id FROM air_runs ORDER BY run_id'):
            run = read_air_run(connection, run_id)
            next_beat = read_air_position(connection, run_id)
            updated = run.edition
            for source_id, request_id in settled.items():
                updated = updated.apply(source_id, request_id, next_beat)
            if updated != run.edition:
                store_edition(connection, run_id, updated)


def settled_sources(connection):
    return {row['source_id']: row['request_id']
            for row in level_rows(connection) if row['status'] == 'withdrawn'}


def pending_sources(connection):
    return {row['source_id'] for row in level_rows(connection) if row['status'] == 'pending'}


def _runs(connection):
    rows = connection.execute('SELECT run_id FROM air_runs ORDER BY run_id').fetchall()
    result = []
    for row in rows:
        run = read_air_run(connection, row['run_id'])
        result.append((run.run_id, run.edition, read_air_position(connection, run.run_id)))
    return result


def withdraw(connection, source_id, request_id):
    """Verify every loaded run at one instant, then apply if the block is silent to remove."""
    with transaction(connection):
        runs = _runs(connection)
        blocked = []
        for run_id, edition, next_beat in runs:
            for beat in edition.blocking(source_id, next_beat):
                blocked.append({'run_id': run_id, 'beat': beat})
        if blocked:
            blocked.sort(key=lambda item: (item['run_id'], item['beat']))
            error = Problem(409, 'withdrawal_blocked')
            error.payload = {'error': 'withdrawal_blocked', 'blocked': blocked}
            raise error
        connection.execute('''
            INSERT INTO withdrawal_level VALUES (?, ?, 'withdrawn')
            ON CONFLICT(source_id) DO UPDATE SET request_id = excluded.request_id,
                                                 status = excluded.status
        ''', (source_id, request_id))
        for run_id, edition, next_beat in runs:
            store_edition(connection, run_id, edition.apply(source_id, request_id, next_beat))
    return {'status': 'withdrawn'}


def snapshot(connection):
    return {'runs': [
        {'run_id': run_id, 'release_id': edition.release_id, 'next_beat': next_beat,
         'beats': [beat.receipt_view() for beat in edition.beats
                   if next_beat is None or beat.beat >= next_beat]}
        for run_id, edition, next_beat in _runs(connection)]}
