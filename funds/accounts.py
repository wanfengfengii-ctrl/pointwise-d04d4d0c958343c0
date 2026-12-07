from dataclasses import dataclass

from service import identifier


@dataclass(frozen=True)
class SponsorAccount:
    session: str
    fund: str
    label: str
    position: int


def initialize_accounts(db):
    db.execute('''CREATE TABLE IF NOT EXISTS accounts (
        session TEXT NOT NULL, fund TEXT NOT NULL, label TEXT NOT NULL,
        position INTEGER NOT NULL, PRIMARY KEY (session, fund)
    )''')


def get_account(db, session, fund):
    row = db.execute('SELECT * FROM accounts WHERE session = ? AND fund = ?', (session, fund)).fetchone()
    return SponsorAccount(**dict(row)) if row else None


def list_accounts(db, session):
    rows = db.execute('SELECT * FROM accounts WHERE session = ? ORDER BY position, fund', (session,))
    return [SponsorAccount(**dict(row)) for row in rows]


def ensure_account(db, session, fund, label, position):
    identifier(session)
    identifier(fund)
    db.execute('INSERT OR IGNORE INTO accounts VALUES (?, ?, ?, ?)', (session, fund, label, position))
    return get_account(db, session, fund)
