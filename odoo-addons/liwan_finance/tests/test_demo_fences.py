# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A demo workspace sends nothing to ZATCA, while its VAT invoices post and its ZATCA screens are read as usual."""
import base64
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import MANAGER_LOGIN, MANAGER_PASSWORD
from .test_finance_zatca_flow import ONBOARDING_ENDPOINTS
from .write_common import INVOICES, PASSWORD
from .zatca_common import SANDBOX_OTP, FakeZatca, LiwanZatcaCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_finance.serializers.zatca import dump_zatca_submission
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

REFUSAL = 'demo_external_disabled'
ZATCA = '/api/v1/finance/zatca'
OFFICER_KEYS = [
    'finance.invoices.read', 'finance.zatca.read', 'finance.zatca.environment',
    'finance.zatca.manage', 'finance.zatca.submit',
]


@tagged('post_install', '-at_install', 'liwan')
class TestZatcaDemoFences(LiwanZatcaCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.officer = cls.user_with('zatca_officer', OFFICER_KEYS)
        cls.zatca_format = cls.env.ref('l10n_sa_edi.edi_sa_zatca')

    def setUp(self):
        super().setUp()
        set_probe_feature(self, key='finance.enabled', enabled=True)

    def make_demo(self):
        """Turn the tenant into a sealed demo (no expiry, so it stays active), as the template builder does."""
        profile = self.env.ref('liwan_platform.tenant_profile')
        self.env.cr.execute(
            "UPDATE liwan_tenant_profile SET commercial_mode='saas', entitlement_source='control_plane', valid_until=NULL "
            'WHERE id=%s', [profile.id],
        )
        profile.invalidate_recordset()
        profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({'is_demo': True})
        self.env.flush_all()

    def write_routes(self, invoice):
        """Every ZATCA write route with a body it accepts."""
        return (
            (f'{ZATCA}/mode', {'mode': 'preprod', 'confirmation': 'SIMULATION'}),
            (f'{ZATCA}/journals/{self.sale_journal.id}/onboard', {'otp': SANDBOX_OTP}),
            (f'{INVOICES}/{invoice["id"]}/zatca/submit', {}),
            (f'{INVOICES}/{invoice["id"]}/zatca/retry', {}),
        )

    def move_of(self, invoice):
        self.env.invalidate_all()
        return self.env['account.move'].browse(invoice['id'])

    def test_a_demo_refuses_every_zatca_write_route(self):
        self.onboarded_journal()
        invoice = self.sale_invoice()
        self.make_demo()
        self.authenticate(self.officer.login, PASSWORD)
        gateway = FakeZatca()
        with gateway.patched():
            for path, body in self.write_routes(invoice):
                with self.subTest(path=path):
                    self.assertRefused(self.api('POST', path, json=body), 403, REFUSAL)
        self.assertEqual(gateway.calls, [])
        document = self.move_of(invoice).edi_document_ids
        self.assertEqual((document.state, document.liwan_zatca_last_attempt_at), ('to_send', False))
        self.assertEqual(self.company.l10n_sa_api_mode, 'sandbox')

    def test_outside_a_demo_the_same_user_reaches_every_zatca_write_route(self):
        self.authenticate(self.officer.login, PASSWORD)
        self.onboarded_journal()
        self.assertEqual(self.zatca.endpoints(), ONBOARDING_ENDPOINTS)
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        sent, retried = self.sale_invoice(), self.sale_invoice()
        self.authenticate(self.officer.login, PASSWORD)
        for invoice, action in ((sent, 'submit'), (retried, 'retry')):
            result = self.submit(invoice, action)
            self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(len(self.zatca.calls), len(ONBOARDING_ENDPOINTS) + 2)
        result = self.api('POST', f'{ZATCA}/mode', json={
            'mode': 'preprod', 'confirmation': 'SIMULATION', 'acknowledge_test_documents': True, 'test_documents': 2,
        })
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(result.json()['changed'])

    def test_in_a_demo_a_user_without_the_capability_gets_the_ordinary_refusal(self):
        self.onboarded_journal()
        invoice = self.sale_invoice()
        self.make_demo()
        self.authenticate(self.reader.login, PASSWORD)
        for path, body in self.write_routes(invoice):
            with self.subTest(path=path):
                self.assertRefused(self.api('POST', path, json=body), 403, 'forbidden')
        service = self.env['liwan.finance.zatca'].with_user(self.reader).with_company(self.company)
        for call in (
            lambda: service._liwan_request_environment('preprod'),
            lambda: service._liwan_onboard(self.sale_journal.id, SANDBOX_OTP),
            lambda: service._liwan_submit(invoice['id'], False),
        ):
            with self.assertRaises(AccessError) as refusal:
                call()
            self.assertNotIsInstance(refusal.exception, LiwanAccessRule)

    def test_a_demo_is_refused_before_any_lock_or_elevation(self):
        self.make_demo()
        service = self.env['liwan.finance.zatca'].with_user(self.officer).with_company(self.company)
        with (
            patch.object(type(self.company), '_liwan_try_lock_zatca') as lock,
            patch.object(type(service), '_liwan_elevated') as elevated,
        ):
            for call in (
                lambda: service._liwan_request_environment('preprod'),
                lambda: service._liwan_onboard(self.sale_journal.id, SANDBOX_OTP),
                lambda: service._liwan_submit(0, False),
                lambda: service._liwan_submit(0, True),
            ):
                with self.assertRaises(LiwanAccessRule) as refusal:
                    call()
                self.assertEqual((refusal.exception.code, refusal.exception.status), (REFUSAL, 403))
        lock.assert_not_called()
        elevated.assert_not_called()

    def test_a_demo_vat_invoice_posts_with_a_phase_one_qr_and_no_zatca_document(self):
        # The sales journal carries the format and is onboarded before the tenant becomes a demo.
        self.onboarded_journal()
        self.make_demo()
        self.assertIn(self.zatca_format, self.sale_journal.edi_format_ids)
        self.zatca = FakeZatca()
        move = self.move_of(self.sale_invoice())
        self.assertTrue(self.company.liwan_vat_registered)
        self.assertEqual((move.state, move.amount_tax), ('posted', 150.0))
        self.assertFalse(move.edi_document_ids)
        # A Phase 1 TLV QR code starts with tag 1, the seller name.
        self.assertEqual(base64.b64decode(move.l10n_sa_qr_code_str)[0], 1)
        self.assertEqual(self.zatca.calls, [])

    def test_a_demo_invoice_posts_on_a_journal_that_was_never_onboarded(self):
        draft = self.create_invoice(self.invoice_body(partner_id=self.b2b_buyer.id))
        self.assertRefused(self.api('POST', f'{INVOICES}/{draft["id"]}/post', json={}), 422, 'zatca_not_onboarded')
        self.make_demo()
        self.post_invoice(draft['id'])
        self.assertFalse(self.move_of(draft).edi_document_ids)

    def test_outside_a_demo_the_same_invoice_gets_a_zatca_document(self):
        self.onboarded_journal()
        move = self.move_of(self.sale_invoice())
        self.assertEqual(move.edi_document_ids.edi_format_id, self.zatca_format)

    def test_a_demo_has_no_zatca_journal_format_or_applicability(self):
        self.onboarded_journal()
        draft = self.create_invoice(self.invoice_body(partner_id=self.b2b_buyer.id))
        move = self.move_of(self.sale_invoice())
        self.assertTrue(self.zatca_format._is_compatible_with_journal(self.sale_journal))
        self.assertTrue(self.zatca_format._get_move_applicability(move))
        self.make_demo()
        self.assertFalse(self.zatca_format._is_compatible_with_journal(self.sale_journal))
        self.assertIsNone(self.zatca_format._get_move_applicability(self.move_of(draft)))
        journal = self.env['account.journal'].with_company(self.company).create({
            'name': 'Demo sales', 'code': 'DEMOS', 'type': 'sale', 'company_id': self.company.id,
        })
        self.assertNotIn(self.zatca_format, journal.edi_format_ids)

    def test_a_document_that_waits_in_a_demo_is_refused_and_never_reported_sent(self):
        self.onboarded_journal()
        processed_now, left_to_the_cron = self.sale_invoice(), self.sale_invoice()
        self.make_demo()
        self.zatca = FakeZatca()
        with self.zatca.patched():
            self.move_of(processed_now).action_process_edi_web_services(with_commit=False)
            # The hourly EDI cron takes the one document that is not blocked yet.
            self.env['account.edi.document']._cron_process_documents_web_services()
        for invoice in (processed_now, left_to_the_cron):
            move = self.move_of(invoice)
            document = move.edi_document_ids
            self.assertEqual((document.state, document.blocking_level), ('to_send', 'error'))
            self.assertIn('A demo workspace sends nothing to ZATCA.', document.error)
            self.assertEqual(dump_zatca_submission(move)['state'], 'blocked')
        self.assertEqual(self.zatca.calls, [])

    def test_outside_a_demo_a_new_sales_journal_takes_the_zatca_format(self):
        journal = self.env['account.journal'].with_company(self.company).create({
            'name': 'Second sales', 'code': 'SECND', 'type': 'sale', 'company_id': self.company.id,
        })
        self.assertIn(self.zatca_format, journal.edi_format_ids)

    def validate_otp_wizard(self, *, renewal):
        wizard = self.env['l10n_sa_edi.otp.wizard'].with_company(self.company).create({
            'journal_id': self.sale_journal.id, 'l10n_sa_otp': SANDBOX_OTP, 'l10n_sa_renewal': renewal,
        })
        with self.zatca.patched():
            wizard.validate()

    def test_a_demo_otp_wizard_reaches_no_gateway(self):
        self.make_demo()
        for renewal in (False, True):
            with self.subTest(renewal=renewal), self.assertRaises(UserError):
                self.validate_otp_wizard(renewal=renewal)
        self.assertEqual(self.zatca.calls, [])

    def test_outside_a_demo_the_otp_wizard_reaches_the_gateway(self):
        self.validate_otp_wizard(renewal=False)
        self.assertEqual(self.zatca.endpoints(), ONBOARDING_ENDPOINTS)

    def test_demo_read_routes_keep_answering_without_calling_zatca(self):
        self.onboarded_journal()
        invoice = self.sale_invoice()
        self.make_demo()
        self.zatca = FakeZatca()
        with self.zatca.patched():
            for path in (
                f'{ZATCA}/status', f'{ZATCA}/documents', f'{INVOICES}/{invoice["id"]}',
                f'{INVOICES}/{invoice["id"]}/zatca', '/api/v1/finance/setup',
            ):
                response = self.api('GET', path)
                self.assertEqual(response.status_code, 200, f'{path}: {response.text}')
        self.assertEqual(self.zatca.calls, [])
