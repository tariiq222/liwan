# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Independent acceptance probes of integration keys: logs at DEBUG, machine identity writes, refusal parity."""
import logging

from odoo.exceptions import AccessError
from odoo.tests import tagged

from .test_integration_keys_auth import (
    BOUND,
    ECHO,
    ORIGIN,
    WRONG_VALUE,
    IntegrationKeyCase,
)
from odoo.addons.liwan_api.tests.common import MembershipCase, set_probe_feature


@tagged('post_install', '-at_install', 'liwan')
class TestIntegrationKeyAcceptance(IntegrationKeyCase):

    def test_no_logger_at_debug_carries_a_value_or_the_header(self):
        root = logging.getLogger()
        handler = _Collect()
        previous = root.level
        root.setLevel(logging.DEBUG)
        root.addHandler(handler)
        try:
            key, value = self.make_key()
            self.call(ECHO, value)
            self.call(ECHO, WRONG_VALUE)
            self.call(ECHO, value, scheme='Basic')
            new_value = key._liwan_rotate()
            self.call(ECHO, value)
            self.call(ECHO, new_value)
            publishable, publishable_value = self.make_publishable()
            self.call(f'{BOUND}/{self.intake.id}', publishable_value, headers={'Origin': 'https://evil.example.com'})
        finally:
            root.removeHandler(handler)
            root.setLevel(previous)
        text = '\n'.join(handler.lines)
        self.assertTrue(handler.lines)
        for secret in (value, new_value, WRONG_VALUE, publishable_value):
            self.assertNotIn(secret, text)
        self.assertNotIn(WRONG_VALUE[len('liwan_sk_'):], text)
        # The stored hash is not the value: only Odoo's own SQL trace (which echoes every bound parameter of every
        # query, the key lookup included) may carry it, never a log line of this addon or of the request.
        traced = '\n'.join(handler.lines_outside_sql)
        for digest in (key.value_hash, publishable.value_hash):
            self.assertNotIn(digest, traced)

    def test_refusal_bodies_carry_no_value(self):
        _key, value = self.make_key()
        response = self.call(ECHO, WRONG_VALUE)
        self.assertNotIn(WRONG_VALUE, response.text)
        self.assertNotIn(value, response.text)
        self.assertNotIn('Bearer', response.text)

    def test_machine_identity_real_operations_are_refused(self):
        key, _value = self.make_key()
        foreign = self.env['res.partner'].create({'name': 'P', 'company_id': self.other.id})
        machine_key = self.env['liwan.integration.key'].with_user(self.machine).browse(key.id)
        with self.assertRaises(AccessError):
            machine_key.write({'name': 'hijacked'})
        with self.assertRaises(AccessError):
            machine_key.unlink()
        with self.assertRaises(AccessError):
            self.env['liwan.integration.key'].with_user(self.machine)._liwan_create_key(
                {'name': 'x', 'kind': 'secret', 'scopes': ['test_keys.echo']})
        with self.assertRaises(AccessError):
            pinned = self.env['res.partner'].with_user(self.machine).with_context(allowed_company_ids=self.env.company.ids)
            pinned.browse(foreign.id).read(['name'])
        self.assertTrue(key.exists())
        self.assertEqual(key.name, 'Test key')

    def test_refusal_parity_in_non_saas_and_lifecycle_closed(self):
        _key, value = self.make_key()
        MembershipCase.set_mode(self, 'non_saas')
        baseline = self.answer(self.call(ECHO))
        self.assertEqual(self.answer(self.call(ECHO, WRONG_VALUE)), baseline)
        set_probe_feature(self, enabled=False)
        self.assertEqual(self.answer(self.call(ECHO, value)), baseline)

    def test_company_a_key_cannot_use_company_b_record(self):
        key, value = self.make_key(
            kind='publishable', scopes=['test_keys.bound'], bound_model='liwan.integration.connection',
            bound_res_id=self.intake.id, allowed_origins=[ORIGIN],
        )
        self.assertEqual(key.company_id, self.env.company)
        response = self.call(f'{BOUND}/{self.foreign_intake.id}', value, headers={'Origin': ORIGIN})
        self.assertEqual(response.status_code, 404)

    def test_rotated_value_refused_with_same_answer(self):
        key, value = self.make_key()
        baseline = self.answer(self.call(ECHO))
        key._liwan_rotate()
        self.assertEqual(self.answer(self.call(ECHO, value)), baseline)


class _Collect(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.lines = []
        self.lines_outside_sql = []

    def emit(self, record):
        try:
            line = self.format(record) + ' ' + repr(getattr(record, 'args', ''))
        except (TypeError, ValueError):
            line = str(record.msg)
        self.lines.append(line)
        if record.name != 'odoo.sql_db':
            self.lines_outside_sql.append(line)
