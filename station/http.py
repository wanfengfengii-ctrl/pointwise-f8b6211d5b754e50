import json
import sqlite3
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import unquote, urlsplit
from urllib.request import Request, urlopen

from station.db import Problem, encode, json_object


_MAX_BODY = 1024 * 1024


class StationServer(ThreadingHTTPServer):
    def __init__(self, port, handler, database, configuration=None):
        self.database = Path(database)
        self.configuration = configuration
        super().__init__(('127.0.0.1', port), handler)

    @property
    def url(self):
        return f'http://127.0.0.1:{self.server_port}'


class JsonHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.handle_json()

    def do_POST(self):
        self.handle_json()

    def handle_json(self):
        try:
            path = urlsplit(self.path).path
            parts = tuple(unquote(segment) for segment in path.split('/')[1:])
            body = self.read_json() if self.command == 'POST' else {}
            result = self.dispatch(self.command, parts, body)
        except Problem as problem:
            self.send_json(problem.status, problem.payload)
        except sqlite3.OperationalError as error:
            self.log_error('SQLite: %s', error)
            self.send_json(503, {'error': 'ledger_unavailable'})
        else:
            if isinstance(result, tuple) and len(result) == 2 and isinstance(result[0], int):
                self.send_json(result[0], result[1])
            else:
                self.send_json(200, result)

    def read_json(self):
        try:
            size = int(self.headers.get('Content-Length', ''))
        except ValueError as error:
            raise Problem(400, 'content_length_required') from error
        if size < 1 or size > _MAX_BODY:
            raise Problem(400, 'invalid_body_size')
        try:
            return json_object(json.loads(self.rfile.read(size)))
        except (ValueError, RecursionError) as error:
            raise Problem(400, 'invalid_json') from error

    def send_json(self, status, payload):
        data = encode(payload).encode('utf-8')
        try:
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def log_request(self, code='-', size='-'):
        pass


def request_json(base_url, path, body=None):
    if body is None:
        request = Request(base_url + path)
    else:
        request = Request(base_url + path, data=encode(body).encode('utf-8'),
                          headers={'Content-Type': 'application/json'}, method='POST')
    try:
        with urlopen(request, timeout=5) as response:
            status = response.status
            payload = json.load(response)
    except HTTPError as error:
        with error:
            try:
                payload = json.load(error)
                code = payload.pop('error')
            except (ValueError, TypeError, AttributeError, KeyError) as invalid:
                raise Problem(502, 'invalid_service_response') from invalid
        raise Problem(error.code, code, **payload) from error
    except (OSError, HTTPException) as error:
        raise Problem(503, 'service_unavailable') from error
    except ValueError as error:
        raise Problem(502, 'invalid_service_response') from error
    if status != 200:
        # Non-error statuses such as 202 still carry an error object in this API.
        code = payload.pop('error') if isinstance(payload, dict) and 'error' in payload else 'service_unavailable'
        details = payload if isinstance(payload, dict) else {}
        raise Problem(status, code, **details)
    return payload
