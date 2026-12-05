from station.air.load import init_air_loads, load_air_run, read_air_run
from station.air.playback import play_air_beat
from station.air.position import init_air_positions, read_air_position
from station.air.receipts import init_air_receipts, list_air_receipts
from station.air.withdrawal import (
    init_air_withdrawals, set_level, snapshot, withdraw,
)
from station.db import Problem, beat_number, identifier, open_database, transaction
from station.http import JsonHandler, StationServer
from station.program.service import ProgramClient


class AirHTTPHandler(JsonHandler):
    def dispatch(self, method, parts, body):
        with open_database(self.server.database) as connection:
            match (method, *parts):
                case ('POST', 'air-loads'):
                    run_id = identifier(body.get('run_id'), 'run_id')
                    release_id = identifier(body.get('release_id'), 'release_id')
                    edition = self.server.configuration.get_air_edition(release_id)
                    return load_air_run(connection, run_id, edition)
                case ('POST', 'air-plays'):
                    run_id = identifier(body.get('run_id'), 'run_id')
                    beat = beat_number(body.get('beat'))
                    request_id = identifier(body.get('request_id'), 'request_id')
                    return play_air_beat(connection, run_id, beat, request_id)
                case ('GET', 'air-runs', run_id):
                    return read_air_run(connection, identifier(run_id, 'run_id')).edition.as_shown()
                case ('GET', 'air-runs', run_id, 'position'):
                    return {'next_beat': read_air_position(connection, identifier(run_id, 'run_id'))}
                case ('GET', 'air-runs', run_id, 'receipts'):
                    run_id = identifier(run_id, 'run_id')
                    read_air_position(connection, run_id)
                    return {'receipts': [item.as_dict()
                                         for item in list_air_receipts(connection, run_id)]}
                case ('GET', 'withdrawal-snapshot'):
                    return snapshot(connection)
                case ('POST', 'air-levels'):
                    entries = body.get('level')
                    if not isinstance(entries, list):
                        raise Problem(400, 'level_required')
                    set_level(connection, entries)
                    return {'level': entries}
                case ('POST', 'air-withdrawals'):
                    source_id = identifier(body.get('source_id'), 'source_id')
                    request_id = identifier(body.get('request_id'), 'request_id')
                    return withdraw(connection, source_id, request_id)
                case _:
                    raise Problem(404, 'unknown_endpoint')


def init_air_database(database):
    with open_database(database) as connection, transaction(connection):
        init_air_loads(connection)
        init_air_positions(connection)
        init_air_receipts(connection)
        init_air_withdrawals(connection)


def serve_air(database, program_url, port=0, *, handler=AirHTTPHandler):
    program = ProgramClient(program_url)
    init_air_database(database)
    server = StationServer(port, handler, database, program)
    try:
        program.register_air_station(server.url)
    except Problem:
        pass
    seed_withdrawal_level(database, program)
    return server


def seed_withdrawal_level(database, program):
    try:
        entries = program.get_air_level()
    except Problem:
        return
    with open_database(database) as connection:
        set_level(connection, entries)
