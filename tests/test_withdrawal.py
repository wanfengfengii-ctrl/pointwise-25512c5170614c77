from concurrent.futures import ThreadPoolExecutor

from station.db import Deferred, Problem
from tests.support import StationCase, origin_ids
from tests.withdrawal_rehearsal import (
    intercept_http, prepare_withdrawal_recordings,
)


class WithdrawalTests(StationCase):
    def test_blocked_then_settled_across_two_runs(self):
        station = self.station
        editions = prepare_withdrawal_recordings(station)
        release_id = editions['both']
        station.load_air(release_id, 'r')
        station.load_air(release_id, 's')
        first_r = station.air_play(1, 'r-1', 'r')
        with self.expect_problem(409, 'source_withdrawal_rejected',
                                 request_id='w1', blocked=[{'run_id': 's', 'beat': 1}]):
            station.program.post('/source-withdrawals', {'request_id': 'w1', 'source_id': 'a'})
        with self.assertRaises(Problem) as caught:
            station.program.get('/source-withdrawals/w1')
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.payload['status'], 'rejected')
        first_s = station.air_play(1, 's-1', 's')
        self.assertEqual([first_r['sample'], first_s['sample']], [50, 50])
        self.assertEqual(origin_ids(first_s), ['a', 'b'])
        settled = station.program.post('/source-withdrawals', {'request_id': 'w2', 'source_id': 'a'})
        self.assertEqual(settled, {'request_id': 'w2', 'source_id': 'a', 'status': 'withdrawn'})
        for run_id in ('r', 's'):
            second = station.air_play(2, f'{run_id}-2', run_id)
            self.assertEqual(second['sample'], 100)
            self.assertEqual(origin_ids(second), ['b'])
            self.assertEqual(second['withdrawal_id'], 'w2')
            self.assertEqual(second['original_sample'], 100)
        station.closeout('close-r', 'r')
        report_id = station.closeout('close-s', 's')
        uses = station.archive.get(f'/reports/{report_id}/origins/a')['uses']
        self.assertEqual([item['beat'] for item in uses], [1])
        other_report = station.archive.get('/reports/close-r')
        self.assertEqual([item['sample'] for item in other_report['public_receipts']], [50, 100])

    def test_old_reference_replay_keeps_original_receipt(self):
        station = self.station
        editions = prepare_withdrawal_recordings(station)
        release_id = editions['both']
        station.load_air(release_id, 'r')
        station.load_air(release_id, 's')
        kept = station.air_play(1, 'r-1', 'r')
        station.air_play(1, 's-1', 's')
        station.program.post('/source-withdrawals', {'request_id': 'w2', 'source_id': 'a'})
        self.assertEqual(station.air_play(1, 'r-1', 'r'), kept)
        self.assertEqual(kept['sample'], 50)
        self.assertEqual(origin_ids(kept), ['a', 'b'])

    def test_new_release_and_old_reference_load(self):
        station = self.station
        editions = prepare_withdrawal_recordings(station)
        release_id = editions['both']
        station.load_air(release_id, 'r')
        station.load_air(release_id, 's')
        station.air_play(1, 'r-1', 'r')
        station.air_play(1, 's-1', 's')
        station.program.post('/source-withdrawals', {'request_id': 'w2', 'source_id': 'a'})
        with self.expect_problem(409, 'source_withdrawn', source_id='a', track='A', beat=1):
            station.program.post('/releases', {'request_id': 'rel2', 'revision_id': 'both'})
        with self.expect_problem(409, 'withdrawal_breaks_load', release_id=release_id, beats=[1]):
            station.load_air(release_id, 'fresh')
        with self.expect_problem(404, 'unknown_air_run'):
            station.air.get('/air-runs/fresh/position')
        saturated = editions['saturated']
        station.load_air(saturated, 'sat')
        self.assertEqual(station.air_play(2, 'sat-2', 'sat')['sample'], 100)
        other = editions['other']
        station.load_air(other, 'other')
        self.assertEqual(origin_ids(station.air_play(1, 'other-1', 'other')), ['b'])

    def test_pending_defers_play_and_load(self):
        station = self.station
        editions = prepare_withdrawal_recordings(station)
        release_id = editions['both']
        station.load_air(release_id, 'r')
        station.load_air(release_id, 's')
        station.air_play(1, 'r-1', 'r')
        station.air_play(1, 's-1', 's')
        with ThreadPoolExecutor(max_workers=1) as pool:
            with intercept_http(station.air.server, 'POST', '/air-withdrawals',
                                phase='request') as gate:
                future = pool.submit(station.program.post, '/source-withdrawals',
                                     {'request_id': 'w2', 'source_id': 'a'})
                gate.wait()
                for run_id in ('r', 's'):
                    with self.assertRaises(Deferred) as caught:
                        station.air.post('/air-plays', {'run_id': run_id, 'beat': 2,
                                                        'request_id': f'{run_id}-2'})
                    self.assertEqual(caught.exception.payload['status'], 'pending')
                    self.assertEqual(station.air.get(f'/air-runs/{run_id}/position')['next_beat'], 2)
                    with self.assertRaises(Deferred) as caught:
                        station.load_air(release_id, f'{run_id}-late')
                    self.assertEqual(caught.exception.payload['status'], 'pending')
                    with self.expect_problem(404, 'unknown_air_run'):
                        station.air.get(f'/air-runs/{run_id}-late')
                gate.release()
                settled = future.result(timeout=5)
                self.assertEqual(settled['status'], 'withdrawn')
        for run_id in ('r', 's'):
            self.assertEqual(station.air_play(2, f'{run_id}-2', run_id)['sample'], 100)


