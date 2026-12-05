from urllib.parse import urlsplit

from station.db import Deferred, Problem, identifier, transaction
from station.http import request_json
from station.program.arrangement import active_tracks_at
from station.program.releases import read_release
from station.program.withdrawal_math import adjusted_beats, frozen_origin_samples
from station.sources.readback import read_audio_block


def init_withdrawals(connection):
    connection.execute('''
        CREATE TABLE IF NOT EXISTS withdrawals (
            request_id TEXT PRIMARY KEY NOT NULL,
            source_id TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('pending', 'withdrawn', 'rejected'))
        )
    ''')
    connection.execute('''
        CREATE TABLE IF NOT EXISTS withdrawal_blocked (
            request_id TEXT NOT NULL REFERENCES withdrawals(request_id),
            run_id TEXT NOT NULL,
            beat INTEGER NOT NULL,
            PRIMARY KEY (request_id, run_id, beat)
        )
    ''')
    connection.execute('''
        CREATE TABLE IF NOT EXISTS air_station (
            key TEXT PRIMARY KEY NOT NULL,
            url TEXT NOT NULL
        )
    ''')


def _normalize_url(value):
    parsed = urlsplit(value) if isinstance(value, str) else None
    if (parsed is None or parsed.scheme not in ('http', 'https')
            or parsed.hostname not in ('127.0.0.1', 'localhost') or not parsed.port
            or parsed.username is not None or parsed.path not in ('', '/')
            or parsed.query or parsed.fragment):
        raise Problem(400, 'invalid_air_station')
    return f'http://{parsed.hostname}:{parsed.port}'


def register_air_station(connection, url):
    base = _normalize_url(url)
    with transaction(connection):
        connection.execute('''
            INSERT INTO air_station VALUES ('url', ?)
            ON CONFLICT(key) DO UPDATE SET url = excluded.url
        ''', (base,))
    return {'url': base}


def air_url(connection):
    row = connection.execute("SELECT url FROM air_station WHERE key = 'url'").fetchone()
    return None if row is None else row['url']


def source_track_beats(connection, source_id):
    block = read_audio_block(connection, source_id)
    return block.track, tuple(block.first_beat + offset for offset in range(len(block.samples)))


def state(connection):
    rows = connection.execute(
        "SELECT request_id, source_id, status FROM withdrawals "
        "WHERE status IN ('pending', 'withdrawn')").fetchall()
    return {row['source_id']: (row['request_id'], row['status']) for row in rows}


def withdrawn_map(connection):
    return {source_id: request_id for source_id, (request_id, status)
            in state(connection).items() if status == 'withdrawn'}


def pending_map(connection):
    return {source_id: request_id for source_id, (request_id, status)
            in state(connection).items() if status == 'pending'}


def level_payload(connection):
    entries = [{'source_id': source_id, 'request_id': request_id, 'status': status}
               for source_id, (request_id, status) in sorted(state(connection).items())]
    return {'level': entries}


def _row(connection, request_id):
    return connection.execute(
        'SELECT request_id, source_id, status FROM withdrawals WHERE request_id = ?',
        (request_id,)).fetchone()


def _blocked(connection, request_id):
    return [{'run_id': row['run_id'], 'beat': row['beat']}
            for row in connection.execute(
                'SELECT run_id, beat FROM withdrawal_blocked WHERE request_id = ? '
                'ORDER BY run_id, beat', (request_id,))]


def _result(connection, row):
    payload = {'request_id': row['request_id'], 'source_id': row['source_id'],
               'status': row['status']}
    if row['status'] == 'rejected':
        payload['blocked'] = _blocked(connection, row['request_id'])
    return payload


def _deliver(connection, row):
    payload = _result(connection, row)
    if payload['status'] == 'pending':
        raise Deferred(payload)
    if payload['status'] == 'rejected':
        error = Problem(409, 'source_withdrawal_rejected')
        error.payload = {'error': 'source_withdrawal_rejected', **payload}
        raise error
    return payload


def _persist(connection, request_id, source_id, status, blocked=()):
    with transaction(connection):
        row = _row(connection, request_id)
        if row is None:
            duplicate = connection.execute(
                "SELECT request_id FROM withdrawals WHERE source_id = ? "
                "AND status IN ('pending', 'withdrawn') AND request_id != ?",
                (source_id, request_id)).fetchone()
            if duplicate is not None:
                raise Problem(409, 'source_withdrawal_conflict', source_id=source_id,
                              withdrawal_id=duplicate['request_id'])
            connection.execute('INSERT INTO withdrawals VALUES (?, ?, ?)',
                               (request_id, source_id, status))
        elif row['source_id'] != source_id:
            raise Problem(409, 'withdrawal_request_conflict', request_id=request_id)
        connection.execute('UPDATE withdrawals SET status = ? WHERE request_id = ?',
                           (status, request_id))
        connection.execute('DELETE FROM withdrawal_blocked WHERE request_id = ?', (request_id,))
        if status == 'rejected':
            connection.executemany('INSERT INTO withdrawal_blocked VALUES (?, ?, ?)',
                                   ((request_id, item['run_id'], item['beat'])
                                    for item in blocked))
        elif status == 'withdrawn':
            stale = connection.execute(
                "SELECT request_id FROM withdrawals WHERE source_id = ? "
                "AND status = 'pending' AND request_id != ?",
                (source_id, request_id)).fetchall()
            for item in stale:
                connection.execute('DELETE FROM withdrawals WHERE request_id = ?',
                                   (item['request_id'],))


