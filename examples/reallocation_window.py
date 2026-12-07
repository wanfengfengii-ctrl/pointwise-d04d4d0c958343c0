from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from queue import Queue
from subprocess import PIPE, Popen, TimeoutExpired
import sys
from threading import Event, Lock, Thread
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urlsplit

from promises.http import correct_deposit
from service import RuleError
from tests.support import RelayHandler, SESSION, Weekend, redemption, scenario


class ProcessServer:
    def __init__(self, module, db_path, peer_flag, peer_url):
        self.process = Popen(
            [sys.executable, "-B", "-m", module, "serve", "--db", str(db_path),
             "--port", "0", peer_flag, peer_url],
            stdout=PIPE, text=True,
        )
        output = self.process.stdout
        ready = Queue(maxsize=1)
        reader = Thread(target=lambda: ready.put(output.readline()), daemon=True)
        reader.start()
        try:
            line = ready.get(timeout=10)
            address = urlsplit("//" + line.strip().rpartition(" ")[2])
            if address.hostname != "127.0.0.1" or not address.port:
                raise RuntimeError((module, line))
            self.url = f"http://{address.netloc}"
        except BaseException:
            self.stop()
            raise

    def stop(self):
        self.process.terminate()
        try:
            self.process.wait(timeout=5)
        except TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=5)
        finally:
            self.process.stdout.close()


class ProcessWeekend(Weekend):
    def restart(self):
        self._stop_services()
        self.allocation = ProcessServer("promises.http", self.allocation_db,
                                        "--cashier", self.to_cashier.url)
        self.to_allocator.server.target = self.allocation.url
        self.cashier = ProcessServer("cashier.http", self.cashier_db,
                                     "--allocation", self.to_allocator.url)
        self.to_cashier.server.target = self.cashier.url


@contextmanager
def hold_one_reply(relay, method, path):
    fetched = Future()
    release = Event()
    guard = Lock()
    dispatch = RelayHandler.dispatch

    def wait_after_read(handler, verb, route, body):
        result = dispatch(handler, verb, route, body)
        if handler.server is not relay.server or (verb, route) != (method, path):
            return result
        with guard:
            if fetched.done():
                return result
            fetched.set_result(result)
        if not release.wait(5):
            return 504, {"status": "fixture_timeout"}
        return result

    with patch.object(RelayHandler, "dispatch", wait_after_read):
        try:
            yield fetched
        finally:
            release.set()


def main():
    check = TestCase()
    old_split = {"A": 4}
    old_totals = {"A": 4, "B": 0}
    correction = {"correction_id": "C", "batch_id": "top-a", "delta": -3}
    with ProcessWeekend() as weekend:
        for fund, batch in (("A", "top-a"), ("B", "top-b")):
            code, result = weekend.call("allocation", "/deposits", {
                "session": SESSION, "fund": fund, "batch_id": batch, "amount": 3,
            })
            check.assertEqual(code, 200, result)
        code, result = weekend.call("allocation", "/assessments", {
            "application_id": "P", "project_id": "shared", "donation": 4,
        })
        check.assertEqual(code, 200, result)
        code, result = weekend.call("allocation", "/promises", {
            "session": SESSION, "application_id": "P", "amount": 4, "funds": ["A", "B"],
        })
        check.assertEqual(code, 200, result)
        with ThreadPoolExecutor(max_workers=1) as worker:
            with hold_one_reply(weekend.to_allocator, "GET", "/payment-bases/P") as fetched:
                payment = worker.submit(weekend.call, "cashier", "/redemptions", redemption("R", "P"))
                code, basis = fetched.result(timeout=3)
                check.assertEqual((code, basis["allocations"]), (200, old_split))
                check.assertEqual(weekend.call("cashier", "/ledger/" + SESSION), (200, {
                    "session": SESSION, "postings": [], "pending_requests": ["R"],
                }))
                with check.assertRaises(RuleError) as error:
                    correct_deposit(weekend.allocation_db, **correction)
                rejected = (error.exception.http_status, error.exception.code)
                check.assertEqual(rejected, (409, "funds_already_occupied"))
            code, paid = payment.result(timeout=5)
        check.assertEqual((code, paid["allocations"], paid["sequence"]), (200, old_split, 1))
        check.assertEqual(weekend.call("allocation", "/receipts/R"), (200, paid))
        code, closing = weekend.call("allocation", "/closings", {
            "session": SESSION, "statement_id": "window-book",
        })
        check.assertEqual(code, 200, closing)
        check.assertEqual(closing["deposited"], {"A": 4, "B": 4})
        check.assertEqual(closing["postings"], [paid])
        check.assertEqual(closing["totals"], old_totals)
        weekend.restart()
        check.assertEqual(weekend.call("cashier", "/receipts/R"), (200, paid))
        check.assertEqual(weekend.call("allocation", "/closings/window-book"), (200, closing))
    scenario("v1.reallocation_window", {"correction": correction, "request_id": "R"},
             {"correction_status": 409, "allocations": old_split, "sequence": 1},
             {"correction_status": rejected[0], "allocations": paid["allocations"], "sequence": paid["sequence"]},
             old_totals, closing["totals"], ["promises/http.py", "cashier/redemption.py", "closing/reconcile.py"],
             "V1 保留甲 4 担保，调减被拒，原请求首扣甲 4，结单照实记录。")


if __name__ == "__main__":
    main()
