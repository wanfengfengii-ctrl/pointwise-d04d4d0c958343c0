from tests.support import SESSION, WeekendTest


class PromiseTests(WeekendTest):
    def test_cross_fund_promise_is_fully_payable(self):
        self.fund_to_four()
        self.assessment('class', 'shared', 6)
        promise = self.promise('class', 6, ['B', 'A'])
        self.assertEqual(promise['status'], 'committed')
        self.assertEqual(self.promise('class', 6, ['A', 'B']), promise)
        self.assertEqual([self.balances()[fund]['reserved'] for fund in ('A', 'B')], [4, 2])
        paid = self.redeem('class-pay', 'class')
        self.assertEqual(paid['allocations'], {'A': 4, 'B': 2})
        self.assertEqual(self.call('allocation', '/receipts/class-pay'), paid)
        self.assertEqual(self.call('allocation', '/promises/class')['status'], 'fulfilled')

    def test_ineligible_projects_and_scope_binding(self):
        self.fund_to_four()
        self.assertEqual(self.assessment('outside', 'outside', 1, status=422)['error'], 'no_terms')
        self.assertEqual(self.assessment('outside', 'unfunded', 1, status=422)['error'], 'no_eligible_fund')
        self.assertEqual(self.promise('outside', 1, ['B'], status=422)['error'], 'assessment_required')
        self.call('allocation', '/promises/outside', status=404)
        self.assessment('etching', 'dedicated', 2)
        self.assertEqual(self.promise('etching', 2, ['B'], status=409)['error'], 'assessment_mismatch')
        self.assertEqual(self.balances()['B']['available'], 4)
        self.assertEqual(self.promise('etching', 2, ['A'])['status'], 'committed')

    def test_only_one_outstanding_voucher_per_session(self):
        self.fund_to_four()
        permit = self.voucher()
        again = self.call('allocation', '/vouchers',
                          {'session': SESSION, 'voucher_id': 'v-2', 'amount': 2, 'funds': ['B', 'A']})
        self.assertEqual(again, permit)
        second = {'session': SESSION, 'voucher_id': 'other', 'amount': 1, 'funds': ['B']}
        self.assertEqual(self.call('allocation', '/vouchers', second, status=409)['error'], 'voucher_outstanding')
        self.assertEqual(self.call('cashier', '/voucher-pickups', {'voucher_id': 'other'}, status=404)['error'],
                         'voucher_not_found')
        self.redeem('v-pay', 'v-2', fund='A')
        self.call('allocation', '/receipts/v-pay')
        self.assertEqual(self.call('allocation', '/vouchers', second)['status'], 'issued')

    def test_unconfirmed_voucher_preserves_pending_application(self):
        self.fund_to_four()
        self.voucher()
        self.lost_reply('first-pay', 'v-2', 'A')
        self.assessment('dedicated-3', 'dedicated', 3)
        pending = self.promise('dedicated-3', 3, ['A'], status=202)
        self.assertEqual(pending['status'], 'pending')
        status = self.call('allocation', '/balances/' + SESSION)
        self.assertEqual(status['pending_applications'], ['dedicated-3'])
        self.assertEqual(status['open_promises'], [])
        self.assertEqual(self.balances()['A']['reserved'], 2)
        self.assertEqual(self.promise('dedicated-3', 2, ['A'], status=409)['error'], 'assessment_mismatch')
        self.assertEqual(self.call('allocation', '/receipts/first-pay')['allocations'], {'A': 2})
        self.assertEqual(self.promise('dedicated-3', 3, ['A'], status=409)['status'], 'insufficient')
        self.assertEqual(self.balances()['A']['available'], 2)
        self.assertEqual(self.balances()['B']['available'], 4)

    def test_pending_application_can_become_commitment(self):
        self.fund_to_four()
        self.voucher()
        self.assessment('printing', 'dedicated', 3)
        self.promise('printing', 3, ['A'], status=202)
        self.redeem('v-pay', 'v-2', fund='B')
        self.call('allocation', '/receipts/v-pay')
        result = self.promise('printing', 3, ['A'])
        self.assertEqual(result['status'], 'committed')
        self.assertEqual(self.promise('printing', 3, ['A']), result)
        self.assertEqual(self.balances()['A']['reserved'], 3)
