from eligibility.decisions import find_by_application
from promises.allocation import allocate_amount
from promises.obligations import create_obligation, get_obligation
from promises.queries import (available_funds, clear_application_result, get_application_result,
                              get_voucher_permit, promise_result, record_pending_application)
from promises.reservations import get_reservation, hold_obligation, hold_voucher, list_reservations
from service import RuleError, fund_scope, identifier, units


def admit_promise(db, session, application_id, amount, funds):
    identifier(session)
    identifier(application_id)
    units(amount)
    scope = fund_scope(funds)
    assessment = find_by_application(db, application_id)
    if assessment is None:
        raise RuleError(422, 'assessment_required')
    if (assessment.session, assessment.amount, assessment.funds) != (session, amount, scope):
        raise RuleError(409, 'assessment_mismatch')
    previous = get_obligation(db, application_id)
    if previous is not None:
        return promise_result(previous)
    result = get_application_result(db, application_id)
    if result is not None and result['status'] == 'insufficient':
        return result
    available = available_funds(db, session)
    allocation = allocate_amount(amount, scope, available)
    if allocation is None:
        optimistic = available_funds(db, session, include_vouchers=False)
        status = 'pending' if allocate_amount(amount, scope, optimistic) is not None else 'insufficient'
        return record_pending_application(db, application_id, session, status)
    obligation = create_obligation(db, assessment)
    hold_obligation(db, obligation, allocation)
    clear_application_result(db, application_id)
    return promise_result(obligation)


def issue_voucher(db, session, voucher_id, amount, funds):
    identifier(session)
    identifier(voucher_id)
    units(amount)
    scope = fund_scope(funds)
    previous = get_reservation(db, 'voucher', voucher_id)
    if previous is not None:
        if (previous.session, previous.amount, previous.funds) != (session, amount, scope):
            raise RuleError(409, 'voucher_conflict')
        return get_voucher_permit(db, voucher_id)
    free = available_funds(db, session)
    if any(hold.kind == 'voucher' for hold in list_reservations(db, session)):
        raise RuleError(409, 'voucher_outstanding')
    if any(fund not in free for fund in scope):
        raise RuleError(404, 'account_not_found')
    if any(free[fund] < amount for fund in scope):
        raise RuleError(409, 'insufficient_voucher_funds')
    hold_voucher(db, voucher_id, session, amount, scope)
    return get_voucher_permit(db, voucher_id)
