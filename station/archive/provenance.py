from dataclasses import dataclass

from station.air.load import AirRun
from station.air.receipts import AirReceipt
from station.db import Problem
from station.program.mix import clamp_public_sample
from station.program.releases import read_release
from station.sources.readback import read_source_origin


@dataclass(frozen=True)
class OriginUse:
    source_id: str
    track: str
    beat: int
    offset: int
    source_sample: int
    request_id: str


def verify_air_origins(connection, run: AirRun, receipts: tuple[AirReceipt, ...]):
    """Check each receipt against the frozen release and its recorded origins."""
    frozen = read_release(connection, run.edition.release_id)
    if (frozen.first_beat, frozen.last_beat) != (run.edition.first_beat, run.edition.last_beat):
        raise Problem(409, 'public_release_mismatch', release_id=frozen.release_id)
    if len(receipts) != len(frozen.beats):
        raise Problem(409, 'public_playback_mismatch', run_id=run.run_id)
    uses = []
    for frozen_beat, receipt in zip(frozen.beats, receipts, strict=True):
        if receipt.beat != frozen_beat.beat:
            raise Problem(409, 'public_playback_mismatch', run_id=run.run_id)
        recorded = []
        for origin in receipt.origins:
            found = read_source_origin(connection, origin.source_id, origin.track, receipt.beat)
            if found is None or origin.beat != receipt.beat or found.offset != origin.offset:
                raise Problem(409, 'unverified_source_origin', source_id=origin.source_id,
                              beat=receipt.beat)
            recorded.append(found.sample)
        expected_sample = clamp_public_sample(sum(recorded))
        if receipt.sample != expected_sample:
            raise Problem(409, 'public_origin_mismatch', beat=receipt.beat)
        if receipt.withdrawal_id is not None:
            if receipt.original_sample != frozen_beat.sample:
                raise Problem(409, 'public_origin_mismatch', beat=receipt.beat)
        else:
            if receipt.sample != frozen_beat.sample:
                raise Problem(409, 'public_origin_mismatch', beat=receipt.beat)
            remaining = {(origin.source_id, origin.track, origin.beat, origin.offset)
                         for origin in receipt.origins}
            frozen_set = {(origin.source_id, origin.track, origin.beat, origin.offset)
                          for origin in frozen_beat.origins}
            if remaining != frozen_set:
                raise Problem(409, 'public_origin_mismatch', beat=receipt.beat)
        for origin, source_sample in zip(receipt.origins, recorded, strict=True):
            uses.append(OriginUse(origin.source_id, origin.track, origin.beat, origin.offset,
                                  source_sample, receipt.request_id))
    return tuple(uses)
