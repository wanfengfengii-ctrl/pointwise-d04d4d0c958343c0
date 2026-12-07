"""到账调减与同场普通承诺换担保的联办办理。

一次办理针对一笔到账批（属于一个专项）和同场的一笔普通承诺：

* 调减（负整数差额）写入既有 ``corrections`` 表，有效到账随之变动；
* 目标承诺尚未实扣时，其固定留款（reservations.allocations）按调减后的
  账面、以账号（专项位置）原顺序在承诺核定范围内重新足额分摊，旧担保被
  新担保整体替换；
* 目标承诺的旧实扣若已在收款台成立（含尚未核回的原执），则该承诺视为
  已付，分摊沿用真实首次实扣，调减只接受“调减后各专项仍覆盖实扣与
  全部有效担保”的复核；
* 其他承诺与未结券的留款原样保全，任一专项不得透支。

办理结果以更正号为键登记终局：同号同参重投复领原结果（含已确定的
409 拒绝），改参返回 409。收款端账本暂不可读时结果未明，返回 202，
不登记终局，同号同参重投续办。
"""

import json
from collections import Counter
from dataclasses import dataclass

from funds.accounts import list_accounts
from funds.corrections import list_corrections
from funds.deposits import find_deposit, list_deposits
from promises.allocation import allocate_amount
from promises.obligations import get_obligation
from promises.reservations import _check_receipt, list_confirmed_spend, list_reservations
from service import MAX_INTEGER, RuleError, encode, identifier


def initialize_reallocations(db):
    db.execute('''CREATE TABLE IF NOT EXISTS reallocation_corrections (
        correction_id TEXT PRIMARY KEY,
        batch_id TEXT NOT NULL,
        delta INTEGER NOT NULL,
        application_id TEXT NOT NULL,
        http_status INTEGER NOT NULL,
        response TEXT NOT NULL
    )''')


@dataclass(frozen=True)
class ReallocationRecord:
    correction_id: str
    batch_id: str
    delta: int
    application_id: str
    http_status: int
    response: dict


def _record(row):
    if row is None:
        return None
    return ReallocationRecord(row['correction_id'], row['batch_id'], row['delta'],
                               row['application_id'], row['http_status'],
                               json.loads(row['response']))


def get_reallocation(db, correction_id):
    return _record(db.execute(
        'SELECT * FROM reallocation_corrections WHERE correction_id = ?',
        (correction_id,)).fetchone())


def _store_terminal(db, *, correction_id, batch_id, delta, application_id,
                    http_status, response):
    db.execute('''INSERT INTO reallocation_corrections
            (correction_id, batch_id, delta, application_id, http_status, response)
        VALUES (?, ?, ?, ?, ?, ?)''',
               (correction_id, batch_id, delta, application_id, http_status,
                encode(response)))
    return ReallocationRecord(correction_id, batch_id, delta, application_id,
                              http_status, response)


def _validate_inputs(correction_id, batch_id, delta, application_id):
    correction_id = identifier(correction_id)
    batch_id = identifier(batch_id)
    application_id = identifier(application_id)
    # 本端点只办理负整数调减；布尔与小数在 Python 侧即非 int。
    if type(delta) is not int or delta >= 0 or abs(delta) > MAX_INTEGER:
        raise RuleError(400, 'invalid_correction')
    return correction_id, batch_id, delta, application_id


def _reject(db, *, correction_id, batch_id, delta, application_id, code):
    """登记并返回一个已确定的 409 终局，供同号同参重投复领。"""
    response = {'status': 'rejected', 'error': code}
    _store_terminal(db, correction_id=correction_id, batch_id=batch_id, delta=delta,
                    application_id=application_id, http_status=409, response=response)
    return 409, response


def _project_actual_receipts(db, session, snapshot):
    """合并配捐端已核回实扣与收款端同一次账本读取中的现场原执。

    返回以请求号为键的真实原执映射；收款端账本里的实扣即使尚未核回，
    也作为既成事实参与覆盖复核（旧实扣先成的窗口）。
    """
    if not isinstance(snapshot, dict) or snapshot.get('session') != session:
        raise RuleError(409, 'wrong_ledger_session')
    postings = snapshot.get('postings')
    if not isinstance(postings, list):
        raise RuleError(409, 'invalid_ledger')
    actual = {}
    for receipt in list_confirmed_spend(db, session):
        actual[receipt['request_id']] = receipt
    for posting in postings:
        _check_receipt(posting)
        if posting.get('session') != session:
            raise RuleError(409, 'wrong_ledger_session')
        previous = actual.get(posting['request_id'])
        if previous is not None and previous != posting:
            raise RuleError(409, 'posting_conflict')
        actual[posting['request_id']] = posting
    return actual


def _effective_deposits(db, session):
    batches = list_deposits(db, session)
    batch_fund = {batch.batch_id: batch.fund for batch in batches}
    deposited = Counter()
    for batch in batches:
        deposited[batch.fund] += batch.amount
    for correction in list_corrections(db, session):
        deposited[batch_fund[correction.batch_id]] += correction.delta
    return deposited, batch_fund


