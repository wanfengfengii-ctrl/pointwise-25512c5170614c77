from station.program.mix import clamp_public_sample


def adjusted_beats(frozen_beats, withdrawn_sources, recorded):
    """Build air-ready beats from a frozen release under settled withdrawals.

    `withdrawn_sources` maps source_id -> request_id. `recorded` maps
    (track, beat) -> sample for every source coordinate used by the release.
    Each beat keeps per-origin amplitudes so air can later remove a block and
    re-sum it at the same instant.
    """
    beats = []
    breaking = []
    for beat in frozen_beats:
        origins = [{'source_id': origin.source_id, 'track': origin.track,
                    'beat': origin.beat, 'offset': origin.offset,
                    'sample': recorded[(origin.track, origin.beat)]}
                   for origin in beat.origins]
        present = {origin['source_id'] for origin in origins} & set(withdrawn_sources)
        kept = [origin for origin in origins if origin['source_id'] not in withdrawn_sources]
        sample = clamp_public_sample(sum(origin['sample'] for origin in kept))
        affected = bool(present)
        if affected and sample != beat.sample:
            breaking.append(beat.beat)
        payload = {'beat': beat.beat, 'sample': sample, 'origins': kept,
                   'frozen_sample': beat.sample}
        if affected:
            payload['withdrawal_id'] = withdrawn_sources[sorted(present)[-1]]
        beats.append(payload)
    return beats, breaking


def frozen_origin_samples(connection, frozen):
    from station.sources.readback import read_source_samples
    required = {(origin.track, origin.beat) for beat in frozen.beats for origin in beat.origins}
    recorded = read_source_samples(connection, required)
    return {key: item.sample for key, item in recorded.items()}
