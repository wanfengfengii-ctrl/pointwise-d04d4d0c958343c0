import json
from dataclasses import dataclass

from service import RuleError, encode, identifier, units


@dataclass(frozen=True)
class Posting:
    sequence: int
    request_id: str
    session: str
    kind: str
    source_id: str
    amount: int
    allocations: dict[str, int]


def initialize_postings(db):
    db.execute('''CREATE TABLE IF NOT EXISTS postings (
        sequence INTEGER PRIMARY KEY AUTOINCREMENT,
        request_id TEXT NOT NULL UNIQUE REFERENCES redemption_requests(request_id),
        session TEXT NOT NULL, kind TEXT NOT NULL, source_id TEXT NOT NULL,
        amount INTEGER NOT NULL CHECK (amount > 0), allocations TEXT NOT NULL,
        UNIQUE (kind, source_id)
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS postings_session ON postings(session, sequence)')


def _posting(row):
    if row is None:
        return None
    return Posting(row['sequence'], row['request_id'], row['session'], row['kind'], row['source_id'],
                   row['amount'], json.loads(row['allocations']))


def get_posting(db, request_id):
    return _posting(db.execute('SELECT * FROM postings WHERE request_id = ?', (request_id,)).fetchone())


def list_postings(db, session):
    rows = db.execute('SELECT * FROM postings WHERE session = ? ORDER BY sequence', (session,))
    return [_posting(row) for row in rows]


def record_posting(db, request, amount, allocations):
    units(amount)
    if not isinstance(allocations, dict) or not 1 <= len(allocations) <= 2:
        raise RuleError(409, 'invalid_allocation')
    for fund in allocations:
        identifier(fund)
    if sum(units(value) for value in allocations.values()) != amount:
        raise RuleError(409, 'invalid_allocation')
    before = get_posting(db, request.request_id)
    if before is not None:
        if before.amount != amount or before.allocations != allocations:
            raise RuleError(409, 'posting_conflict')
        return before
    db.execute('''INSERT INTO postings (request_id, session, kind, source_id, amount, allocations)
        VALUES (?, ?, ?, ?, ?, ?)''',
               (request.request_id, request.session, request.kind, request.source_id, amount, encode(allocations)))
    return get_posting(db, request.request_id)
