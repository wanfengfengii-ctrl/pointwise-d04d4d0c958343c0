from collections import Counter
from dataclasses import asdict

from funds.balances import list_balances
from promises.obligations import get_obligation, list_open_obligations
from promises.reservations import get_reservation, list_confirmed_spend, list_reservations
from service import RuleError


def initialize_applications(db):
    db.execute('''CREATE TABLE IF NOT EXISTS application_results (
        application_id TEXT PRIMARY KEY REFERENCES assessments(application_id),
        session TEXT NOT NULL, status TEXT NOT NULL CHECK (status IN ('pending', 'insufficient'))
    )''')


def record_pending_application(db, application_id, session, status='pending'):
    db.execute('''INSERT INTO application_results VALUES (?, ?, ?)
        ON CONFLICT(application_id) DO UPDATE SET status = excluded.status''', (application_id, session, status))
    return {'status': status, 'application_id': application_id, 'session': session}


def get_application_result(db, application_id):
    row = db.execute('SELECT * FROM application_results WHERE application_id = ?', (application_id,)).fetchone()
    return dict(row) if row else None


def clear_application_result(db, application_id):
    db.execute('DELETE FROM application_results WHERE application_id = ?', (application_id,))


def list_pending_applications(db, session):
    rows = db.execute('''SELECT application_id FROM application_results
        WHERE session = ? AND status = 'pending' ORDER BY application_id''', (session,))
    return [row['application_id'] for row in rows]


def financial_balances(db, session, *, include_vouchers=True):
    spent = Counter()
    for receipt in list_confirmed_spend(db, session):
        spent.update(receipt['allocations'])
    reserved = Counter()
    for hold in list_reservations(db, session):
        if include_vouchers or hold.kind != 'voucher':
            reserved.update(hold.allocations)
    balances = list_balances(db, session, spent=spent, reserved=reserved)
    if not balances:
        raise RuleError(404, 'session_not_found')
    return balances


def available_funds(db, session, *, include_vouchers=True):
    return {row.fund: row.available for row in financial_balances(db, session, include_vouchers=include_vouchers)}


def session_status(db, session):
    return {'session': session, 'balances': [asdict(row) for row in financial_balances(db, session)],
            'open_promises': [item.application_id for item in list_open_obligations(db, session)],
            'pending_applications': list_pending_applications(db, session)}


def promise_result(obligation):
    return {**asdict(obligation), 'status': 'fulfilled' if obligation.receipt else 'committed'}


def get_payment_basis(db, application_id):
    obligation = get_obligation(db, application_id)
    if obligation is None:
        raise RuleError(404, 'promise_not_found')
    if obligation.receipt is not None:
        raise RuleError(409, 'source_spent')
    hold = get_reservation(db, 'promise', application_id)
    if hold is None or hold.settled:
        return None
    return {'session': obligation.session, 'source_id': obligation.application_id,
            'amount': obligation.amount, 'funds': list(obligation.funds), 'allocations': hold.allocations}


def get_voucher_permit(db, voucher_id):
    hold = get_reservation(db, 'voucher', voucher_id)
    if hold is None:
        raise RuleError(404, 'voucher_not_found')
    return {'status': 'issued', 'session': hold.session, 'voucher_id': hold.source_id,
            'amount': hold.amount, 'funds': list(hold.funds)}
