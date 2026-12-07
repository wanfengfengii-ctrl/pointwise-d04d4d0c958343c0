from dataclasses import asdict, dataclass

from cashier.postings import get_posting
from cashier.requests import get_request
from service import RuleError


@dataclass(frozen=True)
class Receipt:
    request_id: str
    session: str
    kind: str
    source_id: str
    amount: int
    allocations: dict[str, int]
    sequence: int
    status: str = 'paid'


def receipt_for_posting(posting):
    return Receipt(posting.request_id, posting.session, posting.kind, posting.source_id,
                   posting.amount, posting.allocations, posting.sequence)


def get_receipt(db, request_id):
    posting = get_posting(db, request_id)
    if posting is not None:
        return asdict(receipt_for_posting(posting))
    request = get_request(db, request_id)
    if request is None:
        raise RuleError(404, 'receipt_not_found')
    if request.state == 'rejected':
        raise RuleError(request.error_status, request.error)
    if request.state == 'posted':
        raise RuntimeError('posted request has no posting')
    return {'status': 'pending', 'request_id': request_id}
