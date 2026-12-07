from contextlib import redirect_stderr, redirect_stdout
from io import StringIO

from promises.http import main
from service import PeerUnavailable, database, transaction
from tests.support import SESSION, WeekendTest, redemption


def correction_body(correction='C', batch='top-a', delta=-3, application='P'):
    return {'correction_id': correction, 'batch_id': batch, 'delta': delta,
            'application_id': application}


class ReallocationTests(WeekendTest):
    def reallocate(self, body=None, *, status=200):
        return self.call('allocation', '/reallocation-corrections',
                         body or correction_body(), status=status)

    def setup_shared_p(self, application='P', donation=4):
        # 期初甲乙各 1，再各录 3 → 甲乙有效到账各 4。
        self.fund_to_four()
        self.assessment(application, 'shared', donation)
        return self.promise(application, donation, ['A', 'B'])

    def test_reallocation_succeeds_then_original_request_pays_new_split(self):
        self.setup_shared_p()
        # 收款台在办理前已可读到旧依据：甲 4。
        old_basis = self.call('allocation', '/payment-bases/P')
        self.assertEqual(old_basis['allocations'], {'A': 4})
        # 既有结单先签出，内容为调减前的固定快照。
        old_book = self.close('old-book')
        self.assertEqual(old_book['deposited'], {'A': 4, 'B': 4})
        self.assertEqual(old_book['postings'], [])

        result = self.reallocate()
        self.assertEqual(result, {
            'status': 'corrected', 'correction_id': 'C', 'batch_id': 'top-a',
            'delta': -3, 'application_id': 'P', 'allocations': {'A': 1, 'B': 3}})
        # 同号同参重投复领同一终局。
        self.assertEqual(self.reallocate(), result)

        balances = self.balances()
        self.assertEqual((balances['A']['deposited'], balances['A']['reserved'],
                          balances['A']['available']), (1, 1, 0))
        self.assertEqual((balances['B']['deposited'], balances['B']['reserved'],
                          balances['B']['available']), (4, 3, 1))
        # 新担保即新分摊，原兑付号 R 无须撤单，按新分摊首次实扣。
        self.assertEqual(self.call('allocation', '/payment-bases/P')['allocations'],
                         {'A': 1, 'B': 3})
        paid = self.redeem('R', 'P')
        self.assertEqual((paid['allocations'], paid['sequence']), ({'A': 1, 'B': 3}, 1))
        self.assertEqual(self.call('allocation', '/receipts/R'), paid)
        self.assertEqual(self.call('allocation', '/promises/P')['status'], 'fulfilled')

        # 新结单按实际分摊与首次序号计账。
        new_book = self.close('new-book')
        self.assertEqual(new_book['deposited'], {'A': 1, 'B': 4})
        self.assertEqual(new_book['totals'], {'A': 1, 'B': 3})
        self.assertEqual(new_book['postings'], [paid])
        # 既有结单可原样复领，不被新到账与新实扣改写。
        self.assertEqual(self.call('allocation', '/closings/old-book'), old_book)
        self.assertEqual(self.close('old-book'), old_book)

        self.weekend.restart()
        self.assertEqual(self.call('cashier', '/receipts/R'), paid)
        self.assertEqual(self.call('allocation', '/closings/old-book'), old_book)
        self.assertEqual(self.call('allocation', '/closings/new-book'), new_book)
        self.assertEqual(self.reallocate(), result)

    def test_old_actual_deduction_first_uncovers_reduction_returns_409(self):
        self.setup_shared_p()
        # R 已按旧分摊甲 4 实扣，回包遗失（收款端原执已落库）。
        self.lost_reply('R', 'P')
        receipt = self.call('cashier', '/receipts/R')
        self.assertEqual((receipt['allocations'], receipt['sequence']), ({'A': 4}, 1))
        self.assertEqual(self.ledger()['pending_requests'], [])

        rejected = self.reallocate(status=409)
        self.assertEqual(rejected, {'status': 'rejected', 'error': 'funds_already_occupied'})
        # 调减未生效：甲到账仍为 4，原担保与其他权利可继续使用。
        self.assertEqual(self.balances()['A']['deposited'], 4)
        self.assertEqual(self.call('allocation', '/payment-bases/P')['allocations'], {'A': 4})
        # 同号同参重投复领已确定的拒绝终局。
        self.assertEqual(self.reallocate(status=409), rejected)

        self.weekend.restart()
        # 原兑付号仍可领回原分摊与原序号，原核回入口照常办理。
        original = self.call('cashier', '/receipts/R')
        self.assertEqual(original, receipt)
        confirmed = self.call('allocation', '/receipts/R')
        self.assertEqual(confirmed, receipt)
        self.assertEqual(self.balances()['A']['spent'], 4)
        self.assertEqual(self.call('allocation', '/promises/P')['status'], 'fulfilled')

    def test_other_promise_guarantee_blocks_reallocation(self):
        self.setup_shared_p()  # P 原担保甲 4
        self.assessment('Q', 'shared', 2)
        self.assertEqual(self.promise('Q', 2, ['A', 'B'])['status'], 'committed')
        balances = self.balances()
        self.assertEqual((balances['A']['reserved'], balances['B']['reserved']), (4, 2))

        rejected = self.reallocate(status=409)
        self.assertEqual(rejected['error'], 'funds_already_occupied')
        # 两个承诺的原担保均原样保全。
        self.assertEqual(self.call('allocation', '/payment-bases/P')['allocations'], {'A': 4})
        self.assertEqual(self.call('allocation', '/payment-bases/Q')['allocations'], {'B': 2})
        self.assertEqual(self.balances()['A']['deposited'], 4)

        paid_p = self.redeem('R-P', 'P')
        paid_q = self.redeem('R-Q', 'Q')
        self.assertEqual(paid_p['allocations'], {'A': 4})
        self.assertEqual(paid_q['allocations'], {'B': 2})
        self.call('allocation', '/receipts/R-P')
        self.call('allocation', '/receipts/R-Q')
        book = self.close('book')
        self.assertEqual(book['deposited'], {'A': 4, 'B': 4})
        self.assertEqual(book['totals'], {'A': 4, 'B': 2})
        self.assertEqual([item['request_id'] for item in book['postings']], ['R-P', 'R-Q'])

    def test_pending_redemption_resumes_with_new_split_without_cancel(self):
        self.setup_shared_p()
        # 收款台取依据时配捐端依据暂时不可达：R 已建号但未实扣，返回 202。
        withheld = self.weekend.to_allocator.server.withheld
        withheld.add('/payment-bases/P')
        pending = self.redeem('R', 'P', status=202)
        self.assertEqual(pending, {'status': 'pending', 'request_id': 'R'})
        self.assertEqual(self.ledger()['pending_requests'], ['R'])
        withheld.clear()

        result = self.reallocate()
        self.assertEqual(result['allocations'], {'A': 1, 'B': 3})

        # 同号 R 重投续办，按新分摊首次实扣，无需撤单。
        paid = self.redeem('R', 'P')
        self.assertEqual((paid['allocations'], paid['sequence']), ({'A': 1, 'B': 3}, 1))
        self.assertEqual(self.ledger()['pending_requests'], [])
        self.call('allocation', '/receipts/R')
        book = self.close('book')
        self.assertEqual(book['totals'], {'A': 1, 'B': 3})

    def test_ledger_unavailable_returns_202_then_retry_completes(self):
        self.setup_shared_p()
        withheld = self.weekend.to_cashier.server.withheld
        withheld.add('/ledger/' + SESSION)
        pending = self.reallocate(status=202)
        self.assertEqual(pending, {'status': 'pending', 'correction_id': 'C'})
        # 未登记终局、未动账。
        self.assertEqual(self.balances()['A']['deposited'], 4)
        withheld.clear()
        result = self.reallocate()
        self.assertEqual(result['allocations'], {'A': 1, 'B': 3})
        self.assertEqual(self.reallocate(), result)

    def test_lost_correction_reply_replayed_through_relay(self):
        self.setup_shared_p()
        relay = self.weekend.to_allocator
        relay.server.drop_after = ('POST', '/reallocation-corrections')
        with self.assertRaises(PeerUnavailable):
            self.weekend.call('to_allocator', '/reallocation-corrections', correction_body())
        self.assertIsNone(relay.server.drop_after)
        # 服务端事务已办结且回包被转接器扣留；同号同参直连重投复领。
        result = self.reallocate()
        self.assertEqual(result['allocations'], {'A': 1, 'B': 3})
        self.assertEqual(self.call('allocation', '/payment-bases/P')['allocations'],
                         {'A': 1, 'B': 3})
        # 同号改参 → 409。
        changed = self.reallocate(correction_body(delta=-4), status=409)
        self.assertEqual(changed['error'], 'correction_conflict')
        self.assertEqual(self.reallocate(), result)

    def test_invalid_inputs_unknown_references_and_parameter_conflict(self):
        self.fund_to_four()
        self.assessment('P', 'shared', 4)
        self.promise('P', 4, ['A', 'B'])

        bad_cases = [
            (correction_body(delta=0), 'invalid_correction'),
            (correction_body(delta=3), 'invalid_correction'),
            (correction_body(delta=True), 'invalid_correction'),
            (correction_body(delta=-3.0), 'invalid_correction'),
            ({'correction_id': 'C', 'batch_id': 'top-a', 'delta': -3}, 'invalid_fields'),
            (correction_body(correction='C!'), 'invalid_identifier'),
            (correction_body(correction='C', batch='missing-batch'), 'deposit_not_found'),
            (correction_body(correction='C2', application='missing-promise'), 'promise_not_found'),
        ]
        for body, error in bad_cases:
            with self.subTest(body=body):
                self.assertEqual(self.call(
                    'allocation', '/reallocation-corrections', body, status=400
                    if error in ('invalid_correction', 'invalid_fields', 'invalid_identifier')
                    else 404)['error'], error)

        # 到账批与承诺不同场 → 409。
        with database(self.weekend.allocation_db) as db, transaction(db):
            db.execute("INSERT INTO accounts (session, fund, label, position) "
                       "VALUES ('other', 'A', '乙场甲', 1)")
            db.execute("INSERT INTO deposits (batch_id, session, fund, amount) "
                       "VALUES ('other-batch', 'other', 'A', 1)")
        cross = correction_body(correction='C3', batch='other-batch', application='P')
        self.assertEqual(self.reallocate(cross, status=409)['error'], 'session_mismatch')

        # 成功后同号改参一律 409（即使新引用不存在，也先命中终局参数冲突）。
        result = self.reallocate()
        self.assertEqual(result['allocations'], {'A': 1, 'B': 3})
        for body in (correction_body(delta=-4),
                     correction_body(batch='top-b'),
                     correction_body(application='Q')):
            self.assertEqual(self.reallocate(body, status=409)['error'], 'correction_conflict')
        self.assertEqual(self.reallocate(), result)

    def test_joint_correction_id_respects_plain_correction_namespace(self):
        self.deposit('top-a', 'A', 3)
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = main(['correct', '--db', str(self.weekend.allocation_db),
                            '--batch-id', 'top-a', '--correction-id', 'D', '--delta', '-1'])
        self.assertEqual(status, 0, err.getvalue())
        # D 已由本地普通更正登记；联办端点不得复用该更正号。
        rejected = self.reallocate(correction_body(correction='D', delta=-2,
                                                    application='unused'), status=409)
        self.assertEqual(rejected['error'], 'correction_conflict')

    def test_voucher_guarantee_is_preserved_in_successful_reallocation(self):
        # 更充足的到账：甲乙各 6。
        self.deposit('top-a', 'A', 3)
        self.deposit('top-b', 'B', 3)
        self.deposit('more-a', 'A', 2)
        self.deposit('more-b', 'B', 2)
        # 未结券先签发并在乙专项实扣 2、核回，释放甲许可留款。
        self.voucher('v-2', 2, ['A', 'B'])
        voucher_paid = self.redeem('z-voucher', 'v-2', fund='B')
        self.assertEqual(voucher_paid['allocations'], {'B': 2})
        self.call('allocation', '/receipts/z-voucher')
        # 普通承诺 P 4，按顺序原担保为甲 4。
        self.assessment('P', 'shared', 4)
        self.promise('P', 4, ['A', 'B'])
        self.assertEqual(self.balances()['A']['reserved'], 4)

        result = self.reallocate()
        self.assertEqual(result['allocations'], {'A': 3, 'B': 1})
        paid = self.redeem('R', 'P')
        self.assertEqual(paid['allocations'], {'A': 3, 'B': 1})
        self.call('allocation', '/receipts/R')
        book = self.close('book')
        self.assertEqual(book['deposited'], {'A': 3, 'B': 6})
        self.assertEqual(book['totals'], {'A': 3, 'B': 3})
        self.assertEqual([item['request_id'] for item in book['postings']],
                         ['z-voucher', 'R'])
