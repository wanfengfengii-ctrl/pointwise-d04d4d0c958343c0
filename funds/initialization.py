import json
from pathlib import Path

from funds.accounts import ensure_account, initialize_accounts
from funds.corrections import initialize_corrections
from funds.deposits import find_deposit, initialize_deposits, record_deposit


DEFAULT_FIXTURE = Path(__file__).resolve().parents[1] / 'examples' / 'weekend.json'


def load_fixture(path=None):
    with Path(path or DEFAULT_FIXTURE).open(encoding='utf-8') as source:
        return json.load(source)


def seed_accounts(db, accounts):
    for account in accounts:
        ensure_account(db, **account)


def seed_deposits(db, deposits):
    for deposit in deposits:
        if find_deposit(db, deposit['batch_id']) is None:
            record_deposit(db, **deposit)


def initialize_funds(db, fixture):
    initialize_accounts(db)
    initialize_deposits(db)
    initialize_corrections(db)
    seed_accounts(db, fixture['accounts'])
    seed_deposits(db, fixture['deposits'])
