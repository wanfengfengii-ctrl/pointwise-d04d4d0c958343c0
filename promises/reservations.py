import json
from dataclasses import dataclass

from promises.obligations import record_fulfillment
from service import RuleError, encode, fields, identifier, units


@dataclass(frozen=True)
class Reservation:
    kind: str
    source_id: str
    session: str
    amount: int
    funds: tuple[str, ...]
    allocations: dict
    settled: bool = False


def initialize_reservations(db):
    db.execute('''CREATE TABLE IF NOT EXISTS reservations (
        kind TEXT NOT NULL, source_id TEXT NOT NULL, session TEXT NOT NULL, amount INTEGER NOT NULL,
        funds TEXT NOT NULL, allocations TEXT NOT NULL, settled INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (kind, source_id)
    )''')
    db.execute('''CREATE UNIQUE INDEX IF NOT EXISTS one_unsettled_voucher ON reservations(session)
        WHERE kind = 'voucher' AND settled = 0''')
    db.execute('CREATE INDEX IF NOT EXISTS reservations_session ON reservations(session, settled)')
    db.execute('''CREATE TABLE IF NOT EXISTS confirmed_postings (
        request_id TEXT PRIMARY KEY, session TEXT NOT NULL, sequence INTEGER NOT NULL UNIQUE,
        kind TEXT NOT NULL, source_id TEXT NOT NULL, receipt TEXT NOT NULL,
        UNIQUE (kind, source_id), FOREIGN KEY (kind, source_id) REFERENCES reservations(kind, source_id)
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS confirmed_session ON confirmed_postings(session, sequence)')


def _reservation(row):
    if row is None:
        return None
    return Reservation(row['kind'], row['source_id'], row['session'], row['amount'],
                       tuple(json.loads(row['funds'])), json.loads(row['allocations']), bool(row['settled']))


def get_reservation(db, kind, source_id):
    row = db.execute('SELECT * FROM reservations WHERE kind = ? AND source_id = ?', (kind, source_id)).fetchone()
    return _reservation(row)


def list_reservations(db, session):
    rows = db.execute('''SELECT * FROM reservations WHERE session = ? AND settled = 0
        ORDER BY kind, source_id''', (session,))
    return [_reservation(row) for row in rows]


def _hold(db, reservation):
    db.execute('INSERT INTO reservations VALUES (?, ?, ?, ?, ?, ?, 0)',
               (reservation.kind, reservation.source_id, reservation.session, reservation.amount,
                encode(reservation.funds), encode(reservation.allocations)))
    return reservation


def hold_obligation(db, obligation, allocations):
    return _hold(db, Reservation('promise', obligation.application_id, obligation.session,
                                 obligation.amount, obligation.funds, allocations))


def hold_voucher(db, voucher_id, session, amount, funds):
    return _hold(db, Reservation('voucher', voucher_id, session, amount, funds,
                                 {fund: amount for fund in funds}))


def get_confirmed_posting(db, request_id):
    row = db.execute('SELECT receipt FROM confirmed_postings WHERE request_id = ?', (request_id,)).fetchone()
    return json.loads(row['receipt']) if row else None


def list_confirmed_spend(db, session):
    rows = db.execute('SELECT receipt FROM confirmed_postings WHERE session = ? ORDER BY sequence', (session,))
    return [json.loads(row['receipt']) for row in rows]


def _check_receipt(receipt):
    try:
        fields(receipt, 'status', 'request_id', 'session', 'kind', 'source_id', 'amount', 'allocations', 'sequence')
        for name in ('request_id', 'session', 'source_id'):
            identifier(receipt[name])
        units(receipt['amount'])
        units(receipt['sequence'])
        allocations = receipt['allocations']
        if receipt['status'] != 'paid' or receipt['kind'] not in ('voucher', 'promise'):
            raise RuleError(409, 'invalid_posting')
        if not isinstance(allocations, dict) or not 1 <= len(allocations) <= 2:
            raise RuleError(409, 'invalid_posting')
        if sum(units(value) for value in allocations.values()) != receipt['amount']:
            raise RuleError(409, 'invalid_posting')
        for fund in allocations:
            identifier(fund)
    except RuleError as error:
        raise RuleError(409, 'invalid_posting') from error


def apply_confirmed_posting(db, receipt):
    _check_receipt(receipt)
    kind, source = receipt['kind'], receipt['source_id']
    prior = get_confirmed_posting(db, receipt['request_id'])
    if prior is not None:
        if prior != receipt:
            raise RuleError(409, 'posting_conflict')
        return prior
    reservation = get_reservation(db, kind, source)
    if reservation is None or reservation.settled:
        raise RuleError(409, 'posting_conflict')
    if (reservation.session, reservation.amount) != (receipt['session'], receipt['amount']):
        raise RuleError(409, 'posting_conflict')
    allocations = receipt['allocations']
    if kind == 'promise':
        if allocations != reservation.allocations:
            raise RuleError(409, 'posting_conflict')
        record_fulfillment(db, receipt)
    elif len(allocations) != 1 or not set(allocations) <= set(reservation.funds):
        raise RuleError(409, 'posting_conflict')
    duplicate = db.execute('SELECT 1 FROM confirmed_postings WHERE sequence = ?', (receipt['sequence'],)).fetchone()
    if duplicate:
        raise RuleError(409, 'posting_conflict')
    db.execute('INSERT INTO confirmed_postings VALUES (?, ?, ?, ?, ?, ?)',
               (receipt['request_id'], receipt['session'], receipt['sequence'], kind, source, encode(receipt)))
    db.execute('UPDATE reservations SET settled = 1 WHERE kind = ? AND source_id = ?', (kind, source))
    return receipt
