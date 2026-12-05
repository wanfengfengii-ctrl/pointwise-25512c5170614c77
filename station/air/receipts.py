import json
from dataclasses import dataclass

from station.db import encode
from station.program.mix import OriginRef, origins_from_dicts


@dataclass(frozen=True)
class AirReceipt:
    request_id: str
    run_id: str
    release_id: str
    beat: int
    sample: int
    origins: tuple[OriginRef, ...]
    withdrawal_id: str | None = None
    original_sample: int | None = None

    def as_dict(self):
        payload = {'request_id': self.request_id, 'run_id': self.run_id,
                   'release_id': self.release_id, 'beat': self.beat, 'sample': self.sample,
                   'origins': [{'source_id': item.source_id, 'track': item.track,
                                'beat': item.beat, 'offset': item.offset}
                               for item in self.origins]}
        if self.withdrawal_id is not None:
            payload['withdrawal_id'] = self.withdrawal_id
            payload['original_sample'] = self.original_sample
        return payload


def init_air_receipts(connection):
    connection.execute('''
        CREATE TABLE IF NOT EXISTS air_receipts (
            sequence INTEGER PRIMARY KEY,
            request_id TEXT NOT NULL UNIQUE,
            run_id TEXT NOT NULL REFERENCES air_runs(run_id),
            release_id TEXT NOT NULL,
            beat INTEGER NOT NULL,
            sample INTEGER NOT NULL,
            origins TEXT NOT NULL,
            withdrawal_id TEXT,
            original_sample INTEGER,
            UNIQUE (run_id, beat)
        )
    ''')


def _from_row(row):
    return AirReceipt(row['request_id'], row['run_id'], row['release_id'], row['beat'],
                      row['sample'], origins_from_dicts(json.loads(row['origins'])),
                      row['withdrawal_id'], row['original_sample'])


def find_air_receipt(connection, request_id):
    row = connection.execute('SELECT * FROM air_receipts WHERE request_id = ?',
                             (request_id,)).fetchone()
    return None if row is None else _from_row(row)


def record_air_receipt(connection, receipt):
    connection.execute('''
        INSERT INTO air_receipts(request_id, run_id, release_id, beat, sample, origins,
                                 withdrawal_id, original_sample)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    ''', (receipt.request_id, receipt.run_id, receipt.release_id, receipt.beat,
          receipt.sample, encode(receipt.origins), receipt.withdrawal_id,
          receipt.original_sample))


def list_air_receipts(connection, run_id):
    rows = connection.execute('SELECT * FROM air_receipts WHERE run_id = ? ORDER BY sequence',
                              (run_id,))
    return tuple(_from_row(row) for row in rows)
