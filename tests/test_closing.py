from tests.support import SESSION, WeekendTest, scenario


class ClosingTests(WeekendTest):
    def test_closing_waits_for_verifiable_redemption_and_reuses_id(self):
        self.assessment('one', 'dedicated', 1)
        self.promise('one', 1, ['A'])
        withheld = self.weekend.to_allocator.server.withheld
        withheld.add('/payment-bases/one')
        self.redeem('waiting', 'one', status=202)
        pending = self.close(status=202)
        self.assertEqual(pending['pending_requests'], ['waiting'])
        self.assertEqual(pending['reason'], 'redemptions_pending')
        self.assertEqual(self.call('allocation', '/closings/book', status=202), pending)
        self.assertEqual(self.call('allocation', '/closings', {'statement_id': 'book', 'session': 'other'},
                                   status=409)['error'], 'statement_conflict')
        withheld.remove('/payment-bases/one')
        self.lost_reply('waiting', 'one')
        self.weekend.to_cashier.server.withheld.add('/ledger/' + SESSION)
        self.assertEqual(self.close(status=202)['reason'], 'cashier_unavailable')
        self.weekend.to_cashier.server.withheld.clear()
        receipt = self.call('cashier', '/receipts/waiting')
        signed = self.close()
        self.assertEqual(signed['postings'], [receipt])
        self.assertEqual(signed['totals'], {'A': 1, 'B': 0})
        self.assertEqual(self.call('allocation', '/promises/one')['status'], 'fulfilled')
        self.weekend.restart()
        self.weekend.to_cashier.server.withheld.add('/ledger/' + SESSION)
        self.assertEqual(self.call('allocation', '/closings/book'), signed)
        self.assertEqual(self.close(), signed)
        self.call('allocation', '/closings/unknown', status=404)

    def test_source_totals_follow_actual_postings_in_sequence_order(self):
        self.fund_to_four()
        self.voucher()
        offline = self.redeem('z-first', 'v-2', fund='B')
        self.assertEqual(self.call('allocation', '/receipts/z-first'), offline)
        self.assessment('one', 'dedicated', 1)
        self.promise('one', 1, ['A'])
        online = self.redeem('a-second', 'one')
        signed = self.close()
        expected = {'A': 1, 'B': 2}
        self.assertEqual(signed['totals'], expected)
        self.assertEqual(signed['deposited'], {'A': 4, 'B': 4})
        self.assertEqual(signed['postings'], [offline, online])
        self.assertEqual([item['sequence'] for item in signed['postings']], [1, 2])
        self.deposit('late-a', 'A', 1)
        self.weekend.restart()
        history = self.call('allocation', '/closings/book')
        self.assertEqual(history, signed)
        self.assertEqual(self.close('later')['deposited'], {'A': 5, 'B': 4})
        scenario('v8.source_totals', {'permit': ['A', 'B'], 'voucher_B': 2, 'ordinary_A': 1},
                 expected, signed['totals'], ['z-first', 'a-second'],
                 [item['request_id'] for item in history['postings']],
                 ['cashier/postings.py', 'closing/reconcile.py', 'closing/statements.py', 'closing/history.py'],
                 '券实际扣乙 2，普通实扣甲 1。先扣券后扣普通，按原序号保留。')