def process_reallocation(db, *, correction_id, batch_id, delta, application_id,
                         fetch_ledger):
    cid, bid, dlt, pid = _validate_inputs(correction_id, batch_id, delta, application_id)

    # 1) 更正号幂等：同号同参复领原终局；改参冲突。
    prior = get_reallocation(db, cid)
    if prior is not None:
        if (prior.batch_id, prior.delta, prior.application_id) != (bid, dlt, pid):
            raise RuleError(409, 'correction_conflict')
        return prior.http_status, prior.response

    # 联办更正号同时占用既有普通更正号唯一性命名空间。
    if db.execute('SELECT 1 FROM corrections WHERE correction_id = ?', (cid,)).fetchone():
        raise RuleError(409, 'correction_conflict')

    # 2) 未知引用 → 404。
    batch = find_deposit(db, bid)
    if batch is None:
        raise RuleError(404, 'deposit_not_found')
    obligation = get_obligation(db, pid)
    if obligation is None:
        raise RuleError(404, 'promise_not_found')

    # 3) 到账批与承诺必须同场。
    session = batch.session
    if obligation.session != session:
        raise RuleError(409, 'session_mismatch')
    accounts = list_accounts(db, session)
    fund_order = [account.fund for account in accounts]
    if not fund_order:
        raise RuleError(404, 'session_not_found')

    # 4) 读取收款端现场事实。依据暂不可得 / 账本不可读时结果未明 → 202，
    #    不写终局；同号同参重投即续办。
    snapshot = fetch_ledger(session)
    if snapshot is None:
        return 202, {'status': 'pending', 'correction_id': cid}

    actual = _project_actual_receipts(db, session, snapshot)

    target_paid = [receipt for receipt in actual.values()
                   if receipt.get('kind') == 'promise' and receipt.get('source_id') == pid]
    if len(target_paid) > 1:
        raise RuleError(409, 'posting_conflict')
    paid_receipt = target_paid[0] if target_paid else None

    deposited, _batch_fund = _effective_deposits(db, session)

    # 调减后该批自身余额不得为负。
    batch_effective = batch.amount + sum(
        correction.delta for correction in list_corrections(db, session)
        if correction.batch_id == bid)
    if batch_effective + dlt < 0:
        return _reject(db, correction_id=cid, batch_id=bid, delta=dlt,
                       application_id=pid, code='negative_batch')

    # 投影到“核回/结单之后”的账面：全部真实实扣计入 spent；凡已有实扣
    # 成立的来源，其未结留款将被实际分摊替换，不再重复占用。
    spent = Counter()
    for receipt in actual.values():
        spent.update(receipt['allocations'])
    posted_sources = {(receipt['kind'], receipt['source_id']) for receipt in actual.values()}

    reserved_other = Counter()
    for hold in list_reservations(db, session):
        if (hold.kind, hold.source_id) in posted_sources:
            continue
        if hold.kind == 'promise' and hold.source_id == pid:
            # 目标承诺的旧担保无论新旧分摊都由本次办理替换。
            continue
        reserved_other.update(hold.allocations)

    deposited_after = Counter(deposited)
    deposited_after[batch.fund] += dlt

    if paid_receipt is not None:
        # 旧实扣先成：目标承诺已付，分摊沿用原实扣；调减只做覆盖复核。
        allocations = dict(paid_receipt['allocations'])
        for fund in fund_order:
            if deposited_after[fund] < spent[fund] + reserved_other[fund]:
                return _reject(db, correction_id=cid, batch_id=bid, delta=dlt,
                               application_id=pid, code='funds_already_occupied')
        response = {
            'status': 'corrected',
            'correction_id': cid,
            'batch_id': bid,
            'delta': dlt,
            'application_id': pid,
            'allocations': allocations,
        }
        db.execute('INSERT INTO corrections (correction_id, batch_id, delta) VALUES (?, ?, ?)',
                   (cid, bid, dlt))
        _store_terminal(db, correction_id=cid, batch_id=bid, delta=dlt,
                        application_id=pid, http_status=200, response=response)
        return 200, response

    # 调减先成（目标承诺未付）：在保全其他实扣与担保的前提下，按专项
    # 原顺序在承诺核定范围内为目标承诺足额重分摊。
    capacity = {fund: deposited_after[fund] - spent[fund] - reserved_other[fund]
                for fund in fund_order}
    new_allocations = allocate_amount(obligation.amount, obligation.funds, capacity)
    if new_allocations is None:
        return _reject(db, correction_id=cid, batch_id=bid, delta=dlt,
                       application_id=pid, code='funds_already_occupied')
    for fund in fund_order:
        if deposited_after[fund] < spent[fund] + reserved_other[fund] + new_allocations.get(fund, 0):
            return _reject(db, correction_id=cid, batch_id=bid, delta=dlt,
                           application_id=pid, code='funds_already_occupied')

    # 调减与新担保在同一事务内一同生效。
    db.execute('INSERT INTO corrections (correction_id, batch_id, delta) VALUES (?, ?, ?)',
               (cid, bid, dlt))
    updated = db.execute(
        "UPDATE reservations SET allocations = ? WHERE kind = 'promise' AND source_id = ?",
        (encode(new_allocations), pid))
    if updated.rowcount != 1:
        raise RuleError(409, 'reallocation_conflict')

    response = {
        'status': 'corrected',
        'correction_id': cid,
        'batch_id': bid,
        'delta': dlt,
        'application_id': pid,
        'allocations': new_allocations,
    }
    _store_terminal(db, correction_id=cid, batch_id=bid, delta=dlt,
                    application_id=pid, http_status=200, response=response)
    return 200, response
