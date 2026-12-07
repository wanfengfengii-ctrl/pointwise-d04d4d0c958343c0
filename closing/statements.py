from dataclasses import asdict, dataclass

from closing.exceptions import clear_pending_closing, get_pending_closing, record_pending_closing
from closing.history import get_statement
from closing.reconcile import reconcile_session
from service import RuleError, encode, identifier


@dataclass(frozen=True)
class Statement:
    statement_id: str
    session: str
    deposited: dict[str, int]
    postings: list[dict]
    totals: dict[str, int]
    status: str = 'signed'


def initialize_statements(db):
    db.execute('''CREATE TABLE IF NOT EXISTS statements (
        statement_id TEXT PRIMARY KEY, session TEXT NOT NULL, content TEXT NOT NULL
    )''')


def sign_statement(db, session, statement_id, fetch_snapshot):
    identifier(session)
    identifier(statement_id)
    previous = get_statement(db, statement_id)
    if previous is not None:
        if previous['session'] != session:
            raise RuleError(409, 'statement_conflict')
        return previous
    pending = get_pending_closing(db, statement_id)
    if pending is not None and pending.session != session:
        raise RuleError(409, 'statement_conflict')
    reconciliation = reconcile_session(db, session, fetch_snapshot(session))
    if reconciliation.reason is not None:
        exception = record_pending_closing(db, statement_id, session, reconciliation.reason,
                                           reconciliation.pending_requests)
        return {'status': 'pending', **asdict(exception)}
    statement = asdict(Statement(statement_id, session, reconciliation.deposited,
                                 reconciliation.postings, reconciliation.totals))
    db.execute('INSERT INTO statements VALUES (?, ?, ?)', (statement_id, session, encode(statement)))
    clear_pending_closing(db, statement_id)
    return statement
