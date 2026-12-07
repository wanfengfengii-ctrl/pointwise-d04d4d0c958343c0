import json
from dataclasses import dataclass

from service import encode


@dataclass(frozen=True)
class ClosingException:
    statement_id: str
    session: str
    reason: str
    pending_requests: list[str]


def initialize_exceptions(db):
    db.execute('''CREATE TABLE IF NOT EXISTS closing_exceptions (
        statement_id TEXT PRIMARY KEY, session TEXT NOT NULL, reason TEXT NOT NULL, pending_requests TEXT NOT NULL
    )''')


def get_pending_closing(db, statement_id):
    row = db.execute('SELECT * FROM closing_exceptions WHERE statement_id = ?', (statement_id,)).fetchone()
    if row is None:
        return None
    return ClosingException(row['statement_id'], row['session'], row['reason'], json.loads(row['pending_requests']))


def record_pending_closing(db, statement_id, session, reason, pending_requests):
    db.execute('''INSERT INTO closing_exceptions VALUES (?, ?, ?, ?)
        ON CONFLICT(statement_id) DO UPDATE SET reason = excluded.reason,
        pending_requests = excluded.pending_requests''', (statement_id, session, reason, encode(pending_requests)))
    return get_pending_closing(db, statement_id)


def clear_pending_closing(db, statement_id):
    db.execute('DELETE FROM closing_exceptions WHERE statement_id = ?', (statement_id,))
