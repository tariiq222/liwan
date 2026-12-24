# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A demo workspace sends no tenant mail and makes no mail provider call."""
import os
from unittest.mock import MagicMock, patch

import requests
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from odoo.tests import TransactionCase, tagged

from .common import make_demo
from .test_mail_domain import DomainFixture
from odoo.addons.liwan_notify.models.mail_domain_oci import (
    PRIVATE_KEY_ENV,
    REQUIRED_ENV,
)
from odoo.addons.liwan_notify.models.mail_domain_provider import MailProviderError


@tagged('post_install', '-at_install', 'liwan')
class TestDemoMailFences(DomainFixture, TransactionCase):

    def setUp(self):
        super().setUp()
        self._install_provider()
        self.send = self.env['liwan.mail.send']
        self.partner = self.env['res.partner'].create({'name': 'Mail source'})

    def _queue(self):
        with patch.object(type(self.env['mail.mail']), 'send_after_commit', autospec=True):
            return self.send._liwan_send('res.partner', self.partner.id, 'test.kind', ['a@example.com'], 'S', '<p>B</p>')

    def _transport(self, mail):
        server = type(self.env['ir.mail_server'])
        with patch.object(server, '_connect__', autospec=True, return_value=MagicMock()), \
                patch.object(server, 'send_email', autospec=True, return_value='<sent@example.com>') as send_email, \
                patch.object(server, '_disable_send', return_value=False):
            mail.send()
        return send_email

    def test_a_verified_tenant_domain_gives_a_demo_no_sender_and_queues_nothing(self):
        self._verified()
        rows = self.env['mail.mail'].search_count([])
        self.assertIn('info@acme.example', self.send._liwan_sender())
        make_demo(self.env)
        self.assertIsNone(self.send._liwan_sender())
        self.assertEqual(self.send._liwan_sender_or_refusal(), (None, None))
        self.assertFalse(self._queue())
        self.assertEqual(self.env['mail.mail'].search_count([]), rows)

    def test_a_waiting_row_is_cancelled_in_a_demo_without_reaching_the_transport(self):
        self._verified()
        paid, waiting = self._queue(), self._queue()
        self._transport(paid).assert_called_once()
        make_demo(self.env)
        self._transport(waiting).assert_not_called()
        self.assertEqual((waiting.sudo().state, waiting.sudo().failure_reason), ('cancel', False))

    def test_the_oci_transport_refuses_in_a_demo(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        env = {name: 'value' for name in REQUIRED_ENV}
        env[PRIVATE_KEY_ENV] = key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
        ).decode()
        self.patch(os, 'environ', {**os.environ, **env})
        oci = self.env['liwan.mail.domain.provider.oci']
        answer = requests.Response()
        answer.status_code = 204
        answer._content = b''
        target = 'odoo.addons.liwan_notify.models.mail_domain_oci.requests.request'
        with patch(target, return_value=answer) as request:
            self.assertEqual(oci._liwan_call('GET', 'https://ctrl.example/x'), {})
        request.assert_called_once()
        make_demo(self.env)
        with patch(target) as request, self.assertRaises(MailProviderError) as caught:
            oci._liwan_call('GET', 'https://ctrl.example/x')
        request.assert_not_called()
        self.assertEqual((str(caught.exception), caught.exception.status), ('demo_external_disabled', 403))

    def test_the_domain_crons_ask_the_provider_nothing_in_a_demo(self):
        row = self._verified()
        self._transport(self._queue())
        self.env['mail.mail'].search([('liwan_kind', '!=', False)]).write({'state': 'sent'})
        make_demo(self.env)
        with patch.object(self.provider, 'check') as check, patch.object(self.provider, 'fetch_delivery_status') as fetch:
            self.env['liwan.mail.domain']._liwan_cron_verify()
            self.env['mail.mail']._liwan_fetch_delivery_status()
        check.assert_not_called()
        fetch.assert_not_called()
        self.assertEqual((row.state, row.last_error), ('verified', False))
        make_demo(self.env, is_demo=False)
        with patch.object(self.provider, 'check', return_value=dict(self.provider.status)) as check, \
                patch.object(self.provider, 'fetch_delivery_status', return_value={}) as fetch:
            self.env['liwan.mail.domain']._liwan_cron_verify()
            self.env['mail.mail']._liwan_fetch_delivery_status()
        check.assert_called_once()
        fetch.assert_called_once()

    def test_offboarding_a_demo_calls_no_provider_and_does_not_raise(self):
        domains = self.env['liwan.mail.domain']
        make_demo(self.env)
        row = domains.create({
            'company_id': domains._liwan_root().id, 'domain': 'acme.example', 'from_local_part': 'info',
            'state': 'verified', 'provider_domain_id': 'ocid.domain.1',
        })
        domains._liwan_offboard()
        self.assertTrue(row.exists())
        self.assertEqual(self.provider.deleted, [])
        make_demo(self.env, is_demo=False)
        domains._liwan_offboard()
        self.assertEqual(self.provider.deleted, ['acme.example'])
