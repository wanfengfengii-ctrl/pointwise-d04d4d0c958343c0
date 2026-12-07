import argparse
from dataclasses import asdict

from cashier.postings import initialize_postings, list_postings
from cashier.receipts import get_receipt, receipt_for_posting
from cashier.redemption import redeem
from cashier.requests import initialize_requests, list_unverified_requests
from cashier.vouchers import get_voucher, initialize_vouchers, receive_voucher
from service import (JsonHandler, PeerUnavailable, RuleError, build_server, database,
                     fields, identifier, request_json, route_id, transaction)


def initialize_cashier_store(db_path):
    with database(db_path) as db, transaction(db):
        initialize_vouchers(db)
        initialize_requests(db)
        initialize_postings(db)


class CashierRequestHandler(JsonHandler):
    def dispatch(self, method, path, body):
        with database(self.server.db_path) as db:
            if method == 'POST' and path == '/voucher-pickups':
                return self._pickup(db, body)
            if method == 'POST' and path == '/redemptions':
                result = redeem(db, body, self._payment_basis)
                return (202 if result['status'] == 'pending' else 200), result
            if method == 'GET':
                with transaction(db, write=False):
                    return self._read(db, path)
            raise RuleError(404, 'unknown_route')

    def _pickup(self, db, body):
        fields(body, 'voucher_id')
        voucher_id = identifier(body['voucher_id'])
        previous = get_voucher(db, voucher_id)
        if previous is not None:
            return 200, {'status': 'received', **asdict(previous)}
        try:
            code, permit = request_json(self.server.peer_url, '/voucher-permits/' + voucher_id)
        except PeerUnavailable:
            return 202, {'status': 'pending', 'voucher_id': voucher_id}
        if code != 200:
            return code, permit
        if permit.get('voucher_id') != voucher_id:
            raise RuleError(409, 'voucher_permit_conflict')
        with transaction(db):
            return 200, {'status': 'received', **asdict(receive_voucher(db, permit))}

    def _payment_basis(self, source_id):
        return request_json(self.server.peer_url, '/payment-bases/' + source_id)

    def _read(self, db, path):
        if (request_id := route_id(path, '/receipts/')) is not None:
            result = get_receipt(db, request_id)
            return (202 if result['status'] == 'pending' else 200), result
        if (session := route_id(path, '/ledger/')) is not None:
            postings = [asdict(receipt_for_posting(item)) for item in list_postings(db, session)]
            pending = [item.request_id for item in list_unverified_requests(db, session)]
            return 200, {'session': session, 'postings': postings, 'pending_requests': pending}
        raise RuleError(404, 'unknown_route')


def serve_cashier(db_path, allocation_url, port=0):
    initialize_cashier_store(db_path)
    return build_server(CashierRequestHandler, db_path, allocation_url, port)


def main(argv=None):
    parser = argparse.ArgumentParser(description='青禾义卖收款端')
    commands = parser.add_subparsers(dest='command', required=True)
    init = commands.add_parser('init')
    init.add_argument('--db', required=True)
    serve = commands.add_parser('serve')
    serve.add_argument('--db', required=True)
    serve.add_argument('--port', type=int, default=8102)
    serve.add_argument('--allocation', required=True)
    args = parser.parse_args(argv)
    if args.command == 'init':
        initialize_cashier_store(args.db)
        return 0
    try:
        with serve_cashier(args.db, args.allocation, args.port) as server:
            print(f'Cashier listening on 127.0.0.1:{server.server_port}', flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