class LostReplyTests(StationCase):
    def test_withdrawal_lost_reply_recover_by_get(self):
        station = self.station
        editions = prepare_withdrawal_recordings(station)
        release_id = editions['both']
        station.load_air(release_id, 'r')
        station.load_air(release_id, 's')
        station.air_play(1, 'r-1', 'r')
        station.air_play(1, 's-1', 's')
        with ThreadPoolExecutor(max_workers=1) as pool:
            with intercept_http(station.air.server, 'POST', '/air-withdrawals',
                                phase='response', status=200) as gate:
                future = pool.submit(station.program.post, '/source-withdrawals',
                                     {'request_id': 'w2', 'source_id': 'a'})
                gate.wait()
                gate.drop()
                with self.assertRaises(Deferred) as caught:
                    future.result(timeout=5)
                self.assertEqual(caught.exception.payload['status'], 'pending')
        self.assertEqual(station.program.get('/source-withdrawals/w2')['status'], 'withdrawn')
        self.assertEqual(station.air_play(2, 'r-2', 'r')['sample'], 100)


class ConflictTests(StationCase):
    def test_request_id_conflicts_and_unknowns(self):
        station = self.station
        editions = prepare_withdrawal_recordings(station)
        release_id = editions['both']
        station.load_air(release_id, 'r')
        station.load_air(release_id, 's')
        station.air_play(1, 'r-1', 'r')
        station.air_play(1, 's-1', 's')
        station.program.post('/source-withdrawals', {'request_id': 'w2', 'source_id': 'a'})
        self.assertEqual(station.program.get('/source-withdrawals/w2')['status'], 'withdrawn')
        with self.expect_problem(409, 'withdrawal_request_conflict'):
            station.program.post('/source-withdrawals', {'request_id': 'w2', 'source_id': 'b'})
        with self.expect_problem(409, 'source_withdrawal_conflict', withdrawal_id='w2'):
            station.program.post('/source-withdrawals', {'request_id': 'w3', 'source_id': 'a'})
        with self.expect_problem(404, 'unknown_withdrawal'):
            station.program.get('/source-withdrawals/absent')
        with self.expect_problem(404, 'unknown_source'):
            station.program.post('/source-withdrawals', {'request_id': 'w4', 'source_id': 'nope'})

    def test_rejected_attempt_does_not_occupy_source(self):
        station = self.station
        editions = prepare_withdrawal_recordings(station)
        release_id = editions['both']
        station.load_air(release_id, 'r')
        station.load_air(release_id, 's')
        station.air_play(1, 'r-1', 'r')
        with self.expect_problem(409, 'source_withdrawal_rejected', blocked=[{'run_id': 's', 'beat': 1}]):
            station.program.post('/source-withdrawals', {'request_id': 'w1', 'source_id': 'a'})
        station.air_play(1, 's-1', 's')
        self.assertEqual(
            station.program.post('/source-withdrawals', {'request_id': 'w2', 'source_id': 'a'})['status'],
            'withdrawn')
        with self.assertRaises(Problem) as caught:
            station.program.get('/source-withdrawals/w1')
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.payload['status'], 'rejected')


class OfflineAirTests(StationCase):
    def test_equal_sound_removal_settles_while_air_down(self):
        station = self.station
        station.program.post('/tracks', {'track': 'Z'})
        station.record('Z', 'silent', 1, [0, 0])
        station.revision('zrev', ['Z'], 1, 2)
        release_id = station.release('zrev', 'zrel')
        station.load_air(release_id, 'zrun')
        station.air.stop()
        self.assertEqual(
            station.program.post('/source-withdrawals',
                                 {'request_id': 'zw', 'source_id': 'silent'})['status'],
            'withdrawn')
        station.reopen_air()
        self.assertEqual(station.air_play(1, 'z1', 'zrun')['withdrawal_id'], 'zw')

    def test_unequal_removal_stays_pending_while_air_down(self):
        station = self.station
        editions = prepare_withdrawal_recordings(station)
        release_id = editions['both']
        station.load_air(release_id, 'r')
        station.air_play(1, 'r-1', 'r')
        station.air.stop()
        with self.assertRaises(Deferred) as caught:
            station.program.post('/source-withdrawals',
                                 {'request_id': 'w2', 'source_id': 'a'})
        self.assertEqual(caught.exception.payload['status'], 'pending')
        station.reopen_air()
        self.assertEqual(station.program.get('/source-withdrawals/w2')['status'], 'withdrawn')
        self.assertEqual(station.air_play(2, 'r-2', 'r')['sample'], 100)
