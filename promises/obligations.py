import json
from dataclasses import dataclass

from service import RuleError, encode


@dataclass(frozen=True)
class Obligation:
    application_id: str
    session: str
    assessment_id: str
    amount: int
    funds: tuple[str, ...]
    receipt: dict | None = None


def initialize_obligations(db):
    db.execute('''CREATE TABLE IF NOT EXISTS obligations (
        application_id TEXT PRIMARY KEY REFERENCES assessments(application_id),
        session TEXT NOT NULL, assessment_id TEXT NOT NULL REFERENCES assessments(assessment_id),
        amount INTEGER NOT NULL, funds TEXT NOT NULL, receipt TEXT
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS obligations_session ON obligations(session)')


def _obligation(row):
    if row is None:
        return None
    return Obligation(row['application_id'], row['session'], row['assessment_id'], row['amount'],
                      tuple(json.loads(row['funds'])), json.loads(row['receipt']) if row['receipt'] else None)


def get_obligation(db, application_id):
    row = db.execute('SELECT * FROM obligations WHERE application_id = ?', (application_id,)).fetchone()
    return _obligation(row)


def list_open_obligations(db, session):
    rows = db.execute('''SELECT * FROM obligations WHERE session = ? AND receipt IS NULL
        ORDER BY application_id''', (session,))
    return [_obligation(row) for row in rows]


def create_obligation(db, assessment):
    db.execute('INSERT INTO obligations VALUES (?, ?, ?, ?, ?, NULL)',
               (assessment.application_id, assessment.session, assessment.assessment_id,
                assessment.amount, encode(assessment.funds)))
    return get_obligation(db, assessment.application_id)


def record_fulfillment(db, receipt):
    obligation = get_obligation(db, receipt['source_id'])
    if obligation is None or (obligation.session, obligation.amount) != (receipt['session'], receipt['amount']):
        raise RuleError(409, 'fulfillment_conflict')
    if obligation.receipt is not None:
        if obligation.receipt != receipt:
            raise RuleError(409, 'fulfillment_conflict')
        return obligation
    if not set(receipt['allocations']) <= set(obligation.funds):
        raise RuleError(409, 'fulfillment_conflict')
    db.execute('UPDATE obligations SET receipt = ? WHERE application_id = ?',
               (encode(receipt), obligation.application_id))
    return get_obligation(db, obligation.application_id)
