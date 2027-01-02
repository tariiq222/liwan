# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Offline regressions of the actual machine wire and monotonic transition policy."""
import importlib.util
import unittest
from pathlib import Path

PATH = Path(__file__).parents[1] / 'models' / 'founding_execution_wire.py'
spec = importlib.util.spec_from_file_location('founding_execution_wire', PATH)
wire = importlib.util.module_from_spec(spec)
if PATH.exists():
    spec.loader.exec_module(wire)


def binding():
    return {
        'subscription_id': 7, 'source_revision': 2,
        'job_id': '11111111-1111-4111-8111-111111111111',
        'request_id': '22222222-2222-4222-8222-222222222222',
        'control_tenant_id': '33333333-3333-4333-8333-333333333333',
        'attempt_id': '44444444-4444-4444-8444-444444444444',
        'fence': 1, 'payload_digest': 'a' * 64, 'founding_digest': 'b' * 64,
        'database': 'liwan_scratch_test', 'filestore': 'liwan_scratch_test', 'host': 'acme.example.sa',
    }


def grant():
    return {'execution_id': '55555555-5555-4555-8555-555555555555', 'generation': 1, 'deadline_at': '2027-01-13T09:00:00Z'}


class TestFoundingExecutionWire(unittest.TestCase):

    def test_issue_has_only_binding_and_delivery_requires_exact_bound_origin(self):
        self.assertTrue(hasattr(wire, 'parse_request'), 'founding execution wire is not implemented')
        parsed = wire.parse_request({'action': 'issue', 'binding': binding()}, 7)
        self.assertEqual(parsed, {'action': 'issue', 'binding': binding()})
        body = {'action': 'deliver', 'binding': binding(), 'grant': grant(), 'workspace_url': 'https://acme.example.sa'}
        self.assertEqual(wire.parse_request(body, 7), body)
        confirm = {'action': 'confirm', 'binding': binding(), 'grant': grant()}
        self.assertEqual(wire.parse_request(confirm, 7), confirm)
        with self.assertRaises(ValueError):
            wire.parse_request({**confirm, 'workspace_url': 'https://acme.example.sa'}, 7)
        for url in ('https://acme.example.sa/', 'https://other.example.sa', 'https://user@acme.example.sa', 'https://acme.example.sa:443'):
            with self.assertRaises(ValueError):
                wire.parse_request({**body, 'workspace_url': url}, 7)

    def test_binding_rejects_coercions_extras_uppercase_and_invalid_resources(self):
        self.assertTrue(hasattr(wire, 'parse_request'), 'founding execution wire is not implemented')
        for key, values in {
            'subscription_id': [True, 0, 1.0, 8, 9007199254740992],
            'source_revision': [False, 0, '2', 9007199254740992],
            'fence': [False, 0, '1'], 'attempt_id': ['BAD', 'AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA'],
            'payload_digest': ['A' * 64, 'a' * 63], 'host': ['ACME.example.sa', 'a..sa', '-a.sa', 'a.sa.'],
            'database': ['../db', 'db-name', 'a' * 64], 'filestore': ['1db', 'db/name'],
        }.items():
            for value in values:
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    wire.parse_request({'action': 'issue', 'binding': {**binding(), key: value}}, 7)
        for body in (
            {'action': 'issue', 'binding': {**binding(), 'unexpected': 1}},
            {'action': 'issue', 'binding': binding(), 'grant': grant()},
            {'action': 'consume', 'binding': binding()},
            {'action': 'status', 'binding': binding(), 'grant': {**grant(), 'deadline_at': '2027-01-13T09:00:00+00:00'}},
            {'action': 'status', 'binding': binding(), 'grant': {**grant(), 'deadline_at': '2027-02-30T09:00:00Z'}},
        ):
            with self.assertRaises(ValueError):
                wire.parse_request(body, 7)

    def test_close_requires_both_stopped_facts_and_a_canonical_receipt(self):
        self.assertTrue(hasattr(wire, 'parse_request'), 'founding execution wire is not implemented')
        body = {'action': 'close', 'binding': binding(), 'grant': grant(), 'closure': {
            'host_closed': True, 'route_disabled': True, 'receipt_id': '66666666-6666-4666-8666-666666666666',
        }}
        self.assertEqual(wire.parse_request(body, 7), body)
        for closure in ({}, {**body['closure'], 'host_closed': 1}, {**body['closure'], 'route_disabled': False}, {**body['closure'], 'extra': True}):
            with self.assertRaises(ValueError):
                wire.parse_request({**body, 'closure': closure}, 7)

    def test_policy_never_skips_a_step_or_revives_terminal_and_checks_deadline_on_replay(self):
        self.assertTrue(hasattr(wire, 'transition'), 'founding execution transition policy is not implemented')
        rows = [
            ('issued', 'consume', False, False, ('consumed', None)),
            ('consumed', 'publish', False, False, ('publishing', None)),
            ('publishing', 'deliver', False, False, ('delivered', None)),
            ('issued', 'deliver', False, False, (None, 'conflict')),
            ('issued', 'publish', False, False, (None, 'conflict')),
            ('issued', 'close', False, False, (None, 'conflict')),
            ('consumed', 'consume', True, False, (None, 'expired')),
            ('publishing', 'publish', True, False, (None, 'expired')),
            ('issued', 'consume', False, True, (None, 'terminal')),
            ('closing', 'consume', False, False, (None, 'terminal')),
            ('closed', 'deliver', False, False, (None, 'terminal')),
            ('delivered', 'deliver', True, False, (None, 'expired')),
            ('delivered', 'abort', False, False, ('closing', None)),
            ('issued', 'abort', True, True, ('closing', None)),
            ('closing', 'close', True, True, ('closed', None)),
            ('closed', 'close', True, True, ('closed', None)),
            ('closed', 'status', True, True, ('closed', None)),
            ('consumed', 'status', True, False, (None, 'expired')),
            ('publishing', 'status', False, True, (None, 'terminal')),
            ('issued', 'issue', True, True, ('issued', None)),
            ('delivered', 'confirm', False, False, ('confirmed', None)),
            ('delivered', 'confirm', True, False, (None, 'expired')),
            ('delivered', 'status', True, False, (None, 'expired')),
            ('confirmed', 'confirm', True, True, ('confirmed', None)),
            ('confirmed', 'status', True, True, ('confirmed', None)),
            ('confirmed', 'deliver', False, False, (None, 'terminal')),
            ('confirmed', 'abort', False, False, (None, 'terminal')),
            ('publishing', 'confirm', False, False, (None, 'conflict')),
        ]
        for state, action, expired, terminal, expected in rows:
            with self.subTest(state=state, action=action, expired=expired, terminal=terminal):
                self.assertEqual(wire.transition(state, action, expired=expired, terminal=terminal), expected)


if __name__ == '__main__':
    unittest.main()
