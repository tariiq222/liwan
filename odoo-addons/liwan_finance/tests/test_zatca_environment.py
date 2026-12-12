# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging
from contextvars import Context
from unittest.mock import patch

from odoo import SUPERUSER_ID, Command, api, sql_db
from odoo.exceptions import ValidationError
from odoo.tests import new_test_user, tagged

from .common import company_values
from .write_common import PASSWORD, LiwanFinanceWriteCase
from odoo.addons.liwan_finance.models.res_company import ZATCA_MODE_CHANGE_CONTEXT
from odoo.addons.liwan_finance.models.zatca_runtime import (
    STOCK_JOURNAL_LOGGER,
    _omit_gateway_log_payloads,
)
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

MODE_URL = '/api/v1/finance/zatca/mode'
STATUS_URL = '/api/v1/finance/zatca/status'


@tagged('post_install', '-at_install', 'liwan')
class TestZatcaEnvironment(LiwanFinanceWriteCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Every forward move names the company to ZATCA, so its address is complete.
        state = cls.env['res.country.state'].search([('country_id', '=', cls.env.ref('base.sa').id)], limit=1)
        cls.company.write({'street': 'King Fahd Road', 'city': 'Riyadh', 'state_id': state.id})

    def _status(self):
        result = self.api('GET', STATUS_URL)
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def test_mode_permission_is_independent_and_switches_released_modes(self):
        self.assertRefused(self.api('POST', MODE_URL, json={
            'mode': 'preprod', 'confirmation': 'SIMULATION',
        }), 403, 'forbidden')
        actor = self.user_with('finance_zatca_environment_only', ['finance.invoices.read', 'finance.zatca.read', 'finance.zatca.environment'])
        self.authenticate(actor.login, PASSWORD)
        self.assertRefused(self.api('POST', MODE_URL, json={
            'mode': 'preprod', 'confirmation': 'simulation',
        }), 422, 'invalid', 'confirmation')
        self.assertRefused(self.api('POST', MODE_URL, json={
            'mode': 'preprod', 'confirmation': 'SIMULATION', 'company_id': self.other_company.id,
        }), 404, 'not_found')
        replay = self.api('POST', MODE_URL, json={'mode': 'sandbox', 'confirmation': 'SANDBOX'})
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertEqual(replay.json(), {'api_mode': 'sandbox', 'changed': False, 'test_documents': 0})
        response = self.api('POST', MODE_URL, json={'mode': 'preprod', 'confirmation': 'SIMULATION'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {'api_mode': 'preprod', 'changed': True, 'test_documents': 0})
        self.company.invalidate_recordset(['l10n_sa_api_mode'])
        self.assertEqual(self.company.l10n_sa_api_mode, 'preprod')
        # Replaying the current mode is a no-op and does not reset certificates.
        again = self.api('POST', MODE_URL, json={'mode': 'preprod', 'confirmation': 'SIMULATION'})
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json(), {'api_mode': 'preprod', 'changed': False, 'test_documents': 0})
        # An environment never moves backwards.
        self.assertRefused(self.api('POST', MODE_URL, json={
            'mode': 'sandbox', 'confirmation': 'SANDBOX',
        }), 422, 'zatca_mode_not_allowed')
        self.company.invalidate_recordset(['l10n_sa_api_mode'])
        self.assertEqual(self.company.l10n_sa_api_mode, 'preprod')
        self.assertEqual(self.other_company.l10n_sa_api_mode, 'sandbox')

    def test_status_reports_the_environment(self):
        body = self._status()
        self.assertEqual(body['api_mode'], 'sandbox')
        self.assertEqual(body['test_documents'], 0)
        self.assertNotIn('onboarding_available', body)
        # The environment permission is not granted to the finance manager: a synthetic actor holds it, plus the read
        # capability the status needs and the invoices.read capability both depend on.
        actor = self.user_with(
            'zatca_environment_reader',
            ['finance.invoices.read', 'finance.zatca.read', 'finance.zatca.environment'],
        )
        self.authenticate(actor.login, PASSWORD)
        self.assertEqual(self.api('POST', MODE_URL, json={
            'mode': 'preprod', 'confirmation': 'SIMULATION',
        }).status_code, 200)
        body = self._status()
        self.assertEqual(body['api_mode'], 'preprod')
        self.assertNotIn('onboarding_available', body)

    def test_vendor_support_does_not_hold_the_environment_permission(self):
        self.env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True}).write({
            'support_access_enabled': True,
        })
        support = new_test_user(
            self.env, login='finance_environment_vendor_support', password=PASSWORD,
            groups='liwan_core.group_vendor_support', company_id=self.company.id,
            company_ids=[Command.set(self.company.ids)],
        )
        effective = self.env['liwan.access.service'].with_user(support).with_company(self.company)
        self.assertNotIn('finance.zatca.environment', effective._liwan_capability_keys())
        self.authenticate(support.login, PASSWORD)
        with patch.object(type(self.company), '_liwan_try_lock_zatca', autospec=True) as lock:
            result = self.api('POST', MODE_URL, json={'mode': 'sandbox', 'confirmation': 'SANDBOX'})
            self.assertRefused(result, 403, 'forbidden')
            lock.assert_not_called()

    def test_stock_company_noop_keeps_journal_credentials_and_direct_change_requires_dedicated_flow(self):
        journal = self._journal(self.company, 'sale')
        with patch.object(type(journal), '_l10n_sa_reset_certificates', autospec=True) as reset:
            self.company.write({'l10n_sa_api_mode': 'sandbox'})
            reset.assert_not_called()
        for mode in ('preprod', 'prod'):
            with self.subTest(mode=mode), self.assertRaises(ValidationError), self.env.cr.savepoint():
                self.company.sudo().write({'l10n_sa_api_mode': mode})

    def test_a_company_is_created_in_the_default_environment_only(self):
        values = company_values('Zatca Created')
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.env['res.company'].create({**values, 'l10n_sa_api_mode': 'prod'})
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.env['res.company'].with_context(default_l10n_sa_api_mode='preprod').create({**values, 'l10n_sa_api_mode': 'preprod'})
        # A mode left out is filled from the context default, which is no way around the guard either.
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.env['res.company'].with_context(default_l10n_sa_api_mode='prod').create(values)
        self.assertEqual(self.env['res.company'].with_context(default_l10n_sa_api_mode='sandbox').create(company_values('Zatca Context')).l10n_sa_api_mode, 'sandbox')
        self.assertEqual(self.env['res.company'].create({**values, 'l10n_sa_api_mode': 'sandbox'}).l10n_sa_api_mode, 'sandbox')
        flow = self.env['res.company'].with_context(**{ZATCA_MODE_CHANGE_CONTEXT: True})
        self.assertEqual(flow.create({**company_values('Zatca Flow'), 'l10n_sa_api_mode': 'prod'}).l10n_sa_api_mode, 'prod')

    def test_a_production_company_keeps_its_credentials_and_refuses_every_change(self):
        # A company in production keeps its credentials: only its other fields change, and no environment replaces it.
        flow = self.env['res.company'].with_context(**{ZATCA_MODE_CHANGE_CONTEXT: True})
        company = flow.create({**company_values('Zatca Production'), 'l10n_sa_api_mode': 'prod'})
        with patch.object(type(self.env['account.journal']), '_l10n_sa_reset_certificates', autospec=True) as reset:
            company.write({'l10n_sa_api_mode': 'prod', 'email': 'zatca@example.com'})
            self.assertEqual(company.email, 'zatca@example.com')
            for mode in ('sandbox', 'preprod'):
                with self.subTest(mode=mode), self.env.cr.savepoint():
                    with self.assertRaises(ValidationError) as refused:
                        company.with_context(**{ZATCA_MODE_CHANGE_CONTEXT: True}).write({'l10n_sa_api_mode': mode})
                    self.assertIn('production', str(refused.exception))
        reset.assert_not_called()
        self.assertEqual(company.l10n_sa_api_mode, 'prod')

    def test_native_sandbox_post_callback_delegates_and_other_operations_are_preserved(self):
        move = self.env['account.move'].browse(self.create_invoice()['id'])
        edi = self.env.ref('l10n_sa_edi.edi_sa_zatca')
        # The callback sends only a document of the company's environment, which ``create`` stamps.
        self.env['account.edi.document'].create({'move_id': move.id, 'edi_format_id': edi.id, 'state': 'to_send'})
        with patch.object(type(edi), '_l10n_sa_post_zatca_edi', autospec=True) as post:
            post.return_value = {move: {'success': True}}
            callbacks = edi._get_move_applicability(move)
            self.assertEqual(callbacks['edi_content'], edi._l10n_sa_get_invoice_content_edi)
            self.assertEqual(callbacks['post'](move), {move: {'success': True}})
            post.assert_called_once_with(edi, move)
        purchase = self.env['account.move'].browse(self.create_invoice(self.bill_body())['id'])
        self.assertFalse(edi._get_move_applicability(purchase))

    def test_locked_company_prevents_native_post_callback(self):
        move = self.env['account.move'].browse(self.create_invoice()['id'])
        edi = self.env.ref('l10n_sa_edi.edi_sa_zatca')
        with patch.object(type(move.company_id), 'try_lock_for_update', return_value=self.env['res.company']):
            with patch.object(type(edi), '_l10n_sa_post_zatca_edi', autospec=True) as post:
                result = edi._get_move_applicability(move)['post'](move)[move]
                self.assertEqual(result['blocking_level'], 'warning')
                post.assert_not_called()

    def test_another_transaction_holding_a_company_fence_is_skipped(self):
        # Use a committed stock row so the independent cursor does not share fixture savepoints.
        company = self.env.ref('base.main_company')
        with sql_db.db_connect(self.env.cr.dbname).cursor() as cursor:
            other = api.Environment(cursor, SUPERUSER_ID, {})['res.company'].browse(company.id)
            other.lock_for_update(allow_referencing=True)
            self.assertFalse(company._liwan_try_lock_zatca())

    def test_stock_payload_filter_is_context_local_and_resets_after_exception(self):
        logger = logging.getLogger(STOCK_JOURNAL_LOGGER)

        def _l10n_sa_get_csid_error(payload):
            logger.warning('Failed to obtain CSID: %s', payload)

        with self.assertLogs(STOCK_JOURNAL_LOGGER, 'WARNING') as logs:
            with self.assertRaises(RuntimeError), _omit_gateway_log_payloads():
                _l10n_sa_get_csid_error('sensitive fixture')
                Context().run(_l10n_sa_get_csid_error, 'different context')
                logger.warning('unrelated stock diagnostic')
                raise RuntimeError
            _l10n_sa_get_csid_error('outside scope')
        messages = [record.getMessage() for record in logs.records]
        self.assertEqual(messages, [
            'Failed to obtain ZATCA CSID (response details withheld)',
            'Failed to obtain CSID: different context',
            'unrelated stock diagnostic',
            'Failed to obtain CSID: outside scope',
        ])

    def test_hourly_edi_fallback_preserves_the_stock_callback(self):
        cron = self.env.ref('account_edi.ir_cron_edi_network')
        self.assertEqual((cron.interval_number, cron.interval_type), (1, 'hours'))
        self.assertEqual(cron.code, 'model._cron_process_documents_web_services(job_count=20)')
