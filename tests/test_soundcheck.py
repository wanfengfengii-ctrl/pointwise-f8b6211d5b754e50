import unittest
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

from station.db import Problem
from station.http import request_json
from station.soundcheck.service import classify, safe_with_peer
from station.soundcheck.store import SoundcheckState
from soundcheck_lab import SIDES, direct_room


class DirectRoom:
    """HTTP client over two station subprocesses with a direct peer link."""

    def __init__(self, urls):
        self.urls = urls

    def post(self, side, path, body):
        return request_json(self.urls[side], path, body)

    def get(self, side, path):
        return request_json(self.urls[side], path)

    def permit(self, side, request_id, target):
        return self.post(side, '/soundcheck/permits',
                         {'request_id': request_id, 'target': target})

    def apply(self, side, request_id, target):
        return self.post(side, '/soundcheck/apply',
                         {'request_id': request_id, 'target': target})

    def reconcile(self, side, request_id):
        return self.post(side, '/soundcheck/reconcile',
                         {'request_id': request_id})

    def state(self, side):
        return self.get(side, '/soundcheck')

    def levels(self):
        return [self.state(side)['actual'] for side in SIDES]

    def set_level(self, side, request_id, target):
        self.permit(side, request_id, target)
        receipt = self.apply(side, request_id, target)
        reconciled = self.reconcile(side, request_id)
        assert receipt == reconciled, (receipt, reconciled)
        return receipt


class CompatibilityTests(unittest.TestCase):
    def test_safety_predicate_matches_readme_example(self):
        state = SoundcheckState(70, 70)
        # Public desk asking for 95 while the host stays at -50.
        self.assertTrue(safe_with_peer(95, state, -50))
        # Host asking for 15 while the public desk could still arrive at 95:
        # the final sum 110 cannot be kept in range in either order.
        self.assertFalse(safe_with_peer(15, state, 95))
        # Host at 0 is safe against either possible public level.
        self.assertTrue(safe_with_peer(0, state, 70))
        self.assertTrue(safe_with_peer(0, state, 95))

    def test_classification_partial_compatibility_is_pending(self):
        state = SoundcheckState(70, 70)
        self.assertEqual(classify(15, state, frozenset({-50, 95})), 'pending')
        self.assertEqual(classify(0, state, frozenset({-50, 95})), 'granted')
        self.assertEqual(classify(100, state, frozenset({95, 100})), 'conflict')


class SoundcheckHttpTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        root = Path(self.stack.enter_context(
            TemporaryDirectory(prefix='soundcheck-room-')))
        self.room = DirectRoom(self.stack.enter_context(direct_room(root)))

    def test_initial_state_and_invalid_fields(self):
        for side in SIDES:
            self.assertEqual(self.room.state(side),
                             {'actual': 0, 'confirmed': 0, 'pending': None})
        for bad_target in (True, 101, -101, '70', 1.0):
            with self.assertRaises(Problem) as caught:
                self.room.permit('air', 'bad', bad_target)
            self.assertEqual(caught.exception.status, 400)
        with self.assertRaises(Problem) as caught:
            self.room.post('air', '/soundcheck/permits', {'request_id': 'x'})
        self.assertEqual(caught.exception.status, 400)
        with self.assertRaises(Problem) as caught:
            self.room.post('air', '/soundcheck/apply',
                           {'request_id': 'x', 'target': 0})
        self.assertEqual(caught.exception.status, 404)

    def test_unknown_references_and_parameter_changes_conflict(self):
        self.room.set_level('air', 'start-air', 70)
        self.room.set_level('monitor', 'start-mon', -50)
        with self.assertRaises(Problem) as caught:
            self.room.get('air', '/soundcheck/permits/missing')
        self.assertEqual(caught.exception.status, 404)
        with self.assertRaises(Problem) as caught:
            self.room.reconcile('air', 'missing')
        self.assertEqual(caught.exception.status, 404)
        self.room.permit('air', 'move', 30)
        with self.assertRaises(Problem) as caught:
            self.room.permit('air', 'move', 31)
        self.assertEqual(caught.exception.status, 409)
        with self.assertRaises(Problem) as caught:
            self.room.apply('air', 'move', 31)
        self.assertEqual(caught.exception.status, 409)

    def test_full_readme_cycle_with_reconciliation(self):
        self.room.set_level('air', 'air-start', 70)
        self.room.set_level('monitor', 'mon-start', -50)
        self.assertEqual(self.room.levels(), [70, -50])
        # Public 95 is granted; host 15 is only partially compatible -> 202.
        self.assertEqual(self.room.permit('air', 'air-95', 95)['permit'],
                         {'request_id': 'air-95', 'target': 95})
        with self.assertRaises(Problem) as caught:
            self.room.permit('monitor', 'mon-15', 15)
        self.assertEqual(caught.exception.status, 202)
        # Host 0 is safe against every possible public arrival.
        self.assertEqual(self.room.permit('monitor', 'mon-0', 0)['permit'],
                         {'request_id': 'mon-0', 'target': 0})
        self.assertEqual(self.room.levels(), [70, -50])
        first = self.room.apply('air', 'air-95', 95)
        self.assertEqual(first, {'request_id': 'air-95',
                                 'receipt_id': 'soundcheck-air-95',
                                 'previous': 70, 'actual': 95})
        second = self.room.apply('monitor', 'mon-0', 0)
        # Re-applying re-issues the identical receipt without moving the fader.
        self.assertEqual(self.room.apply('monitor', 'mon-0', 0), second)
        self.assertEqual(self.room.levels(), [95, 0])
        # Confirmed levels lag until the operator reconciles the receipts.
        self.assertEqual(self.room.state('air')['confirmed'], 70)
        self.assertEqual(self.room.reconcile('air', 'air-95'), first)
        self.assertEqual(self.room.state('air')['confirmed'], 95)
        self.assertEqual(self.room.reconcile('monitor', 'mon-0'), second)
        self.assertEqual(self.room.state('monitor')['confirmed'], 0)
        # The earlier host request is now a definite conflict under its own id.
        with self.assertRaises(Problem) as caught:
            self.room.permit('monitor', 'mon-15', 15)
        self.assertEqual(caught.exception.status, 409)

    def test_deterministic_conflict_returns_409(self):
        # Bring the host's confirmed level to 60 with no outstanding permit.
        self.room.set_level('monitor', 'mon-60', 60)
        # Public 50 plus the only possible host level 60 gives 110: a hard 409.
        with self.assertRaises(Problem) as caught:
            self.room.permit('air', 'air-50', 50)
        self.assertEqual(caught.exception.status, 409)
        # The rejected identifier never created a redeemable qualification.
        view = self.room.get('air', '/soundcheck/permits/air-50')
        self.assertIsNone(view['permit'])
        self.assertIsNone(view['receipt'])
        # Replaying the same conflicting request keeps returning 409.
        with self.assertRaises(Problem) as replayed:
            self.room.permit('air', 'air-50', 50)
        self.assertEqual(replayed.exception.status, 409)

    def test_one_outstanding_permit_per_desk(self):
        self.room.permit('air', 'first', 10)
        with self.assertRaises(Problem) as caught:
            self.room.permit('air', 'second', 20)
        self.assertEqual(caught.exception.status, 202)
        self.assertEqual(self.room.state('air')['pending'],
                         {'request_id': 'first', 'target': 10})
        # Replaying the granted request still returns the original permit.
        self.assertEqual(self.room.permit('air', 'first', 10)['permit'],
                         {'request_id': 'first', 'target': 10})

    def test_reconcile_requires_matching_change_evidence(self):
        self.room.permit('air', 'only', 40)
        with self.assertRaises(Problem) as caught:
            self.room.reconcile('air', 'only')
        self.assertEqual(caught.exception.status, 202)
        receipt = self.room.apply('air', 'only', 40)
        self.assertEqual(self.room.reconcile('air', 'only'), receipt)
        view = self.room.get('air', '/soundcheck/permits/only')
        self.assertEqual(view['permit'], {'request_id': 'only', 'target': 40})
        self.assertEqual(view['receipt'], receipt)
        self.assertIsNone(self.room.state('air')['pending'])
        # Reconciling again is a read-only replay with no further fader move.
        self.assertEqual(self.room.reconcile('air', 'only'), receipt)

    def test_offline_apply_then_reconcile_unblocks_peer(self):
        self.room.set_level('monitor', 'mon-start', -50)
        self.room.permit('monitor', 'm-zero', 0)
        with self.assertRaises(Problem) as caught:
            self.room.permit('air', 'a-negative', -70)
        self.assertEqual(caught.exception.status, 202)
        receipt = self.room.apply('monitor', 'm-zero', 0)
        # The actual fader moves, but the confirmed level stays at -50 until
        # the operator reconciles the receipt.
        self.assertEqual(self.room.state('monitor')['actual'], 0)
        self.assertEqual(self.room.state('monitor')['confirmed'], -50)
        self.assertEqual(self.room.reconcile('monitor', 'm-zero'), receipt)
        self.assertEqual(self.room.state('monitor')['confirmed'], 0)
        # The waiting public request can now be completed under its own id.
        self.assertEqual(self.room.permit('air', 'a-negative', -70)['permit'],
                         {'request_id': 'a-negative', 'target': -70})
        air_receipt = self.room.apply('air', 'a-negative', -70)
        self.room.reconcile('air', 'a-negative')
        self.assertEqual(self.room.levels(), [-70, 0])
        self.assertEqual(air_receipt['previous'], 0)


if __name__ == '__main__':
    unittest.main()
