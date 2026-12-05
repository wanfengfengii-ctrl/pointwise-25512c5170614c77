from station.air.load import read_air_run
from station.air.position import advance_air_position, read_air_position, require_next_air_beat
from station.air.receipts import AirReceipt, find_air_receipt, record_air_receipt
from station.air.withdrawal import pending_sources
from station.db import Deferred, Problem, transaction
from station.program.mix import OriginRef


def play_air_beat(connection, run_id, beat, request_id):
    with transaction(connection):
        previous = find_air_receipt(connection, request_id)
        if previous is not None:
            if (previous.run_id, previous.beat) != (run_id, beat):
                raise Problem(409, 'air_request_conflict', request_id=request_id)
            return previous
        require_next_air_beat(connection, run_id, beat)
        run = read_air_run(connection, run_id)
        loaded = run.edition.beat_at(beat)
        held = pending_sources(connection) & {origin.source_id for origin in loaded.origins}
        if held:
            raise Deferred({'status': 'pending', 'run_id': run_id, 'beat': beat,
                            'next_beat': read_air_position(connection, run_id),
                            'source_id': sorted(held)[-1]})
        refs = tuple(OriginRef(origin.source_id, origin.track, origin.beat, origin.offset)
                     for origin in loaded.origins)
        receipt = AirReceipt(request_id, run_id, run.edition.release_id, beat,
                             loaded.sample, refs, loaded.withdrawal_id,
                             loaded.frozen_sample if loaded.withdrawal_id is not None else None)
        record_air_receipt(connection, receipt)
        advance_air_position(connection, run_id, beat, run.edition.last_beat)
        return receipt
