"""SQLite-backed bookkeeping for the co-located soundcheck room."""
import time
from dataclasses import dataclass

from station.db import Problem, transaction

LEVEL_MIN = -100
LEVEL_MAX = 100
LOCK_LEASE_SECONDS = 3.0
OUTCOME_PENDING = 'pending'
OUTCOME_GRANTED = 'granted'
OUTCOME_CONFLICT = 'conflict'


@dataclass(frozen=True)
class SoundcheckState:
    actual: int
    confirmed: int

    def as_dict(self):
        return {'actual': self.actual, 'confirmed': self.confirmed}


@dataclass(frozen=True)
class SoundcheckRequest:
    request_id: str
    target: int
    outcome: str
    receipt_id: str | None
    previous: int | None
    actual: int | None
    reconciled: bool


def target_level(value):
    # bool is a subclass of int and must never pass as a level.
    if type(value) is not int or not LEVEL_MIN <= value <= LEVEL_MAX:
        raise Problem(400, 'invalid_target', field='target')
    return value


def init_soundcheck(connection):
    connection.execute('''
        CREATE TABLE IF NOT EXISTS soundcheck_state (
            id INTEGER PRIMARY KEY NOT NULL CHECK (id = 1),
            actual INTEGER NOT NULL CHECK (actual BETWEEN -100 AND 100),
            confirmed INTEGER NOT NULL CHECK (confirmed BETWEEN -100 AND 100)
        )
    ''')
    connection.execute('INSERT OR IGNORE INTO soundcheck_state VALUES (1, 0, 0)')
    connection.execute('''
        CREATE TABLE IF NOT EXISTS soundcheck_requests (
            request_id TEXT PRIMARY KEY NOT NULL,
            target INTEGER NOT NULL CHECK (target BETWEEN -100 AND 100),
            outcome TEXT NOT NULL CHECK (outcome IN ('pending', 'granted', 'conflict')),
            receipt_id TEXT,
            previous INTEGER,
            actual INTEGER,
            reconciled INTEGER NOT NULL DEFAULT 0
        )
    ''')
    connection.execute('''
        CREATE TABLE IF NOT EXISTS soundcheck_lock (
            id INTEGER PRIMARY KEY NOT NULL CHECK (id = 1),
            holder TEXT,
            expires_at REAL
        )
    ''')
    connection.execute('INSERT OR IGNORE INTO soundcheck_lock VALUES (1, NULL, NULL)')


def acquire_local_lock(connection, holder, *, wait_seconds=2.0):
    """Take the process-wide coordination lock for this desk's database."""
    deadline = time.monotonic() + wait_seconds
    while True:
        with transaction(connection):
            row = connection.execute(
                'SELECT holder, expires_at FROM soundcheck_lock WHERE id = 1').fetchone()
            now = time.monotonic()
            stale = row['holder'] is not None and row['expires_at'] <= now
            if row['holder'] is None or row['holder'] == holder or stale:
                connection.execute(
                    'UPDATE soundcheck_lock SET holder = ?, expires_at = ? WHERE id = 1',
                    (holder, now + LOCK_LEASE_SECONDS))
                return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


def release_local_lock(connection, holder):
    with transaction(connection):
        row = connection.execute(
            'SELECT holder FROM soundcheck_lock WHERE id = 1').fetchone()
        if row['holder'] == holder:
            connection.execute(
                'UPDATE soundcheck_lock SET holder = NULL, expires_at = NULL WHERE id = 1')


def read_state(connection):
    row = connection.execute('SELECT actual, confirmed FROM soundcheck_state WHERE id = 1').fetchone()
    return SoundcheckState(row['actual'], row['confirmed'])


def find_request(connection, request_id):
    row = connection.execute(
        'SELECT request_id, target, outcome, receipt_id, previous, actual, reconciled '
        'FROM soundcheck_requests WHERE request_id = ?', (request_id,)).fetchone()
    if row is None:
        return None
    return SoundcheckRequest(row['request_id'], row['target'], row['outcome'],
                             row['receipt_id'], row['previous'], row['actual'],
                             bool(row['reconciled']))


