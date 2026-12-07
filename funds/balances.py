from collections import Counter
from dataclasses import dataclass

from funds.accounts import list_accounts
from funds.corrections import list_corrections
from funds.deposits import list_deposits


@dataclass(frozen=True)
class Balance:
    fund: str
    deposited: int
    spent: int
    reserved: int
    available: int


def calculate_balance(account, deposited, spent, reserved):
    return Balance(account.fund, deposited, spent, reserved, deposited - spent - reserved)


def list_balances(db, session, *, spent=None, reserved=None):
    spent = spent or {}
    reserved = reserved or {}
    batches = list_deposits(db, session)
    batch_funds = {item.batch_id: item.fund for item in batches}
    effective = Counter()
    for batch in batches:
        effective[batch.fund] += batch.amount
    for correction in list_corrections(db, session):
        effective[batch_funds[correction.batch_id]] += correction.delta
    return [calculate_balance(account, effective[account.fund], spent.get(account.fund, 0),
                              reserved.get(account.fund, 0))
            for account in list_accounts(db, session)]
