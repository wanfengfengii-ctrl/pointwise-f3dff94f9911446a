import inspect
import json
import sqlite3
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class Fault(Exception):
    def __init__(self, code, status=409):
        super().__init__(code)
        self.code = code
        self.status = status


class Unavailable(Exception):
    pass


class Accepted(Exception):
    def __init__(self, payload):
        super().__init__('accepted')
        self.payload = payload


def dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


@contextmanager
def database(path, write=False):
    connection = sqlite3.connect(path, timeout=8)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute('PRAGMA foreign_keys = ON')
        connection.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        with connection:
            yield connection
    finally:
        connection.close()


def initialize(path, *scripts):
    connection = sqlite3.connect(path, timeout=8)
    try:
        connection.executescript('BEGIN IMMEDIATE;\n' + '\n'.join(scripts) + '\nCOMMIT;')
    finally:
        connection.close()


def lookup(db, sql, *args):
    return db.execute(sql, args).fetchone()


def read_record(cls, row):
    return cls(**dict(row)) if row is not None else None


def post(origin, route, **payload):
    request = Request(f'{origin}/{route}', data=dump(payload).encode(),
                      headers={'Content-Type': 'application/json'}, method='POST')
    try:
        with urlopen(request, timeout=8) as response:
            return json.load(response)
    except HTTPError as error:
        with error:
            if error.code == 503:
                raise Unavailable() from error
            try:
                code = json.load(error)['error']
            except (ValueError, KeyError, TypeError) as malformed:
                raise Unavailable() from malformed
            raise Fault(code, error.code) from None
    except (URLError, OSError, ValueError) as error:
        raise Unavailable() from error


def valid_argument(value, annotation):
    from typing import get_args

    allowed = get_args(annotation) or (annotation,)
    if type(value) not in allowed:
        return False
    if type(value) is int:
        return 0 <= value <= 2**63 - 1
    if type(value) is str:
        return bool(value.strip()) and len(value) <= 128
    return True


class JsonHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def read_body(self):
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 65536:
                raise ValueError()
            payload = json.loads(self.rfile.read(length))
        except (UnicodeError, ValueError):
            raise Fault('invalid_json', 400) from None
        if not isinstance(payload, dict):
            raise Fault('expected_object', 400)
        return payload

    def send_body(self, status, payload):
        raw = dump(payload).encode()
        try:
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def do_POST(self):
        try:
            endpoint = self.server.routes.get(self.path)
            if endpoint is None:
                raise Fault('unknown_route', 404)
            payload = self.read_body()
            signature = inspect.signature(endpoint)
            try:
                arguments = signature.bind(**payload)
            except TypeError:
                raise Fault('invalid_arguments', 400) from None
            for name, value in arguments.arguments.items():
                if not valid_argument(value, signature.parameters[name].annotation):
                    raise Fault('invalid_arguments', 400)
            result = endpoint(**payload)
        except Fault as error:
            self.send_body(error.status, {'error': error.code})
        except Accepted as accepted:
            self.send_body(202, accepted.payload)
        except Unavailable:
            self.send_body(503, {'error': 'switch_unavailable'})
        else:
            self.send_body(200, result)


def http_server(port, handler, routes):
    server = ThreadingHTTPServer(('127.0.0.1', port), handler)
    server.routes = routes
    return server


def origin(server):
    return f'http://127.0.0.1:{server.server_port}'
