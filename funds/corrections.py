from dataclasses import dataclass

from funds.deposits import find_deposit, list_deposits
from service import RuleError, identifier, signed_units


@dataclass(frozen=True)
class DepositCorrection:
    correction_id: str
    batch_id: str
    delta: int


def initialize_corrections(db):
    db.execute('''CREATE TABLE IF NOT EXISTS corrections (
        correction_id TEXT PRIMARY KEY, batch_id TEXT NOT NULL REFERENCES deposits(batch_id),
        delta INTEGER NOT NULL CHECK (delta <> 0)
    )''')
    db.execute('CREATE INDEX IF NOT EXISTS corrections_batch ON corrections(batch_id)')


def list_corrections(db, session):
    rows = db.execute('''SELECT c.* FROM corrections AS c JOIN deposits AS d USING (batch_id)
        WHERE d.session = ? ORDER BY c.correction_id''', (session,))
    return [DepositCorrection(**dict(row)) for row in rows]


def record_correction(db, correction_id, batch_id, delta, *, occupied):
    candidate = DepositCorrection(identifier(correction_id), identifier(batch_id), signed_units(delta))
    row = db.execute('SELECT * FROM corrections WHERE correction_id = ?', (correction_id,)).fetchone()
    if row is not None:
        prior = DepositCorrection(**dict(row))
        if prior != candidate:
            raise RuleError(409, 'correction_conflict')
        return prior
    batch = find_deposit(db, batch_id)
    if batch is None:
        raise RuleError(404, 'deposit_not_found')
    corrections = list_corrections(db, batch.session)
    effective = batch.amount + sum(item.delta for item in corrections if item.batch_id == batch_id)
    if effective + delta < 0:
        raise RuleError(409, 'negative_batch')
    fund_batches = {item.batch_id: item.amount for item in list_deposits(db, batch.session)
                    if item.fund == batch.fund}
    total = sum(fund_batches.values()) + sum(item.delta for item in corrections if item.batch_id in fund_batches)
    if total + delta < occupied:
        raise RuleError(409, 'funds_already_occupied')
    db.execute('INSERT INTO corrections VALUES (?, ?, ?)', (correction_id, batch_id, delta))
    return candidate
