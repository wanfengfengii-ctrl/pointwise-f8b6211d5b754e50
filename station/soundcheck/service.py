"""HTTP endpoints and peer coordination for the soundcheck room."""
import time
import uuid
from urllib.parse import urlsplit

from station.db import Problem, identifier, json_object, open_database
from station.http import request_json
from station.soundcheck import store
from station.soundcheck.store import (
    LEVEL_MAX,
    LEVEL_MIN,
    OUTCOME_CONFLICT,
    OUTCOME_GRANTED,
    OUTCOME_PENDING,
    target_level,
)


class SoundcheckPeer:
    """Client view of the other desk in the same soundcheck room."""

    def __init__(self, base_url=None):
        self.base_url = self._validate(base_url)

    @staticmethod
    def _validate(base_url):
        if base_url is None:
            return None
        parsed = urlsplit(base_url)
        if (parsed.scheme != 'http' or parsed.hostname != '127.0.0.1' or not parsed.port
                or parsed.username is not None or parsed.path not in ('', '/')
                or parsed.query or parsed.fragment):
            raise ValueError('soundcheck peer URL must be http://127.0.0.1:<port>')
        return f'http://127.0.0.1:{parsed.port}'

    def possible_levels(self):
        """Return ``None`` when the peer cannot be consulted, else its possible actuals."""
        if self.base_url is None:
            return None
        try:
            overview = request_json(self.base_url, '/soundcheck')
        except Problem:
            return None
        try:
            levels = {_overview_level(overview, 'actual'),
                      _overview_level(overview, 'confirmed')}
            pending = overview['pending']
            if pending is not None:
                levels.add(target_level(pending.get('target')))
        except (TypeError, KeyError, Problem) as invalid:
            raise Problem(502, 'invalid_service_response') from invalid
        return frozenset(levels)

    def lock(self, holder):
        """Acquire the peer coordination lock; ``None`` means busy/unavailable."""
        if self.base_url is None:
            return None
        try:
            return request_json(self.base_url, '/soundcheck/lock', {'holder': holder})
        except Problem as problem:
            # 202 means the peer is currently coordinating another request.
            if problem.status in (202, 503):
                return None
            raise

    def unlock(self, holder):
        if self.base_url is None:
            return
        try:
            request_json(self.base_url, '/soundcheck/unlock', {'holder': holder})
        except Problem:
            # The lease expires automatically; a failed release is not fatal.
            pass


def _overview_level(overview, key):
    return target_level(overview[key])


class StationConfig:
    """Configuration object exposing program and soundcheck collaborators."""

    def __init__(self, program, peer):
        self.program = program
        self.peer = peer

    def get_public_release(self, release_id):
        return self.program.get_public_release(release_id)

    def get_public_beat(self, release_id, beat):
        return self.program.get_public_beat(release_id, beat)


def in_range(value):
    return LEVEL_MIN <= value <= LEVEL_MAX


def safe_with_peer(target, state, peer_level):
    """Whether ``target`` can be reconciled while the peer may arrive at ``peer_level``.

    The final confirmed sum must stay inside the signed range, and at least one
    reconciliation order must keep every intermediate sum inside that range.
    """
    if not in_range(target + peer_level):
        return False
    return in_range(state.actual + peer_level) or in_range(target + state.confirmed)


def classify(target, state, peer_levels):
    if all(safe_with_peer(target, state, level) for level in peer_levels):
        return OUTCOME_GRANTED
    if any(safe_with_peer(target, state, level) for level in peer_levels):
        return OUTCOME_PENDING
    return OUTCOME_CONFLICT


def request_identifier(body):
    return identifier(body.get('request_id'), 'request_id')


def issue_permit(connection, peer, body):
    json_object(body)
    request_id = request_identifier(body)
    target = target_level(body.get('target'))
    existing = store.find_request(connection, request_id)
    if existing is not None:
        if existing.target != target:
            raise Problem(409, 'soundcheck_target_conflict', request_id=request_id)
        if existing.outcome == OUTCOME_CONFLICT:
            raise Problem(409, 'soundcheck_request_conflict', request_id=request_id)
        if existing.outcome == OUTCOME_GRANTED:
            # Re-claim the original permit even if the current desk no longer qualifies.
            return {'permit': store.permit_view(existing)}
        # A pending application continues with the same identifier and parameters.
    elif store.find_outstanding(connection) is not None:
        # One desk holds at most one redeemable permit at a time.
        raise Problem(202, 'soundcheck_permit_held', request_id=request_id)

    outcome = _coordinated_outcome(connection, peer, target)
    record = store.settle_permit(connection, request_id, target, outcome)
    if outcome == OUTCOME_CONFLICT:
        raise Problem(409, 'soundcheck_request_conflict', request_id=request_id)
    if outcome == OUTCOME_PENDING:
        raise Problem(202, 'soundcheck_undetermined', request_id=request_id, target=target)
    return {'permit': store.permit_view(record)}


def _coordinated_outcome(connection, peer, target):
    """Take local then peer locks, backing off to break symmetric contention."""
    holder = uuid.uuid4().hex
    for attempt in range(4):
        if not store.acquire_local_lock(connection, holder, wait_seconds=0.5):
            time.sleep(0.1 * (attempt + 1))
            continue
        token = peer.lock(holder)
        if token is None:
            # Release the local lock so the peer can complete its own decision.
            store.release_local_lock(connection, holder)
            time.sleep(0.1 * (attempt + 1))
            continue
        try:
            peer_levels = peer.possible_levels()
            if peer_levels is None:
                return OUTCOME_PENDING
            return classify(target, store.read_state(connection), peer_levels)
        finally:
            peer.unlock(holder)
            store.release_local_lock(connection, holder)
    # The peer never became coordinable: the result cannot be determined.
    return OUTCOME_PENDING


def apply_change(connection, body):
    json_object(body)
    request_id = request_identifier(body)
    target = target_level(body.get('target'))
    return store.apply_target(connection, request_id, target)


def reconcile_change(connection, body):
    json_object(body)
    request_id = request_identifier(body)
    return store.reconcile_request(connection, request_id)


def read_permit(connection, request_id):
    record = store.get_request(connection, identifier(request_id, 'request_id'))
    return {
        'permit': store.permit_view(record),
        'receipt': store._receipt_dict(record) if record.receipt_id is not None else None,
    }


def take_lock(connection, body):
    json_object(body)
    holder = identifier(body.get('holder'), 'holder')
    if store.acquire_local_lock(connection, holder):
        return 200, {'holder': holder}
    return 202, {'error': 'soundcheck_coordination_busy'}


def drop_lock(connection, body):
    json_object(body)
    holder = identifier(body.get('holder'), 'holder')
    store.release_local_lock(connection, holder)
    return 200, {'holder': holder}


def soundcheck_dispatch(handler, method, parts, body):
    peer = handler.server.configuration.peer
    with open_database(handler.server.database) as connection:
        match (method, *parts):
            case ('POST', 'soundcheck', 'permits'):
                return issue_permit(connection, peer, body)
            case ('POST', 'soundcheck', 'apply'):
                return apply_change(connection, body)
            case ('POST', 'soundcheck', 'reconcile'):
                return reconcile_change(connection, body)
            case ('POST', 'soundcheck', 'lock'):
                return take_lock(connection, body)
            case ('POST', 'soundcheck', 'unlock'):
                return drop_lock(connection, body)
            case ('GET', 'soundcheck'):
                return store.soundcheck_overview(connection)
            case ('GET', 'soundcheck', 'permits', request_id):
                return read_permit(connection, request_id)
            case _:
                return None
