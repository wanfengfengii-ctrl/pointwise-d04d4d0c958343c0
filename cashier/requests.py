from dataclasses import dataclass

from service import RuleError


@dataclass(frozen=True)
class RedemptionRequest:
    request_id: str
    session: str
    kind: str
    source_id: str
    fund: str | None
    state: str
    error_status: int | None
    error: str | None


def initialize_requests(db):
    db.execute('''CREATE TABLE IF NOT EXISTS redemption_requests (
        request_id TEXT PRIMARY KEY, session TEXT NOT NULL, kind TEXT NOT NULL, source_id TEXT NOT NULL,
        fund TEXT, state TEXT NOT NULL CHECK (state IN ('pending', 'posted', 'rejected')),
        error_status INTEGER, error TEXT
    )''')
    db.execute('''CREATE UNIQUE INDEX IF NOT EXISTS one_live_redemption ON redemption_requests(kind, source_id)
        WHERE state <> 'rejected' ''')
    db.execute('CREATE INDEX IF NOT EXISTS pending_in_session ON redemption_requests(session, state)')


def get_request(db, request_id):
    row = db.execute('SELECT * FROM redemption_requests WHERE request_id = ?', (request_id,)).fetchone()
    return RedemptionRequest(**dict(row)) if row else None


def begin_request(db, request_id, session, kind, source_id, fund):
    previous = get_request(db, request_id)
    if previous is not None:
        if (previous.session, previous.kind, previous.source_id, previous.fund) != (session, kind, source_id, fund):
            raise RuleError(409, 'redemption_conflict')
        return previous
    existing = db.execute('''SELECT state FROM redemption_requests
        WHERE kind = ? AND source_id = ? AND state <> 'rejected' ''', (kind, source_id)).fetchone()
    if existing is not None:
        error = 'source_spent' if existing['state'] == 'posted' else 'source_in_progress'
        raise RuleError(409, error)
    db.execute('INSERT INTO redemption_requests VALUES (?, ?, ?, ?, ?, ?, NULL, NULL)',
               (request_id, session, kind, source_id, fund, 'pending'))
    return get_request(db, request_id)


def mark_posted(db, request_id):
    db.execute("UPDATE redemption_requests SET state = 'posted' WHERE request_id = ?", (request_id,))


def mark_rejected(db, request_id, error):
    db.execute("""UPDATE redemption_requests SET state = 'rejected', error_status = ?, error = ?
        WHERE request_id = ?""", (error.http_status, error.code, request_id))


def list_unverified_requests(db, session):
    rows = db.execute("""SELECT * FROM redemption_requests WHERE session = ? AND state = 'pending'
        ORDER BY request_id""", (session,))
    return [RedemptionRequest(**dict(row)) for row in rows]
