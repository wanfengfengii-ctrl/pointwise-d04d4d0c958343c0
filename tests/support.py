import json
import socket
import unittest
from contextlib import ExitStack
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from cashier.http import serve_cashier
from promises.http import serve_allocation
from service import JsonHandler, PeerUnavailable, request_json


SESSION = 'weekend'


class RelayHandler(JsonHandler):
    def dispatch(self, method, path, body):
        if path in self.server.withheld or self.server.target is None:
            return 503, {'status': 'unavailable'}
        code, result = request_json(self.server.target, path, body)
        if self.server.drop_after == (method, path):
            self.server.drop_after = None
            self.close_connection = True
            self.connection.shutdown(socket.SHUT_RDWR)
        return code, result


class RunningServer:
    def __init__(self, server):
        self.server = server
        self.url = f'http://127.0.0.1:{server.server_port}'
        self.thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


def relay():
    server = ThreadingHTTPServer(('127.0.0.1', 0), RelayHandler)
    server.withheld = set()
    server.drop_after = None
    server.target = None
    return RunningServer(server)


class Weekend:
    def __enter__(self):
        with ExitStack() as stack:
            root = Path(stack.enter_context(TemporaryDirectory(prefix='qinghe-')))
            self.allocation_db = root / 'allocation.sqlite3'
            self.cashier_db = root / 'cashier.sqlite3'
            self.to_allocator = relay()
            stack.callback(self.to_allocator.stop)
            self.to_cashier = relay()
            stack.callback(self.to_cashier.stop)
            self.allocation = None
            self.cashier = None
            stack.callback(self._stop_services)
            self.restart()
            self.cleanup = stack.pop_all()
        return self

    def __exit__(self, *exc):
        self.cleanup.close()

    def stop_allocation(self):
        if self.allocation is not None:
            self.allocation.stop()
            self.allocation = None
            self.to_allocator.server.target = None

    def _stop_services(self):
        self.stop_allocation()
        if self.cashier is not None:
            self.cashier.stop()
            self.cashier = None
            self.to_cashier.server.target = None

    def restart(self):
        self._stop_services()
        self.allocation = RunningServer(serve_allocation(self.allocation_db, self.to_cashier.url))
        self.to_allocator.server.target = self.allocation.url
        self.cashier = RunningServer(serve_cashier(self.cashier_db, self.to_allocator.url))
        self.to_cashier.server.target = self.cashier.url

    def call(self, side, path, body=None):
        return request_json(getattr(self, side).url, path, body, timeout=4)


class WeekendTest(unittest.TestCase):
    def setUp(self):
        self.weekend = self.enterContext(Weekend())

    def call(self, side, path, body=None, *, status=200):
        code, result = self.weekend.call(side, path, body)
        self.assertEqual(code, status, (path, result))
        return result

    def deposit(self, batch, fund, amount, *, status=200):
        return self.call('allocation', '/deposits',
                         {'session': SESSION, 'batch_id': batch, 'fund': fund, 'amount': amount}, status=status)

    def fund_to_four(self):
        self.deposit('top-a', 'A', 3)
        self.deposit('top-b', 'B', 3)

    def assessment(self, application, project, donation, *, status=200):
        return self.call('allocation', '/assessments',
                         {'application_id': application, 'project_id': project, 'donation': donation}, status=status)

    def promise(self, application, amount, funds, *, status=200):
        return self.call('allocation', '/promises',
                         {'application_id': application, 'session': SESSION, 'amount': amount, 'funds': funds},
                         status=status)

    def voucher(self, voucher_id='v-2', amount=2, funds=None):
        scope = ['A', 'B'] if funds is None else funds
        permit = self.call('allocation', '/vouchers',
                           {'session': SESSION, 'voucher_id': voucher_id, 'amount': amount, 'funds': scope})
        local = self.call('cashier', '/voucher-pickups', {'voucher_id': voucher_id})
        self.assertEqual((local['amount'], local['funds'], local['used']), (amount, permit['funds'], False))
        return permit

    def redeem(self, request_id, source_id, *, fund=None, status=200):
        return self.call('cashier', '/redemptions', redemption(request_id, source_id, fund), status=status)

    def lost_reply(self, request_id, source_id, fund=None):
        relay_server = self.weekend.to_cashier
        relay_server.server.drop_after = ('POST', '/redemptions')
        with self.assertRaises(PeerUnavailable):
            self.weekend.call('to_cashier', '/redemptions', redemption(request_id, source_id, fund))
        self.assertIsNone(relay_server.server.drop_after)

    def ledger(self):
        return self.call('cashier', '/ledger/' + SESSION)

    def balances(self):
        result = self.call('allocation', '/balances/' + SESSION)
        return {item['fund']: item for item in result['balances']}

    def close(self, statement='book', *, status=200):
        return self.call('allocation', '/closings', {'session': SESSION, 'statement_id': statement}, status=status)


def redemption(request_id, source_id, fund=None):
    payload = {'request_id': request_id, 'session': SESSION, 'source_id': source_id,
               'kind': 'promise' if fund is None else 'voucher'}
    if fund is not None:
        payload['fund'] = fund
    return payload


def scenario(case_id, inputs, expected, actual, downstream_expected, downstream_actual, paths, oracle):
    record = {'case_id': case_id, 'input': inputs, 'expected': expected, 'actual': actual,
              'downstream_expected': downstream_expected, 'downstream_actual': downstream_actual,
              'code_paths': paths, 'oracle': oracle}
    print('POINTWISE_SCENARIO ' + json.dumps(record, ensure_ascii=False, sort_keys=True))


def demo():
    sample = Path(__file__).resolve().parents[1] / 'examples' / 'requests.json'
    with sample.open(encoding='utf-8') as source:
        requests = json.load(source)
    check = unittest.TestCase()
    results = {}
    with Weekend() as weekend:
        for step in requests:
            code, result = weekend.call(step['side'], step['path'], step.get('body'))
            check.assertEqual(code, 200, (step['id'], result))
            results[step['id']] = result
        weekend.restart()
        code, history = weekend.call('allocation', '/closings/weekend-book')
        check.assertEqual(code, 200)
    split = results['shared-paid']['allocations']
    statement = results['closing']
    expected = {'A': 2, 'B': 1}
    totals = {'A': 4, 'B': 3}
    check.assertEqual(results['voucher-paid'], results['voucher-confirmed'])
    check.assertEqual(split, expected)
    check.assertEqual(results['dedicated-confirmed']['allocations'], {'A': 2})
    check.assertEqual(statement['totals'], totals)
    check.assertEqual(statement['postings'], [results[name] for name in ('voucher-paid', 'shared-paid', 'dedicated-paid')])
    check.assertEqual(results['history'], statement)
    check.assertEqual(history, statement)
    scenario('v6.ordinary_after_offline', {'deposited': {'A': 4, 'B': 4}, 'voucher_B': 2,
             'dedicated_A': 2, 'shared': 3}, expected, split, totals, statement['totals'],
             ['promises/admission.py', 'cashier/redemption.py', 'closing/reconcile.py'],
             'B 扣券后余 2。A 保留 2 给专用承诺，普通 3 取 A2 B1。逐笔相加得 A4 B3。')
    print(json.dumps(statement, ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    demo()
