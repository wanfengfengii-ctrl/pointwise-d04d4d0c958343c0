import argparse
import sys
from dataclasses import asdict

from closing.exceptions import get_pending_closing, initialize_exceptions
from closing.history import get_statement
from closing.statements import initialize_statements, sign_statement
from eligibility.assessment import assess
from eligibility.decisions import initialize_decisions
from eligibility.projects import ensure_project, initialize_projects
from eligibility.terms import ensure_terms, initialize_terms
from funds.corrections import record_correction
from funds.deposits import find_deposit, record_deposit
from funds.initialization import initialize_funds, load_fixture
from promises.admission import admit_promise, issue_voucher
from promises.obligations import get_obligation, initialize_obligations
from promises.queries import (financial_balances, get_application_result, get_payment_basis,
                              get_voucher_permit, initialize_applications, promise_result, session_status)
from promises.reallocation import initialize_reallocations, process_reallocation
from promises.reservations import apply_confirmed_posting, get_confirmed_posting, initialize_reservations
from service import (JsonHandler, PeerUnavailable, RuleError, build_server, database, encode,
                     fields, identifier, request_json, route_id, transaction)


def initialize_allocation_store(db_path, fixture_path=None):
    fixture = load_fixture(fixture_path)
    with database(db_path) as db, transaction(db):
        initialize_funds(db, fixture)
        initialize_projects(db)
        initialize_terms(db)
        initialize_decisions(db)
        initialize_obligations(db)
        initialize_reservations(db)
        initialize_applications(db)
        initialize_reallocations(db)
        initialize_exceptions(db)
        initialize_statements(db)
        for project in fixture['projects']:
            ensure_project(db, **project)
        for terms in fixture['terms']:
            ensure_terms(db, **terms)


def correct_deposit(db_path, correction_id, batch_id, delta):
    with database(db_path) as db, transaction(db):
        batch = find_deposit(db, identifier(batch_id))
        if batch is None:
            raise RuleError(404, 'deposit_not_found')
        balance = next(row for row in financial_balances(db, batch.session) if row.fund == batch.fund)
        return record_correction(db, correction_id, batch_id, delta, occupied=balance.spent + balance.reserved)


class AllocationRequestHandler(JsonHandler):
    def dispatch(self, method, path, body):
        with database(self.server.db_path) as db:
            if method == 'POST':
                with transaction(db):
                    return self._post(db, path, body)
            request_id = route_id(path, '/receipts/')
            if request_id is not None:
                with transaction(db):
                    return self._confirm_receipt(db, request_id)
            with transaction(db, write=False):
                return self._read(db, path)

    def _post(self, db, path, body):
        if path == '/deposits':
            fields(body, 'session', 'fund', 'batch_id', 'amount')
            return 200, {'status': 'recorded', **asdict(record_deposit(db, **body))}
        if path == '/assessments':
            fields(body, 'application_id', 'project_id', 'donation')
            return 200, {'status': 'assessed', **asdict(assess(db, **body))}
        if path == '/promises':
            fields(body, 'session', 'application_id', 'amount', 'funds')
            result = admit_promise(db, **body)
            code = {'pending': 202, 'insufficient': 409}.get(result['status'], 200)
            return code, result
        if path == '/vouchers':
            fields(body, 'session', 'voucher_id', 'amount', 'funds')
            return 200, issue_voucher(db, **body)
        if path == '/reallocation-corrections':
            fields(body, 'correction_id', 'batch_id', 'delta', 'application_id')
            return process_reallocation(
                db, correction_id=body['correction_id'], batch_id=body['batch_id'],
                delta=body['delta'], application_id=body['application_id'],
                fetch_ledger=self._snapshot)
        if path == '/closings':
            fields(body, 'session', 'statement_id')
            result = sign_statement(db, **body, fetch_snapshot=self._snapshot)
            return (202 if result['status'] == 'pending' else 200), result
        raise RuleError(404, 'unknown_route')

    def _read(self, db, path):
        if (session := route_id(path, '/balances/')) is not None:
            return 200, session_status(db, session)
        if (application := route_id(path, '/promises/')) is not None:
            obligation = get_obligation(db, application)
            if obligation is not None:
                return 200, promise_result(obligation)
            result = get_application_result(db, application)
            if result is None:
                raise RuleError(404, 'promise_not_found')
            return (202 if result['status'] == 'pending' else 409), result
        if (application := route_id(path, '/payment-bases/')) is not None:
            result = get_payment_basis(db, application)
            return (200, result) if result is not None else (202, {'status': 'pending'})
        if (voucher := route_id(path, '/voucher-permits/')) is not None:
            return 200, get_voucher_permit(db, voucher)
        if (statement := route_id(path, '/closings/')) is not None:
            result = get_statement(db, statement)
            if result is not None:
                return 200, result
            pending = get_pending_closing(db, statement)
            if pending is not None:
                return 202, {'status': 'pending', **asdict(pending)}
            raise RuleError(404, 'statement_not_found')
        raise RuleError(404, 'unknown_route')

    def _confirm_receipt(self, db, request_id):
        previous = get_confirmed_posting(db, request_id)
        if previous is not None:
            return 200, previous
        try:
            code, receipt = request_json(self.server.peer_url, '/receipts/' + request_id)
        except PeerUnavailable:
            return 202, {'status': 'pending', 'request_id': request_id}
        if code != 200:
            return code, receipt
        if receipt.get('request_id') != request_id:
            raise RuleError(409, 'posting_conflict')
        return 200, apply_confirmed_posting(db, receipt)

    def _snapshot(self, session):
        try:
            code, result = request_json(self.server.peer_url, '/ledger/' + session)
        except PeerUnavailable:
            return None
        return result if code == 200 else None


def serve_allocation(db_path, cashier_url, port=0, fixture_path=None):
    initialize_allocation_store(db_path, fixture_path)
    return build_server(AllocationRequestHandler, db_path, cashier_url, port)


def main(argv=None):
    parser = argparse.ArgumentParser(description='青禾义卖配捐端')
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('init', 'serve', 'correct'):
        command = commands.add_parser(name)
        command.add_argument('--db', required=True)
        command.add_argument('--fixture')
        if name == 'serve':
            command.add_argument('--port', type=int, default=8101)
            command.add_argument('--cashier', required=True)
        if name == 'correct':
            command.add_argument('--batch-id', required=True)
            command.add_argument('--correction-id', required=True)
            command.add_argument('--delta', type=int, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == 'serve':
            with serve_allocation(args.db, args.cashier, args.port, args.fixture) as server:
                print(f'Allocation listening on 127.0.0.1:{server.server_port}', flush=True)
                server.serve_forever()
        else:
            initialize_allocation_store(args.db, args.fixture)
            if args.command == 'correct':
                result = correct_deposit(args.db, args.correction_id, args.batch_id, args.delta)
                print(encode({'status': 'corrected', **asdict(result)}))
    except RuleError as error:
        print(encode({'status': 'rejected', 'error': error.code}), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
