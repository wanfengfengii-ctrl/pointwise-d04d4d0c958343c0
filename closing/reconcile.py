from dataclasses import dataclass

from promises.queries import financial_balances
from promises.reservations import apply_confirmed_posting, list_confirmed_spend
from service import RuleError, identifier


@dataclass(frozen=True)
class Reconciliation:
    deposited: dict[str, int]
    postings: list[dict]
    totals: dict[str, int]
    pending_requests: list[str]
    reason: str | None = None


def sum_postings_by_fund(postings, funds):
    totals = dict.fromkeys(funds, 0)
    for posting in postings:
        for fund, amount in posting['allocations'].items():
            if fund not in totals:
                raise RuleError(409, 'unknown_posting_fund')
            totals[fund] += amount
    return totals


def reconcile_session(db, session, snapshot):
    deposited = {row.fund: row.deposited for row in financial_balances(db, session)}
    if snapshot is None:
        return Reconciliation(deposited, [], {}, [], 'cashier_unavailable')
    if snapshot.get('session') != session:
        raise RuleError(409, 'wrong_ledger_session')
    postings, waiting = snapshot.get('postings'), snapshot.get('pending_requests')
    if not isinstance(postings, list) or not isinstance(waiting, list):
        raise RuleError(409, 'invalid_ledger')
    pending = sorted({identifier(item) for item in waiting})
    if pending:
        return Reconciliation(deposited, [], {}, pending, 'redemptions_pending')
    by_request = {}
    for posting in postings:
        if not isinstance(posting, dict) or posting.get('session') != session:
            raise RuleError(409, 'wrong_ledger_session')
        receipt = apply_confirmed_posting(db, posting)
        if receipt['request_id'] in by_request:
            raise RuleError(409, 'duplicate_ledger_entry')
        by_request[receipt['request_id']] = receipt
    if any(item['request_id'] not in by_request for item in list_confirmed_spend(db, session)):
        raise RuleError(409, 'incomplete_ledger')
    ordered = sorted(by_request.values(), key=lambda receipt: receipt['sequence'])
    totals = sum_postings_by_fund(ordered, deposited)
    if any(totals[fund] > deposited[fund] for fund in totals):
        raise RuleError(409, 'ledger_exceeds_deposits')
    return Reconciliation(deposited, ordered, totals, [])
