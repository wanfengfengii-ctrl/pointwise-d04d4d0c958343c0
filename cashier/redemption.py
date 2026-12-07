from dataclasses import asdict

from cashier.postings import record_posting
from cashier.receipts import get_receipt, receipt_for_posting
from cashier.requests import begin_request, get_request, mark_posted, mark_rejected
from cashier.vouchers import get_voucher, mark_voucher_used
from service import PeerUnavailable, RuleError, fields, fund_scope, identifier, transaction, units


def redeem_voucher(db, request):
    voucher = get_voucher(db, request.source_id)
    if voucher is None or voucher.session != request.session:
        raise RuleError(404, 'voucher_not_found')
    if request.fund not in voucher.funds:
        raise RuleError(422, 'fund_not_permitted')
    if voucher.used:
        raise RuleError(409, 'source_spent')
    posting = record_posting(db, request, voucher.amount, {request.fund: voucher.amount})
    mark_voucher_used(db, request.source_id)
    mark_posted(db, request.request_id)
    return asdict(receipt_for_posting(posting))


def redeem_obligation(db, request, basis):
    fields(basis, 'session', 'source_id', 'amount', 'funds', 'allocations')
    if (basis['session'], basis['source_id']) != (request.session, request.source_id):
        raise RuleError(409, 'payment_basis_mismatch')
    amount = units(basis['amount'])
    allocations = basis['allocations']
    if not isinstance(allocations, dict) or not set(allocations) <= set(fund_scope(basis['funds'])):
        raise RuleError(409, 'invalid_allocation')
    posting = record_posting(db, request, amount, allocations)
    mark_posted(db, request.request_id)
    return asdict(receipt_for_posting(posting))


def redeem(db, payload, fetch_basis):
    if not isinstance(payload, dict):
        raise RuleError(400, 'invalid_fields')
    kind = payload.get('kind')
    if kind == 'voucher':
        fields(payload, 'request_id', 'session', 'kind', 'source_id', 'fund')
        fund = identifier(payload['fund'])
    elif kind == 'promise':
        fields(payload, 'request_id', 'session', 'kind', 'source_id')
        fund = None
    else:
        raise RuleError(400, 'invalid_redemption_kind')
    request_id = identifier(payload['request_id'])
    session = identifier(payload['session'])
    source_id = identifier(payload['source_id'])
    with transaction(db):
        request = begin_request(db, request_id, session, kind, source_id, fund)
        if request.state != 'pending':
            return get_receipt(db, request_id)
        if kind == 'voucher':
            return redeem_voucher(db, request)
    try:
        code, basis = fetch_basis(source_id)
    except PeerUnavailable:
        code, basis = 202, {}
    with transaction(db):
        request = get_request(db, request_id)
        if request.state != 'pending' or code == 202:
            return get_receipt(db, request_id)
        if code in (404, 409):
            error = RuleError(code, basis.get('error', 'payment_basis_rejected'))
        elif code != 200:
            raise PeerUnavailable(source_id)
        elif basis.get('session') != session or basis.get('source_id') != source_id:
            error = RuleError(409, 'payment_basis_mismatch')
        else:
            return redeem_obligation(db, request, basis)
        mark_rejected(db, request_id, error)
    raise error
