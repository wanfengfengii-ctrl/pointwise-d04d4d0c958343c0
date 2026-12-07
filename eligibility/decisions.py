import json
from dataclasses import dataclass

from service import encode


@dataclass(frozen=True)
class AssessmentDecision:
    assessment_id: str
    application_id: str
    project_id: str
    session: str
    donation: int
    amount: int
    funds: tuple[str, ...]


def initialize_decisions(db):
    db.execute('''CREATE TABLE IF NOT EXISTS assessments (
        assessment_id TEXT PRIMARY KEY, application_id TEXT NOT NULL UNIQUE,
        project_id TEXT NOT NULL REFERENCES projects(project_id), session TEXT NOT NULL,
        donation INTEGER NOT NULL, amount INTEGER NOT NULL, funds TEXT NOT NULL
    )''')


def _decision(row):
    if row is None:
        return None
    values = dict(row)
    values['funds'] = tuple(json.loads(values['funds']))
    return AssessmentDecision(**values)


def get_decision(db, assessment_id):
    return _decision(db.execute('SELECT * FROM assessments WHERE assessment_id = ?', (assessment_id,)).fetchone())


def find_by_application(db, application_id):
    return _decision(db.execute('SELECT * FROM assessments WHERE application_id = ?', (application_id,)).fetchone())


def record_decision(db, decision):
    db.execute('INSERT INTO assessments VALUES (?, ?, ?, ?, ?, ?, ?)',
               (decision.assessment_id, decision.application_id, decision.project_id,
                decision.session, decision.donation, decision.amount, encode(decision.funds)))
    return get_decision(db, decision.assessment_id)
