from dataclasses import dataclass, replace

from station.db import Problem
from station.program.mix import clamp_public_sample


def clamp(sample):
    return clamp_public_sample(sample)


@dataclass(frozen=True)
class EditionOrigin:
    source_id: str
    track: str
    beat: int
    offset: int
    sample: int

    @classmethod
    def from_dict(cls, payload):
        return cls(payload['source_id'], payload['track'], payload['beat'],
                   payload['offset'], payload['sample'])

    def as_stored(self):
        return {'source_id': self.source_id, 'track': self.track, 'beat': self.beat,
                'offset': self.offset, 'sample': self.sample}

    def ref(self):
        return {'source_id': self.source_id, 'track': self.track,
                'beat': self.beat, 'offset': self.offset}


@dataclass(frozen=True)
class EditionBeat:
    beat: int
    sample: int
    origins: tuple[EditionOrigin, ...]
    frozen_sample: int
    withdrawal_id: str | None = None

    @classmethod
    def from_dict(cls, payload):
        return cls(payload['beat'], payload['sample'],
                   tuple(EditionOrigin.from_dict(item) for item in payload['origins']),
                   payload['frozen_sample'], payload.get('withdrawal_id'))

    def as_stored(self):
        payload = {'beat': self.beat, 'sample': self.sample,
                   'frozen_sample': self.frozen_sample,
                   'origins': [origin.as_stored() for origin in self.origins]}
        if self.withdrawal_id is not None:
            payload['withdrawal_id'] = self.withdrawal_id
        return payload

    def receipt_view(self):
        payload = {'beat': self.beat, 'sample': self.sample,
                   'origins': [origin.ref() for origin in self.origins]}
        if self.withdrawal_id is not None:
            payload['withdrawal_id'] = self.withdrawal_id
            payload['original_sample'] = self.frozen_sample
        return payload

    def source_ids(self):
        return {origin.source_id for origin in self.origins}

    def reduced(self, source_ids):
        kept = [origin for origin in self.origins if origin.source_id not in source_ids]
        return clamp(sum(origin.sample for origin in kept))

    def without(self, source_ids, request_id):
        kept = tuple(origin for origin in self.origins if origin.source_id not in source_ids)
        return replace(self, origins=kept, sample=clamp(sum(item.sample for item in kept)),
                       withdrawal_id=request_id)


@dataclass(frozen=True)
class Edition:
    release_id: str
    first_beat: int
    last_beat: int
    beats: tuple[EditionBeat, ...]

    @classmethod
    def from_dict(cls, payload):
        return cls(payload['release_id'], payload['first_beat'], payload['last_beat'],
                   tuple(EditionBeat.from_dict(beat) for beat in payload['beats']))

    def as_stored(self):
        return {'release_id': self.release_id, 'first_beat': self.first_beat,
                'last_beat': self.last_beat,
                'beats': [beat.as_stored() for beat in self.beats]}

    def beat_at(self, beat):
        if not self.first_beat <= beat <= self.last_beat:
            raise Problem(404, 'unknown_loaded_air_beat', release_id=self.release_id, beat=beat)
        return self.beats[beat - self.first_beat]

    def unplayed(self, next_beat):
        if next_beat is None:
            return ()
        return tuple(beat for beat in self.beats if beat.beat >= next_beat)

    def blocking(self, source_id, next_beat):
        blocked = []
        for beat in self.unplayed(next_beat):
            if source_id in beat.source_ids() and beat.reduced({source_id}) != beat.sample:
                blocked.append(beat.beat)
        return blocked

    def apply(self, source_id, request_id, next_beat):
        beats = []
        for beat in self.beats:
            if next_beat is not None and beat.beat < next_beat:
                beats.append(beat)
            elif source_id in beat.source_ids():
                beats.append(beat.without({source_id}, request_id))
            else:
                beats.append(beat)
        return replace(self, beats=tuple(beats))

    def pending_hit(self, source_ids, next_beat):
        for beat in self.unplayed(next_beat):
            present = beat.source_ids() & set(source_ids)
            if present:
                return sorted(present)[-1], beat.beat
        return None
