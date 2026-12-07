import json
from dataclasses import dataclass

from service import RuleError, encode, fields, fund_scope, identifier, units


@dataclass(frozen=True)
class Voucher:
    voucher_id: str
    session: str
    amount: int
    funds: tuple[str, ...]
    used: bool


def initialize_vouchers(db):
    db.execute('''CREATE TABLE IF NOT EXISTS vouchers (
        voucher_id TEXT PRIMARY KEY, session TEXT NOT NULL, amount INTEGER NOT NULL,
        funds TEXT NOT NULL, used INTEGER NOT NULL DEFAULT 0
    )''')


def get_voucher(db, voucher_id):
    row = db.execute('SELECT * FROM vouchers WHERE voucher_id = ?', (voucher_id,)).fetchone()
    if row is None:
        return None
    return Voucher(row['voucher_id'], row['session'], row['amount'],
                   tuple(json.loads(row['funds'])), bool(row['used']))


def receive_voucher(db, permit):
    fields(permit, 'status', 'voucher_id', 'session', 'amount', 'funds')
    if permit['status'] != 'issued':
        raise RuleError(409, 'voucher_permit_invalid')
    voucher_id = identifier(permit['voucher_id'])
    session = identifier(permit['session'])
    amount = units(permit['amount'])
    funds = fund_scope(permit['funds'])
    previous = get_voucher(db, voucher_id)
    if previous is not None:
        if (previous.session, previous.amount, previous.funds) != (session, amount, funds):
            raise RuleError(409, 'voucher_permit_conflict')
        return previous
    db.execute('INSERT INTO vouchers VALUES (?, ?, ?, ?, 0)', (voucher_id, session, amount, encode(funds)))
    return get_voucher(db, voucher_id)


def mark_voucher_used(db, voucher_id):
    changed = db.execute('UPDATE vouchers SET used = 1 WHERE voucher_id = ? AND used = 0', (voucher_id,))
    if changed.rowcount != 1:
        raise RuleError(409, 'source_spent')
