from contextlib import redirect_stderr, redirect_stdout
from io import StringIO

from promises.http import main
from service import database, transaction
from tests.support import WeekendTest, scenario


class FundsTests(WeekendTest):
    def test_assessment_applies_cap_and_feeds_payment(self):
        self.fund_to_four()
        result = self.assessment('wall', 'mural', 5)
        expected = {'amount': 8, 'funds': ['A', 'B']}
        actual = {key: result[key] for key in expected}
        self.assertEqual(actual, expected)
        promise = self.promise('wall', result['amount'], result['funds'])
        self.assertEqual(promise['assessment_id'], result['assessment_id'])
        paid = self.redeem('wall-pay', 'wall')
        self.assertEqual(paid['allocations'], {'A': 4, 'B': 4})
        confirmed = self.call('allocation', '/receipts/wall-pay')
        self.assertEqual(confirmed, paid)
        scenario('v1', {'donation': 5, 'multiplier': 2, 'cap': 8}, expected, actual,
                 {'A': 4, 'B': 4}, confirmed['allocations'],
                 ['eligibility/terms.py', 'eligibility/assessment.py', 'promises/admission.py', 'cashier/postings.py'],
                 '5 × 2 得 10，截为 8。两专项各 4，实际支付必为各 4。')

    def test_reinitialize_keeps_business_and_deposit_identity(self):
        original = self.deposit('top-a', 'A', 3)
        saved = self.assessment('kept', 'mural', 3)
        with database(self.weekend.allocation_db) as db, transaction(db):
            db.execute('UPDATE terms SET multiplier = ? WHERE project_id = ?', (1, 'mural'))
            db.execute('DELETE FROM deposits WHERE batch_id = ?', ('seed-b',))
        self.weekend.restart()
        self.weekend.restart()
        self.assertEqual(self.deposit('top-a', 'A', 3), original)
        self.assertEqual(self.deposit('top-a', 'A', 4, status=409)['error'], 'deposit_conflict')
        self.assertEqual(self.deposit('bad-a', 'A', True, status=400)['error'], 'invalid_amount')
        self.assertEqual(self.balances()['A']['deposited'], 4)
        self.assertEqual(self.balances()['B']['deposited'], 1)
        self.assertEqual(self.assessment('kept', 'mural', 3), saved)
        self.assertEqual(self.assessment('new', 'mural', 3)['amount'], 3)
        self.assertEqual(self.assessment('kept', 'mural', 4, status=409)['error'], 'assessment_conflict')

    def test_correction_survives_restart_and_preserves_coverage(self):
        self.deposit('top-a', 'A', 3)
        self.assessment('covered', 'dedicated', 2)
        self.promise('covered', 2, ['A'])

        def correct(correction, delta):
            out, err = StringIO(), StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                status = main(['correct', '--db', str(self.weekend.allocation_db), '--batch-id', 'top-a',
                               '--correction-id', correction, '--delta', str(delta)])
            return status, out.getvalue(), err.getvalue()

        first = correct('recheck', -1)
        self.assertEqual(first[0], 0, first)
        self.weekend.restart()
        self.assertEqual(correct('recheck', -1), first)
        self.assertIn('correction_conflict', correct('recheck', -2)[2])
        rejected = correct('too-low', -2)
        self.assertEqual(rejected[0], 2)
        self.assertIn('funds_already_occupied', rejected[2])
        self.assertEqual(self.deposit('top-a', 'A', 3)['amount'], 3)
        self.assertEqual(self.balances()['A'], {'fund': 'A', 'deposited': 3, 'spent': 0, 'reserved': 2, 'available': 1})
        self.assertEqual(self.redeem('covered-pay', 'covered')['allocations'], {'A': 2})
