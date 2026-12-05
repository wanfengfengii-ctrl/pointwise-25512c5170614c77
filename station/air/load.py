import json
from dataclasses import dataclass

from station.air.edition import Edition
from station.air.position import start_air_position
from station.db import Problem, encode, transaction


@dataclass(frozen=True)
class AirRun:
    run_id: str
    edition: Edition


def init_air_loads(connection):
    connection.execute('''
        CREATE TABLE IF NOT EXISTS air_runs (
            run_id TEXT PRIMARY KEY NOT NULL,
            release_id TEXT NOT NULL,
            payload TEXT NOT NULL
        )
    ''')


def load_air_run(connection, run_id, edition):
    with transaction(connection):
        row = connection.execute('SELECT release_id, payload FROM air_runs WHERE run_id = ?',
                                 (run_id,)).fetchone()
        if row is not None:
            if row['release_id'] != edition.release_id:
                raise Problem(409, 'air_run_release_conflict', run_id=run_id)
            return AirRun(run_id, Edition.from_dict(json.loads(row['payload'])))
        connection.execute('INSERT INTO air_runs VALUES (?, ?, ?)',
                           (run_id, edition.release_id, encode(edition.as_stored())))
        start_air_position(connection, run_id, edition.first_beat)
        return AirRun(run_id, edition)


def read_air_run(connection, run_id):
    row = connection.execute('SELECT payload FROM air_runs WHERE run_id = ?', (run_id,)).fetchone()
    if row is None:
        raise Problem(404, 'unknown_air_run', run_id=run_id)
    return AirRun(run_id, Edition.from_dict(json.loads(row['payload'])))


def store_edition(connection, run_id, edition):
    connection.execute('UPDATE air_runs SET payload = ? WHERE run_id = ?',
                       (encode(edition.as_stored()), run_id))