def push_level(connection):
    """Best-effort: tell air the current level so pending beats can defer plays."""
    url = air_url(connection)
    if url is None:
        return False
    try:
        request_json(url, '/air-levels', level_payload(connection))
    except Problem:
        return False
    return True


def _ask_air(connection, request_id, source_id):
    url = air_url(connection)
    if url is None:
        return None
    try:
        return request_json(url, '/air-withdrawals',
                            {'request_id': request_id, 'source_id': source_id})
    except Problem as problem:
        if problem.status == 409 and problem.payload.get('error') == 'withdrawal_blocked':
            return problem.payload
        return None


def _equal_everywhere(connection, source_id):
    """True when removing this block keeps every beat of every release equal in sound.

    Used only while the public side is unreachable: an equal-sound removal cannot
    change any played or unplayed beat, so it is safe to settle without a snapshot.
    """
    rows = connection.execute('SELECT release_id FROM releases').fetchall()
    settled = set(withdrawn_map(connection))
    for row in rows:
        frozen = read_release(connection, row['release_id'])
        recorded = frozen_origin_samples(connection, frozen)
        for beat in frozen.beats:
            if not any(origin.source_id == source_id for origin in beat.origins):
                continue
            projected = [origin for origin in beat.origins if origin.source_id not in settled]
            before = max(-100, min(100, sum(recorded[(o.track, o.beat)] for o in projected)))
            after_projected = [o for o in projected if o.source_id != source_id]
            after = max(-100, min(100, sum(recorded[(o.track, o.beat)]
                                           for o in after_projected)))
            if before != after:
                return False
    return True


def _attempt(connection, request_id, source_id):
    row = _row(connection, request_id)
    if row is None or row['status'] == 'pending':
        _persist(connection, request_id, source_id, 'pending')
    push_level(connection)
    answer = _ask_air(connection, request_id, source_id)
    if answer is None:
        if _equal_everywhere(connection, source_id):
            _persist(connection, request_id, source_id, 'withdrawn')
            push_level(connection)
        return _deliver(connection, _row(connection, request_id))
    if answer.get('error') == 'withdrawal_blocked':
        blocked = answer.get('blocked', [])
        _persist(connection, request_id, source_id, 'rejected', blocked=blocked)
        push_level(connection)
        return _deliver(connection, _row(connection, request_id))
    _persist(connection, request_id, source_id, 'withdrawn')
    push_level(connection)
    return _deliver(connection, _row(connection, request_id))


def request_withdrawal(connection, request_id, source_id):
    request_id = identifier(request_id, 'request_id')
    source_id = identifier(source_id, 'source_id')
    read_audio_block(connection, source_id)
    row = _row(connection, request_id)
    if row is not None:
        if row['source_id'] != source_id:
            raise Problem(409, 'withdrawal_request_conflict', request_id=request_id)
        if row['status'] in ('withdrawn', 'rejected'):
            if row['status'] == 'withdrawn':
                push_level(connection)
            return _deliver(connection, row)
    else:
        settled = connection.execute(
            "SELECT request_id FROM withdrawals WHERE source_id = ? AND status = 'withdrawn'",
            (source_id,)).fetchone()
        if settled is not None:
            raise Problem(409, 'source_withdrawal_conflict', source_id=source_id,
                          withdrawal_id=settled['request_id'])
        pending = connection.execute(
            "SELECT request_id FROM withdrawals WHERE source_id = ? AND status = 'pending'",
            (source_id,)).fetchone()
        if pending is not None:
            raise Problem(409, 'source_withdrawal_conflict', source_id=source_id,
                          withdrawal_id=pending['request_id'])
    return _attempt(connection, request_id, source_id)


def read_withdrawal(connection, request_id):
    request_id = identifier(request_id, 'request_id')
    row = _row(connection, request_id)
    if row is None:
        raise Problem(404, 'unknown_withdrawal', request_id=request_id)
    if row['status'] == 'pending':
        return _attempt(connection, request_id, row['source_id'])
    if row['status'] == 'withdrawn':
        push_level(connection)
    return _deliver(connection, row)


def guard_release(connection, revision):
    active = {(track, beat)
              for beat in range(revision.first_beat, revision.last_beat + 1)
              for track in active_tracks_at(revision, beat)}
    for source_id, (request_id, status) in state(connection).items():
        track, beats = source_track_beats(connection, source_id)
        hit = next((beat for beat in beats if (track, beat) in active), None)
        if hit is None:
            continue
        if status == 'withdrawn':
            raise Problem(409, 'source_withdrawn', withdrawal_id=request_id,
                          source_id=source_id, track=track, beat=hit)
        raise Deferred({'status': 'pending', 'withdrawal_id': request_id,
                        'source_id': source_id, 'track': track, 'beat': hit})


def air_edition(connection, release_id):
    frozen = read_release(connection, release_id)
    recorded = frozen_origin_samples(connection, frozen)
    pending = pending_map(connection)
    for beat in frozen.beats:
        present = {origin.source_id for origin in beat.origins} & set(pending)
        if present:
            source_id = sorted(present)[-1]
            raise Deferred({'status': 'pending', 'withdrawal_id': pending[source_id],
                            'release_id': release_id, 'source_id': source_id,
                            'beat': beat.beat})
    beats, breaking = adjusted_beats(frozen.beats, withdrawn_map(connection), recorded)
    if breaking:
        raise Problem(409, 'withdrawal_breaks_load', release_id=release_id, beats=breaking)
    return {'release_id': release_id, 'first_beat': frozen.first_beat,
            'last_beat': frozen.last_beat, 'beats': beats}