def get_request(connection, request_id):
    record = find_request(connection, request_id)
    if record is None:
        raise Problem(404, 'unknown_soundcheck_request', request_id=request_id)
    return record


def find_outstanding(connection):
    row = connection.execute('''
        SELECT request_id, target, outcome, receipt_id, previous, actual, reconciled
        FROM soundcheck_requests
        WHERE outcome = ? AND reconciled = 0
        ORDER BY rowid LIMIT 1
    ''', (OUTCOME_GRANTED,)).fetchone()
    if row is None:
        return None
    return SoundcheckRequest(row['request_id'], row['target'], row['outcome'],
                             row['receipt_id'], row['previous'], row['actual'],
                             bool(row['reconciled']))


def upsert_outcome(connection, request_id, target, outcome):
    connection.execute('''
        INSERT INTO soundcheck_requests(request_id, target, outcome)
        VALUES (?, ?, ?)
        ON CONFLICT(request_id) DO UPDATE SET
            target = excluded.target,
            outcome = excluded.outcome
    ''', (request_id, target, outcome))


def settle_permit(connection, request_id, target, outcome):
    with transaction(connection):
        record = find_request(connection, request_id)
        if record is not None and record.outcome != OUTCOME_PENDING:
            # A concurrent request already settled this identifier; keep that decision.
            return record
        upsert_outcome(connection, request_id, target, outcome)
        return get_request(connection, request_id)


def apply_target(connection, request_id, target):
    with transaction(connection):
        record = get_request(connection, request_id)
        if record.target != target:
            raise Problem(409, 'soundcheck_target_conflict', request_id=request_id)
        if record.outcome != OUTCOME_GRANTED:
            raise Problem(409, 'soundcheck_permit_not_granted', request_id=request_id)
        if record.receipt_id is not None:
            # Idempotent replay: re-issue the same receipt and leave the fader alone.
            return _receipt_dict(record)
        state = read_state(connection)
        receipt_id = f'soundcheck-{request_id}'
        connection.execute('''
            UPDATE soundcheck_requests
            SET receipt_id = ?, previous = ?, actual = ?
            WHERE request_id = ?
        ''', (receipt_id, state.actual, target, request_id))
        connection.execute('UPDATE soundcheck_state SET actual = ? WHERE id = 1', (target,))
        return {
            'request_id': request_id,
            'receipt_id': receipt_id,
            'previous': state.actual,
            'actual': target,
        }


def reconcile_request(connection, request_id):
    with transaction(connection):
        record = get_request(connection, request_id)
        if record.outcome != OUTCOME_GRANTED or record.receipt_id is None:
            # No evidence of the matching local change yet.
            raise Problem(202, 'soundcheck_change_unverified', request_id=request_id)
        if not record.reconciled:
            connection.execute('''
                UPDATE soundcheck_state SET confirmed = ? WHERE id = 1
            ''', (record.actual,))
            connection.execute('''
                UPDATE soundcheck_requests SET reconciled = 1 WHERE request_id = ?
            ''', (request_id,))
        # Idempotent replay returns the stored receipt without moving the fader again.
        return _receipt_dict(record)


def _receipt_dict(record):
    return {
        'request_id': record.request_id,
        'receipt_id': record.receipt_id,
        'previous': record.previous,
        'actual': record.actual,
    }


def permit_view(record):
    if record is None or record.outcome != OUTCOME_GRANTED:
        return None
    return {'request_id': record.request_id, 'target': record.target}


def soundcheck_overview(connection):
    state = read_state(connection).as_dict()
    outstanding = find_outstanding(connection)
    if outstanding is None:
        state['pending'] = None
    else:
        state['pending'] = {'request_id': outstanding.request_id, 'target': outstanding.target}
    return state
