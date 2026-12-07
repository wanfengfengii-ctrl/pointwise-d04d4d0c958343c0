import json
import re
import sqlite3
from contextlib import contextmanager
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


MAX_INTEGER = (1 << 63) - 1
KEY = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\Z')


class RuleError(Exception):
    def __init__(self, http_status, code):
        super().__init__(code)
        self.http_status = http_status
        self.code = code


class PeerUnavailable(Exception):
    pass


def fields(payload, *names):
    if not isinstance(payload, dict) or payload.keys() != set(names):
        raise RuleError(400, 'invalid_fields')


def identifier(value):
    if not isinstance(value, str) or not KEY.fullmatch(value):
        raise RuleError(400, 'invalid_identifier')
    return value


def units(value):
    if type(value) is not int or not 0 < value <= MAX_INTEGER:
        raise RuleError(400, 'invalid_amount')
    return value


def signed_units(value):
    if type(value) is not int or value == 0 or abs(value) > MAX_INTEGER:
        raise RuleError(400, 'invalid_correction')
    return value


def fund_scope(value):
    if not isinstance(value, list) or not 1 <= len(value) <= 2:
        raise RuleError(400, 'invalid_funds')
    funds = tuple(sorted(identifier(fund) for fund in value))
    if len(set(funds)) != len(funds):
        raise RuleError(400, 'invalid_funds')
    return funds


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


@contextmanager
def database(path):
    db = sqlite3.connect(path, timeout=5, isolation_level=None)
    db.row_factory = sqlite3.Row
    try:
        db.execute('PRAGMA foreign_keys = ON')
        yield db
    finally:
        db.close()


@contextmanager
def transaction(db, *, write=True):
    db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def request_json(base, path, payload=None, *, timeout=2):
    data = None if payload is None else encode(payload).encode('utf-8')
    request = Request(base.rstrip('/') + path, data, {'Content-Type': 'application/json'})
    try:
        try:
            response = urlopen(request, timeout=timeout)
        except HTTPError as error:
            response = error
        with response:
            if response.code >= 500:
                raise PeerUnavailable(path)
            result = json.load(response)
            if not isinstance(result, dict):
                raise PeerUnavailable(path)
            return response.code, result
    except (OSError, HTTPException, ValueError) as error:
        raise PeerUnavailable(path) from error


def route_id(path, prefix):
    if path.startswith(prefix):
        return identifier(path[len(prefix):])
    return None


class JsonHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self._handle('GET')

    def do_POST(self):
        self._handle('POST')

    def _body(self):
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 65536:
                raise ValueError('invalid body size')
            return json.loads(self.rfile.read(length))
        except (ValueError, UnicodeError) as error:
            raise RuleError(400, 'invalid_json') from error

    def _handle(self, method):
        try:
            body = self._body() if method == 'POST' else None
            code, result = self.dispatch(method, urlsplit(self.path).path, body)
        except RuleError as error:
            code, result = error.http_status, {'status': 'rejected', 'error': error.code}
        except PeerUnavailable:
            code, result = 503, {'status': 'unavailable', 'error': 'peer_unavailable'}
        self.reply(code, result)

    def reply(self, code, result):
        data = encode(result).encode('utf-8')
        try:
            self.send_response(code)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, fmt, *args):
        pass


def build_server(handler, db_path, peer_url, port):
    server = ThreadingHTTPServer(('127.0.0.1', port), handler)
    server.db_path = db_path
    server.peer_url = peer_url
    return server
