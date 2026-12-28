# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Operator-only Unix broker transport. This module has no database or browser input."""
import http.client
import io
import ipaddress
import json
import re
import socket
from dataclasses import dataclass
from pathlib import PurePosixPath
from time import monotonic

UUID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
SUBJECT = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}')
ISSUER = re.compile(r'[a-zA-Z0-9._-]{1,128}')
MAX_RESPONSE = 8192
TIMEOUT = 1.5
REFUSED = 'support_broker_refused'
AUTHORITY_KEYS = frozenset({'entry_id', 'workspace_id', 'issuer', 'subject', 'grant_id', 'employee_id', 'employee_name', 'reason'})


def _fail(message=REFUSED):
    raise ValueError(message) from None


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            _fail()
        result[key] = value
    return result


@dataclass(frozen=True, slots=True)
class BrokerConfig:
    database: str
    workspace_id: str
    socket_path: str
    peers: frozenset[str]


def load_broker_config(settings, database, commercial_mode):
    if commercial_mode != 'saas' or not settings.get('LIWAN_SUPPORT_WORKSPACES'):
        return None
    try:
        workspaces = json.loads(settings['LIWAN_SUPPORT_WORKSPACES'], object_pairs_hook=_unique)
        if not isinstance(workspaces, dict) or any(
            not isinstance(db, str) or not db or not isinstance(value, str) or not UUID.fullmatch(value)
            for db, value in workspaces.items()
        ) or len(set(workspaces.values())) != len(workspaces):
            _fail()
        if database not in workspaces:
            return None
        path = settings.get('LIWAN_SUPPORT_BROKER_SOCKET', '')
        if not isinstance(path, str) or not path.startswith('/') or '\x00' in path or '..' in PurePosixPath(path).parts:
            _fail()
        peers = json.loads(settings.get('LIWAN_SUPPORT_ENTRY_PEERS', '[]'))
        if not isinstance(peers, list) or not peers or any(not isinstance(peer, str) for peer in peers):
            _fail()
        normalized = frozenset(str(ipaddress.ip_address(peer)) for peer in peers)
        return BrokerConfig(database, workspaces[database], path, normalized)
    except (ValueError, TypeError, RecursionError):
        _fail('support_broker_configuration_invalid')


def parse_authority(raw, config, entry_id):
    try:
        body = json.loads(raw, object_pairs_hook=_unique)
        if not isinstance(body, dict) or set(body) != AUTHORITY_KEYS:
            _fail()
        if body['entry_id'] != entry_id or body['workspace_id'] != config.workspace_id:
            _fail()
        if type(body['employee_id']) is not int or not 1 <= body['employee_id'] <= (1 << 53) - 1:
            _fail()
        for key in AUTHORITY_KEYS - {'employee_id'}:
            value = body[key]
            limit = 120 if key == 'employee_name' else 500
            if (not isinstance(value, str) or not value.strip() or len(value) > limit
                    or any(ord(character) < 32 or 127 <= ord(character) <= 159 for character in value)):
                _fail()
        if not UUID.fullmatch(body['grant_id']) or not SUBJECT.fullmatch(body['subject']) or not ISSUER.fullmatch(body['issuer']):
            _fail()
        return body
    except (ValueError, TypeError, UnicodeError, RecursionError):
        _fail()


class _BufferedResponse:
    def __init__(self, raw):
        self.raw = raw

    def makefile(self, _mode):
        return io.BytesIO(self.raw)


def check_authority(config, entry_id, deadline=None):
    if not isinstance(entry_id, str) or not UUID.fullmatch(entry_id):
        _fail()
    body = json.dumps({'entry_id': entry_id, 'workspace_id': config.workspace_id, 'database': config.database}).encode()
    payload = (b'POST /check HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\n'
               b'Connection: close\r\nContent-Length: ' + str(len(body)).encode() + b'\r\n\r\n' + body)
    deadline = monotonic() + TIMEOUT if deadline is None else deadline
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError(REFUSED)
        connection.settimeout(remaining)
        connection.connect(config.socket_path)
        connection.settimeout(max(0.001, deadline - monotonic()))
        connection.sendall(payload)
        raw = bytearray()
        while True:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError(REFUSED)
            connection.settimeout(remaining)
            chunk = connection.recv(4096)
            if not chunk:
                break
            raw.extend(chunk)
            if len(raw) > MAX_RESPONSE + 8192:
                _fail()
    response = http.client.HTTPResponse(_BufferedResponse(bytes(raw)))
    response.begin()
    if response.status != 200 or response.getheader('Content-Type', '').split(';', 1)[0].strip() != 'application/json':
        _fail()
    body = response.read(MAX_RESPONSE + 1)
    if len(body) > MAX_RESPONSE:
        _fail()
    return parse_authority(body, config, entry_id)
