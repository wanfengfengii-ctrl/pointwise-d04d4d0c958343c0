from dataclasses import dataclass

from funds.accounts import get_account
from service import RuleError, identifier, units


@dataclass(frozen=True)
class DepositBatch:
    batch_id: str
    session: str
    fund: str
    amount: int


def initialize_deposits(db):
    db.execute('''CREATE TABLE IF NOT EXISTS deposits (
        batch_id TEXT PRIMARY KEY, session TEXT NOT NULL, fund TEXT NOT NULL,
        amount INTEGER NOT NULL CHECK (amount > 0),
        FOREIGN KEY (session, fund) REFERENCES accounts(session, fund)
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS deposits_session ON deposits(session, fund)')


def find_deposit(db, batch_id):
    row = db.execute('SELECT * FROM deposits WHERE batch_id = ?', (batch_id,)).fetchone()
    return DepositBatch(**dict(row)) if row else None


def list_deposits(db, session):
    rows = db.execute('SELECT * FROM deposits WHERE session = ? ORDER BY batch_id', (session,))
    return [DepositBatch(**dict(row)) for row in rows]


def record_deposit(db, batch_id, session, fund, amount):
    batch = DepositBatch(identifier(batch_id), identifier(session), identifier(fund), units(amount))
    prior = find_deposit(db, batch_id)
    if prior is not None:
        if prior != batch:
            raise RuleError(409, 'deposit_conflict')
        return prior
    if get_account(db, session, fund) is None:
        raise RuleError(404, 'account_not_found')
    db.execute('INSERT INTO deposits VALUES (?, ?, ?, ?)', (batch_id, session, fund, amount))
    return batch
