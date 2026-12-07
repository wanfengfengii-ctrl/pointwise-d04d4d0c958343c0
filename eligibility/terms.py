import json
from dataclasses import dataclass

from funds.accounts import get_account
from service import encode, fund_scope, units


@dataclass(frozen=True)
class Terms:
    project_id: str
    funds: tuple[str, ...]
    multiplier: int
    cap: int


def initialize_terms(db):
    db.execute('''CREATE TABLE IF NOT EXISTS terms (
        project_id TEXT PRIMARY KEY REFERENCES projects(project_id), funds TEXT NOT NULL,
        multiplier INTEGER NOT NULL CHECK (multiplier > 0), cap INTEGER NOT NULL CHECK (cap > 0)
    )''')


def get_terms(db, project_id):
    row = db.execute('SELECT * FROM terms WHERE project_id = ?', (project_id,)).fetchone()
    if row is None:
        return None
    return Terms(row['project_id'], tuple(json.loads(row['funds'])), row['multiplier'], row['cap'])


def ensure_terms(db, project_id, funds, multiplier, cap):
    db.execute('INSERT OR IGNORE INTO terms VALUES (?, ?, ?, ?)',
               (project_id, encode(fund_scope(funds)), units(multiplier), units(cap)))
    return get_terms(db, project_id)


def eligible_funds(db, project, terms):
    return tuple(fund for fund in terms.funds if get_account(db, project.session, fund) is not None)


def matched_amount(terms, donation):
    return min(units(donation) * terms.multiplier, terms.cap)
