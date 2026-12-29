# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Offline checks of operator configuration and the private Unix protocol."""
import importlib.util
import json
import socket
import sys
import tempfile
import threading
from dataclasses import replace
from pathlib import Path
from time import monotonic
from unittest import TestCase
from unittest.mock import patch

MODULE = Path(__file__).resolve().parents[1] / 'models' / 'support_broker_client.py'
WORKSPACE = '6f1c3d8e-0b52-4a7e-9d34-2c8f5e7a1b90'
ENTRY = 'f945038f-872a-43b5-a420-6fb68b491233'


class TestSupportBrokerClient(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = None
        if MODULE.exists():
            spec = importlib.util.spec_from_file_location('liwan_support_broker_client_offline', MODULE)
            cls.module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = cls.module
            spec.loader.exec_module(cls.module)

    def config(self, **changes):
        self.assertIsNotNone(self.module, 'production private broker client is missing')
        values = {'LIWAN_SUPPORT_WORKSPACES': json.dumps({'scratch': WORKSPACE}),
                  'LIWAN_SUPPORT_BROKER_SOCKET': '/run/liwan/support.sock',
                  'LIWAN_SUPPORT_ENTRY_PEERS': '["127.0.0.1"]'}
        values.update(changes)
        return self.module.load_broker_config(values, 'scratch', 'saas')

    def test_operator_configuration_binds_only_the_local_database(self):
        config = self.config()
        self.assertEqual(config.workspace_id, WORKSPACE)
        self.assertEqual(config.peers, frozenset({'127.0.0.1'}))
        self.assertIsNone(self.module.load_broker_config({}, 'scratch', 'saas'))
        self.assertIsNone(self.module.load_broker_config({}, 'scratch', 'non_saas'))
        self.assertIsNone(self.module.load_broker_config({'LIWAN_SUPPORT_WORKSPACES': '{}'}, 'other', 'saas'))
        for changes in ({'LIWAN_SUPPORT_WORKSPACES': '{"scratch":"forged"}'},
                        {'LIWAN_SUPPORT_BROKER_SOCKET': 'http://remote'},
                        {'LIWAN_SUPPORT_ENTRY_PEERS': '["*", "127.0.0.1"]'},
                        {'LIWAN_SUPPORT_WORKSPACES': '{"scratch":"' + WORKSPACE + '","scratch":"' + WORKSPACE + '"}'}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.config(**changes)

    def test_strict_broker_response_keeps_original_identity_and_rejects_injection(self):
        config = self.config()
        valid = {'entry_id': ENTRY, 'workspace_id': WORKSPACE, 'issuer': 'staff', 'subject': '44444444-4444-4444-8444-444444444444',
                 'grant_id': '33333333-3333-4333-8333-333333333333', 'employee_id': 7, 'employee_name': 'Sara', 'reason': 'Customer request'}
        self.assertEqual(self.module.parse_authority(json.dumps(valid).encode(), config, ENTRY), valid)
        for changes in ({'entry_id': WORKSPACE}, {'workspace_id': ENTRY}, {'employee_id': True}, {'employee_id': 0},
                        {'reason': ''}, {'worker_user_id': 1}, {'employee_name': 'x\nprivate'},
                        {'grant_id': 'replacement'}, {'subject': '42'}, {'issuer': 'not an issuer'}, {'reason': 'x' * 501}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.module.parse_authority(json.dumps({**valid, **changes}).encode(), config, ENTRY)

    def test_unix_transport_has_bounded_body_and_timeout_and_no_network_fallback(self):
        config = self.config()
        with patch.object(self.module.socket, 'socket', side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                self.module.check_authority(config, ENTRY)
        self.assertIsNone(self.module.load_broker_config({'LIWAN_SUPPORT_WORKSPACES': '{}'}, 'scratch', 'non_saas'))

    def test_real_unix_socket_sends_only_local_binding_and_checks_response(self):
        config = self.config()
        expected = {'entry_id': ENTRY, 'workspace_id': WORKSPACE, 'issuer': 'staff', 'subject': '44444444-4444-4444-8444-444444444444',
                    'grant_id': '33333333-3333-4333-8333-333333333333', 'employee_id': 7, 'employee_name': 'Sara', 'reason': 'Customer request'}
        received = []
        with tempfile.TemporaryDirectory() as directory:
            config = replace(config, socket_path=str(Path(directory) / 'broker.sock'))
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
                server.bind(config.socket_path)
                server.listen(1)
                server.settimeout(3)

                def serve():
                    with server.accept()[0] as connection:
                        raw = bytearray()
                        while b'\r\n\r\n' not in raw:
                            raw.extend(connection.recv(4096))
                        head, body = bytes(raw).split(b'\r\n\r\n', 1)
                        length = int(next(line.split(b':', 1)[1] for line in head.split(b'\r\n') if line.lower().startswith(b'content-length:')))
                        while len(body) < length:
                            body += connection.recv(4096)
                        received.append((head.split(b'\r\n')[0], json.loads(body)))
                        response = json.dumps(expected).encode()
                        connection.sendall(b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: '
                                           + str(len(response)).encode() + b'\r\nConnection: close\r\n\r\n' + response)

                worker = threading.Thread(target=serve, daemon=True)
                worker.start()
                self.assertEqual(self.module.check_authority(config, ENTRY), expected)
                worker.join(timeout=3)
                self.assertFalse(worker.is_alive())
        self.assertEqual(received, [(b'POST /check HTTP/1.1', {'entry_id': ENTRY, 'workspace_id': WORKSPACE, 'database': 'scratch'})])

    def test_expired_absolute_deadline_is_not_restarted_for_transport(self):
        config = self.config()
        with self.assertRaises(TimeoutError):
            self.module.check_authority(config, ENTRY, monotonic() - 1)
