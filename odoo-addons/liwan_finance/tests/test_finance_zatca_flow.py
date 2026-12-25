# Part of Odoo. See LICENSE file for full copyright and licensing details.
import datetime
import json
from unittest.mock import patch

from freezegun import freeze_time
from lxml import etree

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from .common import OUTSIDER_LOGIN, OUTSIDER_PASSWORD
from .test_finance_zatca import secret_keys
from .write_common import PASSWORD
from .zatca_common import (
    ERROR,
    PRODUCTION_URL,
    SANDBOX_OTP,
    WARNING,
    FakeZatca,
    LiwanZatcaCase,
    answer,
    reply,
    results,
    unreachable,
)
from odoo.addons.liwan_api.serializers.common import iso
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_finance.serializers.zatca import (
    MAX_LOCAL_TEXT,
    RETRY_SPACING_SECONDS,
    retry_allowed_at,
    zatca_document,
)

STATUS = '/api/v1/finance/zatca/status'
MODE = '/api/v1/finance/zatca/mode'
SUBMISSION_KEYS = {'state', 'mode', 'errors', 'warnings', 'qr_present', 'retry_count', 'last_attempt_at', 'next_retry_at', 'environment'}
JOURNAL_KEYS = {'journal', 'onboarded', 'state', 'expires_at', 'expiry_warning_days', 'renewable'}
ONBOARDING_ENDPOINTS = ['compliance'] + ['compliance/invoices'] * 6 + ['production/csids']


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceZatcaOnboarding(LiwanZatcaCase):

    def _status(self):
        result = self.api('GET', STATUS)
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def _integration_status(self):
        return self.env['liwan.integration.registry']._liwan_external_status('zatca', self.company)

    def test_onboarding_runs_the_stock_three_steps_against_the_sandbox_only(self):
        result = self.onboard()
        self.assertEqual(result.status_code, 200, result.text)
        body = result.json()
        self.assertEqual(set(body), JOURNAL_KEYS)
        self.assertEqual((body['journal']['id'], body['onboarded'], body['state']), (self.sale_journal.id, True, 'onboarded'))
        self.assertEqual(self.zatca.endpoints(), ONBOARDING_ENDPOINTS)
        self.assertNoSecrets(result)
        status = self._status()
        self.assertEqual((status['api_mode'], status['private_key_present'], status['onboarded']), ('sandbox', True, True))
        self.assertNoSecrets(self.api('GET', STATUS))

    def test_an_integrations_reader_without_accounting_access_sees_the_true_zatca_state(self):
        self.user_with('zatca_integrations_reader', ['integrations.read'])
        self.onboarded_journal()
        self.login_as('zatca_integrations_reader')
        items = self.api('GET', '/api/v1/integrations/connections').json()['items']
        item = next(row for row in items if row['provider'] == 'zatca')
        self.assertEqual((item['state'], item['status_message']), ('connected', 'ZATCA sandbox: 1 of 1 sales journals onboarded'))
        self.assertEqual(item['settings_path'], '/settings/apps/finance#zatca')

    def test_the_stock_edi_cron_is_active_and_runs_hourly_with_an_immediate_trigger_per_submission(self):
        cron = self.env.ref('account_edi.ir_cron_edi_network')
        self.assertTrue(cron.active)
        self.assertEqual((cron.interval_number, cron.interval_type), (1, 'hours'))

    def test_the_status_reports_the_backlog_of_the_current_company_only(self):
        self.onboarded_journal()
        self.assertEqual(self._status()['backlog'], {'to_send': 0, 'retry': 0, 'rejected': 0, 'blocked': 0})
        retry, rejected, blocked, _pending = (self.sale_invoice() for _index in range(4))
        # What stock stores: a warning without a verdict, an error with ZATCA's coded line, an error without one.
        for invoice, level, error in (
            (retry, 'warning', 'ZATCA could not be reached'),
            (rejected, 'error', '<p>BR-KSA-F-06-C01 : The invoice type code is not valid</p>'),
            (blocked, 'error', 'signing failed'),
        ):
            self.env['account.move'].browse(invoice['id']).edi_document_ids.write({'blocking_level': level, 'error': error})
        # A waiting document of another company is not counted.
        self.env['account.edi.document'].create({
            'move_id': self.other_invoice.id, 'edi_format_id': self.env.ref('l10n_sa_edi.edi_sa_zatca').id, 'state': 'to_send',
        })
        status = self._status()
        self.assertEqual(status['backlog'], {'to_send': 1, 'retry': 1, 'rejected': 1, 'blocked': 1})
        self.assertEqual(secret_keys(status), set())

    def test_status_counts_old_simplified_documents_awaiting_reporting(self):
        self.onboarded_journal()
        self.sale_invoice()
        self.sale_invoice(partner=self.b2c_buyer)
        self.assertEqual(self._status()['overdue_reporting'], 1)

    def test_the_status_backlog_needs_the_zatca_read_capability(self):
        self.login_as('zatca_reader')
        self.assertIn('backlog', self.api('GET', STATUS).json())
        self.authenticate(OUTSIDER_LOGIN, OUTSIDER_PASSWORD)
        self.assertRefused(self.api('GET', STATUS), 403, 'forbidden')

    def test_a_successful_onboarding_leaves_a_log_record_and_an_audit_event(self):
        with self.assertLogs('odoo.addons.liwan_finance.models.zatca_service', 'INFO') as logs:
            self.onboarded_journal()
        self.assertEqual(
            [record.getMessage() for record in logs.records],
            [f'finance.zatca.onboarded company={self.company.id} journal={self.sale_journal.id} user={self.manager.id}'],
        )
        event = self.env['liwan.finance.audit.event'].search([('action', '=', 'zatca_onboarded')])
        self.assertEqual((event.company_id, event.res_model, event.res_id, event.create_uid), (self.company, 'account.journal', self.sale_journal.id, self.manager))
        self.assertNotIn(SANDBOX_OTP, ' '.join(logs.output) + str(event.read()))

    def test_onboarding_does_not_persist_an_otp_wizard(self):
        Wizard = self.env['l10n_sa_edi.otp.wizard']
        before = Wizard.search_count([('journal_id', '=', self.sale_journal.id)])
        self.onboarded_journal()
        self.assertEqual(Wizard.search_count([('journal_id', '=', self.sale_journal.id)]), before)

    def test_a_refused_onboarding_logs_a_warning_without_the_otp(self):
        self.zatca.answers['compliance'] = answer(400, {'message': 'Invalid OTP'})
        with self.assertLogs('odoo.addons.liwan_finance.models.zatca_service', 'WARNING') as logs:
            result = self.onboard()
        self.assertEqual(result.status_code, 422, result.text)
        self.assertEqual(
            [record.getMessage() for record in logs.records],
            [f'finance.zatca.onboard_failed company={self.company.id} journal={self.sale_journal.id} user={self.manager.id} code=zatca_rejected'],
        )
        self.assertNotIn(SANDBOX_OTP, ' '.join(logs.output))

    def test_the_integrations_status_follows_the_onboarded_journals(self):
        self.assertEqual(self._integration_status()['state'], 'not_configured')
        self.onboard()
        status = self._integration_status()
        self.assertEqual(
            (status['state'], status['status_message']), ('connected', 'ZATCA sandbox: 1 of 1 sales journals onboarded'),
        )

    def test_one_journal_of_two_leaves_the_integration_pending(self):
        self.env['account.journal'].create({
            'name': 'Second sales', 'code': 'SAL2', 'type': 'sale', 'company_id': self.company.id,
        })
        self.onboard()
        status = self._integration_status()
        self.assertEqual((status['state'], status['status_message']), ('pending', 'ZATCA sandbox: 1 of 2 sales journals onboarded'))

    def test_a_company_without_its_address_is_refused_before_zatca_is_asked(self):
        self.company.write({'street': False, 'city': False})
        result = self.onboard()
        self.assertRefused(result, 422, 'company_profile_incomplete')
        self.assertEqual(result.json()['details']['missing'], ['street', 'city'])
        self.assertNotIn('Please set', result.json()['message'])
        self.assertEqual(self.zatca.endpoints(), [])
        self.assertFalse(self.sale_journal._l10n_sa_ready_to_submit_einvoices())

    def test_a_rejected_otp_is_422_zatca_rejected_and_changes_nothing(self):
        self.zatca.answers['compliance'] = answer(400, {'errors': [{'code': 'Invalid-OTP', 'message': f'Invalid OTP {SANDBOX_OTP}'}]})
        with self.assertLogs('odoo.addons.l10n_sa_edi.models.account_journal', 'WARNING') as logs:
            result = self.onboard()
        self.assertNotIn(SANDBOX_OTP, ' '.join(logs.output))
        self.assertRefused(result, 422, 'zatca_rejected')
        self.assertIn('Invalid OTP', result.json()['message'])
        self.assertNotIn(SANDBOX_OTP, result.text)
        self.assertNoSecrets(result)
        self.assertFalse(self.sale_journal._l10n_sa_ready_to_submit_einvoices())
        self.assertEqual(self._integration_status()['state'], 'not_configured')

    def test_zatca_down_is_502_zatca_unavailable(self):
        for name, handler in (
            ('503', lambda _body: reply(503, None, text='Service Unavailable')),
            ('no connection', unreachable),
        ):
            with self.subTest(name):
                self.zatca.answers['compliance'] = handler
                result = self.onboard()
                self.assertRefused(result, 502, 'zatca_unavailable')
                self.assertNotIn('Service Unavailable', result.text)
                self.assertFalse(self.sale_journal._l10n_sa_ready_to_submit_einvoices())

    def test_an_unexpected_http_status_is_502_without_echoing_the_body_in_any_language(self):
        self.manager.lang = 'ar_001'
        self.zatca.answers['compliance'] = lambda _body: reply(401, None, text='RAW-ZATCA-401-BODY')
        result = self.onboard()
        self.assertRefused(result, 502, 'zatca_unavailable')
        self.assertNotIn('RAW-ZATCA-401-BODY', result.text)
        self.assertFalse(self.sale_journal._l10n_sa_ready_to_submit_einvoices())

    def test_a_failed_compliance_check_is_422_zatca_rejected(self):
        self.zatca.answers['compliance/invoices'] = answer(200, {'validationResults': results('ERROR', errors=[ERROR])})
        result = self.onboard()
        self.assertRefused(result, 422, 'zatca_rejected')
        self.assertFalse(self.sale_journal._l10n_sa_ready_to_submit_einvoices())

    def test_failed_compliance_does_not_log_gateway_response_material(self):
        sentinel = 'COMPLIANCE-ECHO-SENSITIVE-FIXTURE'
        for expected, failure in (
            ('Compliance API returned an error', lambda _body: reply(503, None, text=sentinel)),
            ('Compliance validation failed', answer(200, {
                'validationResults': results('ERROR', errors=[{**ERROR, 'message': sentinel}]),
            })),
        ):
            with self.subTest(expected=expected):
                self.zatca.answers['compliance/invoices'] = failure
                with self.assertLogs('odoo.addons.l10n_sa_edi.models.account_journal', 'WARNING') as logs:
                    result = self.onboard()
                self.assertRefused(result, 422, 'zatca_rejected')
                self.assertNotIn(sentinel, result.text)
                self.assertIn(expected, '\n'.join(logs.output))
                self.assertNotIn(sentinel, '\n'.join(logs.output))

    def test_a_failed_re_onboarding_keeps_the_working_onboarding(self):
        self.onboarded_journal()
        self.zatca.answers['compliance'] = answer(400, {'errors': [{'code': 'Invalid-OTP', 'message': 'Invalid OTP'}]})
        self.assertRefused(self.onboard(), 422, 'zatca_rejected')
        self.assertTrue(self.sale_journal._l10n_sa_ready_to_submit_einvoices())
        self.assertEqual(self._integration_status()['state'], 'connected')
        self.zatca.answers.clear()
        self.assertEqual(self.onboard().status_code, 200)

    def test_the_otp_is_validated_before_any_network_call(self):
        url = f'/api/v1/finance/zatca/journals/{self.sale_journal.id}/onboard'
        for body, field in (({}, 'otp'), ({'otp': '12'}, 'otp'), ({'otp': 123345}, 'otp'), ({'otp': '123345', 'mode': 'prod'}, 'mode')):
            with self.subTest(body=body), self.zatca.patched():
                self.assertRefused(self.api('POST', url, json=body), 422, 'invalid', field=field)
        self.assertEqual(self.zatca.calls, [])

    def _credentials(self):
        """Whether the journal holds its credentials and until when, never their values."""
        journal = self.sale_journal.sudo()
        return (
            bool(journal.l10n_sa_production_csid_json), journal.l10n_sa_production_csid_validity,
            bool(journal.l10n_sa_latest_submission_hash), self.company.sudo().l10n_sa_private_key_id.id,
        )

    def _mode_change_events(self):
        return self.env['liwan.finance.audit.event'].search_count([
            ('company_id', '=', self.company.id), ('action', '=', 'company_written'),
        ])

    def test_a_journal_of_another_company_or_type_is_404(self):
        for journal in (self._journal(self.other_company, 'sale'), self.bank, self.sale_journal.browse(999999)):
            with self.subTest(journal=journal.id):
                self.assertRefused(self.onboard(journal), 404, 'not_found')
        self.assertEqual(self.zatca.calls, [])

    def test_the_capabilities_gate_every_route(self):
        url = f'/api/v1/finance/zatca/journals/{self.sale_journal.id}/onboard'
        for login in ('zatca_reader', OUTSIDER_LOGIN):
            self.authenticate(login, OUTSIDER_PASSWORD if login == OUTSIDER_LOGIN else 'finance_write_pass_123')
            with self.subTest(login=login), self.zatca.patched():
                self.assertRefused(self.api('POST', url, json={'otp': '123345'}), 403, 'forbidden')
        self.assertEqual(self.zatca.calls, [])
        self.login_as('zatca_reader')
        self.assertEqual(self.api('GET', STATUS).status_code, 200)
        self.authenticate(OUTSIDER_LOGIN, OUTSIDER_PASSWORD)
        self.assertRefused(self.api('GET', STATUS), 403, 'forbidden')

    def test_a_closed_feature_refuses_the_routes(self):
        set_probe_feature(self, key='finance.enabled', enabled=False)
        self.assertEqual(self.api('GET', STATUS).status_code, 403)
        self.assertEqual(self.onboard().status_code, 403)


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceZatcaSubmission(LiwanZatcaCase):

    def setUp(self):
        super().setUp()
        self.onboarded_journal()

    def _state(self, invoice):
        result = self.api('GET', f'/api/v1/finance/invoices/{invoice["id"]}/zatca')
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(set(result.json()), SUBMISSION_KEYS)
        return result.json()

    def test_a_posted_invoice_waits_until_it_is_submitted(self):
        invoice = self.sale_invoice()
        state = self._state(invoice)
        self.assertEqual((state['state'], state['mode'], state['errors'], state['warnings']), ('pending', 'clearance', [], []))

    def test_a_standard_invoice_is_cleared(self):
        invoice = self.sale_invoice()
        result = self.submit(invoice)
        self.assertEqual(result.status_code, 200, result.text)
        body = result.json()
        self.assertEqual((body['state'], body['mode'], body['errors'], body['warnings']), ('accepted', 'clearance', [], []))
        self.assertTrue(body['qr_present'])
        self.assertEqual(self.zatca.endpoints()[-1], 'invoices/clearance/single')
        self.assertNoSecrets(result)
        self.assertEqual(self._state(invoice), body)
        detail = self.api('GET', f'/api/v1/finance/invoices/{invoice["id"]}').json()
        self.assertEqual(detail['zatca']['submission'], body)

    def test_a_simplified_invoice_is_reported(self):
        invoice = self.sale_invoice(self.b2c_buyer)
        body = self.submit(invoice).json()
        self.assertEqual((body['state'], body['mode']), ('accepted', 'reporting'))
        self.assertEqual(self.zatca.endpoints()[-1], 'invoices/reporting/single')

    def test_acceptance_with_warnings_lists_them(self):
        def accepted_with_warnings(body):
            cleared = json.loads(FakeZatca._clearance(body).text)
            return reply(202, {**cleared, 'validationResults': results('WARNING', warnings=[WARNING])})

        self.zatca.answers['invoices/clearance/single'] = accepted_with_warnings
        body = self.submit(self.sale_invoice()).json()
        self.assertEqual(body['state'], 'accepted')
        self.assertEqual(body['warnings'], [{'code': WARNING['code'], 'message': WARNING['message']}])

    def test_a_rejected_invoice_answers_422_with_the_errors_and_can_be_retried(self):
        invoice = self.sale_invoice()
        self.zatca.answers['invoices/clearance/single'] = answer(400, {'validationResults': results('ERROR', errors=[ERROR])})
        result = self.submit(invoice)
        self.assertRefused(result, 422, 'zatca_rejected')
        submission = result.json()['details']['submission']
        self.assertEqual((submission['state'], submission['errors']), ('rejected', [{'code': ERROR['code'], 'message': ERROR['message']}]))
        self.assertEqual(self._state(invoice), submission)
        self.assertRefused(self.submit(invoice), 422, 'invalid_state')
        self.zatca.answers.clear()
        self.elapse_retry_spacing(invoice)
        retried = self.submit(invoice, 'retry')
        self.assertEqual(retried.status_code, 200, retried.text)
        self.assertEqual(retried.json()['state'], 'accepted')

    def test_zatca_down_keeps_the_invoice_retryable_without_leaking_the_response(self):
        invoice = self.sale_invoice()
        self.zatca.answers['invoices/clearance/single'] = lambda _body: reply(503, None, text='UPSTREAM-RAW-BODY')
        result = self.submit(invoice)
        self.assertRefused(result, 502, 'zatca_unavailable')
        self.assertNotIn('UPSTREAM-RAW-BODY', result.text)
        self.assertEqual(result.json()['details']['submission']['state'], 'retry')
        self.assertEqual(self._state(invoice)['state'], 'retry')
        self.zatca.answers['invoices/clearance/single'] = unreachable
        self.elapse_retry_spacing(invoice)
        self.assertRefused(self.submit(invoice, 'retry'), 502, 'zatca_unavailable')
        self.zatca.answers.clear()
        self.elapse_retry_spacing(invoice)
        self.assertEqual(self.submit(invoice, 'retry').json()['state'], 'accepted')

    def test_the_submission_outcome_leaves_a_log_record_and_audit_events(self):
        invoice = self.sale_invoice()
        self.zatca.answers['invoices/clearance/single'] = lambda _body: reply(503, None, text='UPSTREAM-RAW-BODY')
        with self.assertLogs('odoo.addons.liwan_finance.models.zatca_service', 'INFO') as logs:
            self.assertRefused(self.submit(invoice), 502, 'zatca_unavailable')
            self.zatca.answers.clear()
            self.elapse_retry_spacing(invoice)
            self.assertEqual(self.submit(invoice, 'retry').json()['state'], 'accepted')
        move = self.env['account.move'].browse(invoice['id'])
        self.assertEqual([record.levelname for record in logs.records], ['WARNING', 'INFO'])
        self.assertEqual(
            logs.records[0].getMessage(),
            f'finance.zatca.submitted company={self.company.id} move={move.id} user={self.manager.id} retry=False state=retry',
        )
        self.assertIn('state=accepted', logs.output[1])
        self.assertNotIn('UPSTREAM-RAW-BODY', ' '.join(logs.output))
        events = self.env['liwan.finance.audit.event'].search([('action', '=', 'zatca_submitted'), ('res_id', '=', move.id)], order='id')
        self.assertEqual(events.mapped('outcome'), ['retry', 'accepted'])

    def test_an_accepted_invoice_cannot_be_submitted_again(self):
        invoice = self.sale_invoice()
        self.submit(invoice)
        calls = len(self.zatca.calls)
        for action in ('submit', 'retry'):
            self.assertRefused(self.submit(invoice, action), 422, 'invalid_state')
        self.assertEqual(len(self.zatca.calls), calls)

    def test_a_draft_or_foreign_invoice_is_not_submitted(self):
        draft = self.create_invoice(self.invoice_body(partner_id=self.b2b_buyer.id))
        self.assertEqual(self._state(draft)['state'], 'not_applicable')
        self.assertRefused(self.submit(draft), 422, 'zatca_not_applicable')
        foreign = {'id': self.other_invoice.id}
        self.assertRefused(self.submit(foreign), 404, 'not_found')
        self.assertEqual(self.api('GET', f'/api/v1/finance/invoices/{foreign["id"]}/zatca').status_code, 404)
        self.assertEqual(self.zatca.endpoints().count('invoices/clearance/single'), 0)

    def test_a_journal_that_lost_its_onboarding_refuses_422(self):
        invoice = self.sale_invoice()
        self.sale_journal.sudo().l10n_sa_production_csid_json = False
        self.assertRefused(self.submit(invoice), 422, 'zatca_not_onboarded')

    def test_the_capabilities_gate_the_submission(self):
        invoice = self.sale_invoice()
        for login in ('zatca_reader', OUTSIDER_LOGIN):
            self.authenticate(login, OUTSIDER_PASSWORD if login == OUTSIDER_LOGIN else 'finance_write_pass_123')
            for action in ('submit', 'retry'):
                with self.subTest(login=login, action=action):
                    self.assertRefused(self.submit(invoice, action), 403, 'forbidden')
        self.authenticate(OUTSIDER_LOGIN, OUTSIDER_PASSWORD)
        self.assertRefused(self.api('GET', f'/api/v1/finance/invoices/{invoice["id"]}/zatca'), 403, 'forbidden')
        self.login_as('zatca_submitter')
        self.assertEqual(self.submit(invoice).json()['state'], 'accepted')

    def test_a_custom_role_with_the_submit_capability_can_submit_and_the_audit_row_is_written(self):
        self.onboarded_journal()
        invoice = self.sale_invoice()
        self.user_with('zatca_custom_submitter', ['finance.zatca.read', 'finance.zatca.submit', 'finance.invoices.read'])
        self.login_as('zatca_custom_submitter')
        self.assertEqual(self.submit(invoice).json()['state'], 'accepted')
        event = self.env['liwan.finance.audit.event'].search([('action', '=', 'zatca_submitted'), ('res_id', '=', invoice['id'])])
        self.assertEqual((event.outcome, event.create_uid.login), ('accepted', 'zatca_custom_submitter'))

    def test_the_service_checks_the_capability_itself(self):
        service = self.env['liwan.finance.zatca'].with_user(self.reader).with_company(self.company)
        with self.assertRaises(AccessError):
            service._liwan_submit(self.invoice.id, False)
        with self.assertRaises(AccessError):
            service._liwan_onboard(self.sale_journal.id, '123456')

    def _document(self, invoice):
        return self.env['account.move'].browse(invoice['id']).edi_document_ids

    def test_zatca_warning_codes_on_a_pending_document_are_shown_not_hidden(self):
        invoice = self.sale_invoice()
        self._document(invoice).write({
            'blocking_level': 'warning', 'error': '<b>[202] </b><b>BR-KSA-08</b> : seller id &amp; scheme <br/>',
        })
        state = self._state(invoice)
        self.assertEqual(state['state'], 'retry')
        self.assertEqual(state['errors'], [{'code': 'BR-KSA-08', 'message': 'seller id & scheme'}])

    def test_a_local_failure_is_blocked_and_never_echoes_a_dumped_response(self):
        invoice = self.sale_invoice()
        document = self._document(invoice)
        document.write({'blocking_level': 'error', 'error': 'Error: This invoice is blocked due to INV/1. Please check it.'})
        state = self._state(invoice)
        self.assertEqual((state['state'], state['errors']), (
            'blocked', [{'code': None, 'message': 'Error: This invoice is blocked due to INV/1. Please check it.'}],
        ))
        document.write({'error': "Invoice could not be cleared:\n{'clearedInvoice': 'RAW-SECRET'}"})
        state = self._state(invoice)
        self.assertEqual(state['state'], 'blocked')
        self.assertNotIn('RAW-SECRET', json.dumps(state))

    def test_an_unexpected_clearance_verdict_is_a_local_error_422(self):
        invoice = self.sale_invoice()
        self.zatca.answers['invoices/clearance/single'] = answer(200, {'clearanceStatus': 'NOT_CLEARED', 'validationResults': results()})
        result = self.submit(invoice)
        self.assertRefused(result, 422, 'zatca_local_error')
        self.assertEqual(result.json()['details']['submission']['state'], 'blocked')
        self.assertNotIn('NOT_CLEARED', result.text)

    def test_a_refused_certificate_asks_to_onboard_again(self):
        invoice = self.sale_invoice()
        self.zatca.answers['invoices/clearance/single'] = lambda _body: reply(401, None, text='RAW-ZATCA-401-BODY')
        result = self.submit(invoice)
        self.assertRefused(result, 422, 'zatca_unauthorized')
        self.assertNotIn('RAW-ZATCA-401-BODY', result.text)
        self.assertIn('onboard the journal again', result.json()['message'])
        self.assertEqual(self._state(invoice)['state'], 'unauthorized')

    def test_a_document_being_sent_by_another_process_is_422_invalid_state(self):
        invoice = self.sale_invoice()
        busy = UserError('This document is being sent by another process already. ')
        with patch.object(type(self.env['account.move']), 'action_process_edi_web_services', side_effect=busy):
            self.assertRefused(self.submit(invoice), 422, 'invalid_state')

    def test_the_read_capability_needs_the_invoices_read_capability(self):
        dependencies = self.env['liwan.access.service']._liwan_permission_dependencies()
        self.assertEqual(dependencies['finance.zatca.read'], {'finance.invoices.read'})
        self.assertIn('finance.zatca.read', dependencies['finance.zatca.manage'])
        self.assertIn('finance.zatca.read', dependencies['finance.zatca.submit'])


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceZatcaApiModeGuard(LiwanZatcaCase):

    def test_a_direct_write_refuses_switching_the_environment(self):
        for mode in ('preprod', 'prod'):
            with self.subTest(mode), self.assertRaises(ValidationError), self.env.cr.savepoint():
                self.company.l10n_sa_api_mode = mode
        self.company.l10n_sa_api_mode = 'sandbox'
        self.assertEqual(self.company.l10n_sa_api_mode, 'sandbox')


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceZatcaWorkList(LiwanZatcaCase):
    """The work list of the e-invoices ZATCA has not accepted."""

    DOCUMENTS = '/api/v1/finance/zatca/documents'

    def waiting_invoices(self):
        self.onboarded_journal()
        pending, retry, rejected, blocked = (self.sale_invoice() for _index in range(4))
        for invoice, level, error in (
            (retry, 'warning', 'ZATCA could not be reached'),
            (rejected, 'error', '<p>BR-KSA-F-06-C01 : The invoice type code is not valid</p>'),
            (blocked, 'error', 'signing failed'),
        ):
            self.env['account.move'].browse(invoice['id']).edi_document_ids.write({'blocking_level': level, 'error': error})
        return {'pending': pending, 'retry': retry, 'rejected': rejected, 'blocked': blocked}

    def test_the_list_holds_every_unaccepted_document_with_its_state(self):
        invoices = self.waiting_invoices()
        body = self.api('GET', self.DOCUMENTS).json()
        self.assertEqual(body['total'], 4)
        states = {item['invoice']['id']: item['submission']['state'] for item in body['items']}
        self.assertEqual(states, {invoices[name]['id']: name for name in invoices})
        item = next(item for item in body['items'] if item['submission']['state'] == 'rejected')
        self.assertEqual(item['submission']['errors'][0]['code'], 'BR-KSA-F-06-C01')
        self.assertEqual(set(item), {'invoice', 'partner', 'date', 'amount_total', 'move_type', 'submission'})
        self.assertEqual(secret_keys(body), set())

    def test_the_list_is_filtered_by_state_and_never_holds_another_company(self):
        invoices = self.waiting_invoices()
        self.env['account.edi.document'].create({
            'move_id': self.other_invoice.id, 'edi_format_id': self.env.ref('l10n_sa_edi.edi_sa_zatca').id, 'state': 'to_send',
        })
        only = self.api('GET', f'{self.DOCUMENTS}?state=rejected').json()
        self.assertEqual([item['invoice']['id'] for item in only['items']], [invoices['rejected']['id']])
        self.assertEqual(self.api('GET', self.DOCUMENTS).json()['total'], 4)
        self.assertRefused(self.api('GET', f'{self.DOCUMENTS}?state=accepted'), 422, 'invalid', 'state')

    def test_a_document_leaves_the_list_once_zatca_accepts_it(self):
        invoices = self.waiting_invoices()
        self.env['account.move'].browse(invoices['pending']['id']).edi_document_ids.write({'state': 'sent'})
        ids = [item['invoice']['id'] for item in self.api('GET', self.DOCUMENTS).json()['items']]
        self.assertNotIn(invoices['pending']['id'], ids)

    def test_the_list_needs_the_zatca_read_capability(self):
        self.authenticate(OUTSIDER_LOGIN, OUTSIDER_PASSWORD)
        self.assertRefused(self.api('GET', self.DOCUMENTS), 403, 'forbidden')


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceZatcaAcceptedDocumentIsFinal(LiwanZatcaCase):
    """A ZATCA document that carries a chain index is final: reset to draft and cancel are refused.

    The index is kept on acceptance and on a submission that timed out, where the document still waits in ``to_send``;
    a rejection clears it, so a rejected invoice stays correctable.
    """

    INVOICES = '/api/v1/finance/invoices'

    def accepted_invoice(self):
        self.onboarded_journal()
        invoice = self.sale_invoice()
        self.assertEqual(self.submit(invoice).json()['state'], 'accepted')
        return invoice

    def timed_out_invoice(self):
        """An invoice whose submission got no answer: its document waits in ``to_send`` and keeps the chain index."""
        self.onboarded_journal()
        invoice = self.sale_invoice()
        self.zatca.answers['invoices/clearance/single'] = unreachable
        self.assertRefused(self.submit(invoice), 502, 'zatca_unavailable')
        move = self.env['account.move'].browse(invoice['id'])
        self.assertTrue(move.l10n_sa_chain_index)
        self.assertEqual(zatca_document(move).state, 'to_send')
        return invoice

    def test_reset_to_draft_of_an_accepted_document_is_422(self):
        invoice = self.accepted_invoice()
        result = self.api('POST', f'{self.INVOICES}/{invoice["id"]}/reset-to-draft', json={})
        self.assertRefused(result, 422, 'invalid')
        self.assertIn('credit note', result.json()['message'])
        self.assertEqual(self.env['account.move'].browse(invoice['id']).state, 'posted')

    def test_cancel_of_an_accepted_document_is_422(self):
        invoice = self.accepted_invoice()
        self.assertRefused(self.api('POST', f'{self.INVOICES}/{invoice["id"]}/cancel', json={}), 422, 'invalid')
        self.assertEqual(self.env['account.move'].browse(invoice['id']).state, 'posted')

    def test_a_timed_out_submission_keeps_its_chain_index_and_cannot_be_reset(self):
        invoice = self.timed_out_invoice()
        for route in ('reset-to-draft', 'cancel'):
            with self.subTest(route):
                refused = self.api('POST', f'{self.INVOICES}/{invoice["id"]}/{route}', json={})
                self.assertRefused(refused, 422, 'invalid')
                # Not accepted yet: the message asks for the answer, not for a credit note.
                self.assertIn('has not answered', refused.json()['message'])
        self.assertEqual(self.env['account.move'].browse(invoice['id']).state, 'posted')
        body = self.api('GET', f'{self.INVOICES}/{invoice["id"]}').json()
        self.assertNotIn('reset_to_draft', body['allowed_actions'])
        self.assertNotIn('cancel', body['allowed_actions'])

    def test_a_document_that_was_rejected_can_still_be_reset_and_corrected(self):
        self.onboarded_journal()
        invoice = self.sale_invoice()
        self.zatca.answers['invoices/clearance/single'] = answer(400, {'validationResults': results('ERROR', errors=[ERROR])})
        self.assertRefused(self.submit(invoice), 422, 'zatca_rejected')
        # Stock clears the chain index on a rejection, so the invoice is correctable again.
        self.assertFalse(self.env['account.move'].browse(invoice['id']).l10n_sa_chain_index)
        reset = self.api('POST', f'{self.INVOICES}/{invoice["id"]}/reset-to-draft', json={})
        self.assertEqual(reset.status_code, 200, reset.text)
        self.assertEqual(reset.json()['state'], 'draft')

    def test_the_record_page_offers_no_reset_or_cancel_after_acceptance(self):
        invoice = self.accepted_invoice()
        body = self.api('GET', f'{self.INVOICES}/{invoice["id"]}').json()
        self.assertNotIn('reset_to_draft', body['allowed_actions'])
        self.assertNotIn('cancel', body['allowed_actions'])


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceZatcaChangedBuyer(LiwanZatcaCase):
    """A document is sent only while its contact still belongs to the customer the invoice was booked on.

    The refusal is in Arabic, the language of the UI, although the users and the company of the fixture keep English.
    """

    CLEARANCE = 'invoices/clearance/single'
    OLD = 'Al Noor Company'
    NEW = 'Al Fajr & <Sons> (Trading)'
    MOVED = (
        f'جهة اتصاله تتبع الآن {NEW}. تراجع عن ذلك وأعد الإرسال، أو أعده إلى مسودة إن أمكن واختر {OLD}، '
        'وهو العميل المسجّل عليه، ثم احفظ ورحّل.'
    )
    MOVED_UNANSWERED = (
        f'مسجّل على {OLD} لكن جهة اتصاله تتبع الآن {NEW}. لا يمكن إعادته إلى مسودة: تراجع عن تغيير جهة الاتصال ثم أعد الإرسال.'
    )
    NOTE = (
        f'مسجّل على {NEW} لا على عميل الفاتورة التي يصحّحها. أعده إلى مسودة (ألغِ مدفوعاته أولًا إن وُجدت) واختر {OLD} '
        'ثم احفظ ورحّل.'
    )

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['res.lang']._activate_lang('ar_001')
        cls.contact = cls.env['res.partner'].create({
            'name': 'Sami Contact', 'parent_id': cls.b2b_buyer.id, 'type': 'contact', 'liwan_party': True,
        })
        # A name that is HTML and looks like a dumped response: it is stored as HTML and must reach the API whole.
        cls.new_customer = cls.b2b_buyer.copy({'name': 'Al Fajr & <Sons> {Trading}', 'vat': '399999999700003'})
        cls.new_customer.liwan_party = True

    def setUp(self):
        super().setUp()
        self.onboarded_journal()
        self.invoice = self.sale_invoice(self.contact)
        self.move = self.env['account.move'].browse(self.invoice['id'])

    def _move_contact(self, customer):
        """Put the contact under ``customer`` behind the ORM: the gate is the last check, whatever a write of the contact
        does to its documents."""
        self.env.flush_all()
        self.env.cr.execute(
            'UPDATE res_partner SET parent_id = %s, commercial_partner_id = %s WHERE id = %s',
            [customer.id, customer.id, self.contact.id],
        )
        self.env.invalidate_all()

    def _next_chain_index(self):
        sequence = self.sale_journal.sudo().l10n_sa_chain_sequence_id
        sequence.invalidate_recordset()
        return sequence.number_next_actual

    def _refused_message(self, move, action='submit'):
        """Send ``move``, expect a blocked document without a network call or a chain index, and return its message."""
        calls, next_index, kept_index = len(self.zatca.calls), self._next_chain_index(), move.l10n_sa_chain_index
        if action == 'retry':
            self.elapse_retry_spacing({'id': move.id})
        result = self.submit({'id': move.id}, action)
        self.assertEqual(result.status_code, 422, result.text)
        self.assertRefused(result, 422, 'zatca_local_error')
        submission = result.json()['details']['submission']
        self.assertEqual((submission['state'], len(submission['errors'])), ('blocked', 1))
        self.assertIsNone(submission['errors'][0]['code'])
        self.assertEqual(len(self.zatca.calls), calls)
        move.invalidate_recordset()
        self.assertEqual((self._next_chain_index(), move.l10n_sa_chain_index), (next_index, kept_index))
        document = zatca_document(move)
        self.assertEqual((document.state, document.blocking_level), ('to_send', 'error'))
        return submission['errors'][0]['message']

    def _accepted(self, move, action='submit'):
        if action == 'retry':
            self.elapse_retry_spacing({'id': move.id})
        result = self.submit({'id': move.id}, action)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()['state'], 'accepted')

    def _book_again(self, move, customer):
        """What the advice says: back to draft, choose ``customer``, save and post."""
        url = f'/api/v1/finance/invoices/{move.id}'
        for method, route, body in (
            ('POST', f'{url}/reset-to-draft', {}), ('PATCH', url, {'partner_id': customer.id}), ('POST', f'{url}/post', {}),
        ):
            answered = self.api(method, route, json=body)
            self.assertEqual(answered.status_code, 200, answered.text)
        move.invalidate_recordset()

    def _posted_note(self, route, body):
        created = self.api('POST', f'/api/v1/finance/invoices/{self.move.id}/{route}', json=body)
        self.assertEqual(created.status_code, 201, created.text)
        note = self.env['account.move'].browse(created.json()['id'])
        note.l10n_sa_reason = 'BR-KSA-17-reason-1'
        self.post_invoice(note.id)
        note.invalidate_recordset()
        return note

    def _note_as_stock_books_it(self, route, body):
        """A posted note without ``account.move._liwan_note_values`` of ``liwan_payments``, which addresses it to the customer
        of its original: the gate is the last check, whatever the addons before it do."""
        with patch.object(self.registry['account.move'], '_liwan_note_values', lambda _moves, vals: vals):
            return self._posted_note(route, body)

    def test_an_invoice_whose_contact_kept_its_customer_is_sent(self):
        self.assertEqual(self.move.commercial_partner_id, self.b2b_buyer)
        self._accepted(self.move)
        self.assertEqual(self.zatca.endpoints()[-1], self.CLEARANCE)

    def test_an_invoice_whose_contact_moved_is_blocked_until_its_customer_is_saved_again(self):
        self._move_contact(self.new_customer)
        self.assertEqual(self.move.commercial_partner_id, self.b2b_buyer)
        self.assertEqual(self._refused_message(self.move), self.MOVED)
        self.assertFalse(self.move.l10n_sa_chain_index)
        self._book_again(self.move, self.b2b_buyer)
        self._accepted(self.move)

    def test_a_paid_invoice_cannot_return_to_draft_and_is_sent_once_the_contact_is_back(self):
        paid = self.api('POST', '/api/v1/finance/payments', json=self.pay_body([self.invoice], payment_date=self.today()))
        self.assertEqual(paid.status_code, 201, paid.text)
        self._move_contact(self.new_customer)
        self.assertEqual(self._refused_message(self.move), self.MOVED)
        reset = self.api('POST', f'/api/v1/finance/invoices/{self.move.id}/reset-to-draft', json={})
        self.assertRefused(reset, 422, 'has_payments')
        self._move_contact(self.b2b_buyer)
        self._accepted(self.move, 'retry')

    def test_the_cron_refuses_the_moved_contact_without_marking_the_document_sent(self):
        self._move_contact(self.new_customer)
        calls, next_index = len(self.zatca.calls), self._next_chain_index()
        with self.zatca.patched():
            self.env['account.edi.document'].with_context(lang=None)._cron_process_documents_web_services(job_count=1)
        document = zatca_document(self.move)
        self.assertEqual((document.state, document.blocking_level), ('to_send', 'error'))
        self.assertEqual((len(self.zatca.calls), self._next_chain_index()), (calls, next_index))
        self.assertFalse(self.move.l10n_sa_chain_index)
        submission = self.api('GET', f'/api/v1/finance/invoices/{self.move.id}/zatca').json()
        self.assertEqual(submission['errors'], [{'code': None, 'message': self.MOVED}])

    def test_an_unanswered_invoice_is_blocked_after_the_move_and_sent_once_the_contact_is_back(self):
        self.zatca.answers[self.CLEARANCE] = unreachable
        self.assertRefused(self.submit(self.invoice), 502, 'zatca_unavailable')
        self.move.invalidate_recordset()
        self.assertTrue(self.move.l10n_sa_chain_index)
        self.zatca.answers.clear()
        self._move_contact(self.new_customer)
        self.assertEqual(self._refused_message(self.move, 'retry'), self.MOVED_UNANSWERED)
        self._move_contact(self.b2b_buyer)
        self._accepted(self.move, 'retry')

    def test_a_note_booked_on_the_new_customer_of_the_contact_is_blocked_until_it_is_booked_on_the_original_one(self):
        self._accepted(self.move)
        for route, body in (('credit-note', {}), ('debit-note', {'copy_lines': True})):
            with self.subTest(route):
                self._move_contact(self.new_customer)
                note = self._note_as_stock_books_it(route, body)
                self.assertEqual(
                    note.commercial_partner_id, self.new_customer,
                    'Stock now books a note on the customer of the document it corrects: remove the check of the original in '
                    '_liwan_buyer_error (models/zatca_runtime.py) and its entry in docs/odoo-update-assessment.md, section 9.',
                )
                self.assertEqual(self._refused_message(note), self.NOTE)
                # Undoing the change of the contact books nothing again: the note still names the customer to choose.
                self._move_contact(self.b2b_buyer)
                self.assertEqual(self._refused_message(note, 'retry'), self.NOTE)
                self._book_again(note, self.b2b_buyer)
                self._accepted(note)

    def test_a_note_of_an_invoice_whose_customer_joined_a_company_goes_to_that_company(self):
        """Stock re-books the items of the invoice on the company its customer joined and leaves its header on the customer."""
        self._accepted(self.move)
        self.new_customer.vat = self.b2b_buyer.vat  # stock joins only parties of one VAT number
        # Data written before the refusal of a customer with documents may hold it.
        with patch.object(self.registry['res.partner'], '_liwan_owns_documents', lambda _self: False):
            self.b2b_buyer.write({'is_company': False, 'parent_id': self.new_customer.id})
        self.assertEqual((self.move.commercial_partner_id, self.move.line_ids.partner_id), (self.b2b_buyer, self.new_customer))
        for route, body in (('credit-note', {}), ('debit-note', {'copy_lines': True})):
            with self.subTest(route):
                note = self._posted_note(route, body)
                self.assertEqual(note.commercial_partner_id, self.new_customer)
                self._accepted(note)
        third = self.new_customer.copy({'name': 'Third Company', 'liwan_party': True})
        self._move_contact(third)
        wrong = self._note_as_stock_books_it('credit-note', {})
        self.assertEqual(wrong.commercial_partner_id, third)
        self.assertEqual(self._refused_message(wrong), self.NOTE.replace(self.NEW, third.name).replace(self.OLD, self.NEW))
        self._book_again(wrong, self.new_customer)
        self._accepted(wrong)

    def test_an_ordinary_note_is_sent(self):
        self._accepted(self.move)
        for route, body in (('credit-note', {}), ('debit-note', {'copy_lines': True})):
            with self.subTest(route):
                self._accepted(self._posted_note(route, body))

    def test_an_unanswered_note_is_sent_again_after_its_original_was_booked_on_another_customer(self):
        note = self._posted_note('credit-note', {})
        self.zatca.answers[self.CLEARANCE] = unreachable
        self.assertRefused(self.submit({'id': note.id}), 502, 'zatca_unavailable')
        note.invalidate_recordset()
        self.assertTrue(note.l10n_sa_chain_index)
        self.zatca.answers.clear()
        self._book_again(self.move, self.new_customer)
        self.assertEqual((self.move.commercial_partner_id, note.commercial_partner_id), (self.new_customer, self.b2b_buyer))
        self._accepted(note, 'retry')

    def test_every_refusal_fits_the_api_text_with_long_names_and_is_in_english_without_arabic(self):
        note = self._posted_note('credit-note', {})
        self.b2b_buyer.name, self.new_customer.name = 'A' * 120, 'B' * 120
        self._move_contact(self.new_customer)
        wrong_note = self._note_as_stock_books_it('credit-note', {})
        old, new = 'A' * 35 + '…', 'B' * 35 + '…'
        english = {
            (self.move, 0): f'Its contact is now under {new}. Undo that change and send again, or, if it can return to draft, '
                            f'choose {old} as booked, save and post.',
            (note, 7): f'Booked for {old} but its contact is now under {new}. '
                       'It cannot return to draft: undo the change of the contact, then send again.',
            (wrong_note, 0): f'Booked for {new}, not the customer of the invoice it corrects. '
                             f'Reset it to draft (cancel any payment first), choose {old}, save and post.',
        }
        for (move, chain_index), text in english.items():
            with self.subTest(text):
                move.l10n_sa_chain_index = chain_index
                arabic = self._refused_message(move, 'retry')
                self.assertTrue(old in arabic and new in arabic, arabic)
                # The serializer cuts at the limit: a text that ends its sentence was not cut.
                self.assertTrue(arabic.endswith('.') and len(arabic) <= MAX_LOCAL_TEXT, arabic)
                with patch('odoo.addons.liwan_finance.models.zatca_runtime.DEFAULT_LANG', 'fr_FR'):
                    self.assertEqual(self._refused_message(move, 'retry'), text)

    def test_stock_still_names_the_present_customer_of_the_contact_to_zatca(self):
        self._move_contact(self.new_customer)
        xml = self.env.ref('l10n_sa_edi.edi_sa_zatca')._l10n_sa_generate_zatca_template(self.move)
        names = etree.fromstring(xml).xpath(
            '//*[local-name()="AccountingCustomerParty"]//*[local-name()="PartyLegalEntity"]/*[local-name()="RegistrationName"]/text()',
        )
        self.assertEqual(
            names, [self.new_customer.name],
            'Stock now names the booked customer: remove the check of the present customer in _liwan_buyer_error '
            '(models/zatca_runtime.py), its texts and tests, and its entry in docs/odoo-update-assessment.md, section 9.',
        )


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceZatcaRetryScope(LiwanZatcaCase):
    """A ZATCA retry clears the ZATCA document's failure only: another EDI format keeps its own error."""

    def test_the_retry_leaves_another_format_failing(self):
        self.onboarded_journal()
        invoice = self.sale_invoice()
        zatca = self.env['account.move'].browse(invoice['id']).edi_document_ids
        self.assertEqual(zatca.edi_format_id.code, 'sa_zatca')
        zatca.write({'blocking_level': 'error', 'error': '<p>BR-KSA-F-06-C01 : The invoice type code is not valid</p>'})
        other_format = self.env['account.edi.format'].create({'name': 'Other EDI', 'code': 'liwan_test_other'})
        other = self.env['account.edi.document'].create({
            'move_id': invoice['id'], 'edi_format_id': other_format.id, 'state': 'to_send',
            'blocking_level': 'error', 'error': 'the other format failed',
        })
        self.assertEqual(self.submit(invoice, 'retry').json()['state'], 'accepted')
        self.assertEqual((other.blocking_level, str(other.error)), ('error', '<p>the other format failed</p>'))
        # The ZATCA document itself was cleared and sent again.
        self.assertEqual((zatca.error, zatca.blocking_level), (False, False))
        self.assertEqual(zatca.state, 'sent')


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceZatcaRetryThrottle(LiwanZatcaCase):
    """A manual retry is counted, spaced by an escalating schedule and replayed by its Idempotency-Key (#513)."""

    def _failed(self):
        self.onboarded_journal()
        invoice = self.sale_invoice()
        self.zatca.answers['invoices/clearance/single'] = lambda _body: reply(503, None, text='down')
        self.assertRefused(self.submit(invoice), 502, 'zatca_unavailable')
        return invoice

    def _document(self, invoice):
        return self.env['account.move'].browse(invoice['id']).edi_document_ids

    def _keyed_retry(self, invoice):
        """The retry as the UI sends it: the key names the invoice and the retries already made."""
        headers = {'Content-Type': 'application/json', 'Idempotency-Key': f'zatca-retry-{invoice["id"]}-{self._document(invoice).liwan_zatca_retry_count}'}
        with self.zatca.patched():
            return self.url_open(f'/api/v1/finance/invoices/{invoice["id"]}/zatca/retry', json={}, headers=headers, method='POST')

    def test_an_immediate_second_retry_is_refused_until_the_spacing_has_passed(self):
        invoice = self._failed()
        self.assertRefused(self.submit(invoice, 'retry'), 422, 'retry_too_soon')
        self.elapse_retry_spacing(invoice)
        self.assertRefused(self.submit(invoice, 'retry'), 502, 'zatca_unavailable')
        calls = len(self.zatca.calls)
        refused = self.submit(invoice, 'retry')
        self.assertRefused(refused, 422, 'retry_too_soon')
        self.assertEqual(len(self.zatca.calls), calls)
        document = self._document(invoice)
        self.assertEqual(refused.json()['details'], {
            'next_retry_at': (document.liwan_zatca_last_attempt_at + datetime.timedelta(seconds=120)).isoformat() + 'Z',
            'retry_count': 1,
        })
        self.elapse_retry_spacing(invoice)
        self.zatca.answers.clear()
        self.assertEqual(self.submit(invoice, 'retry').json()['state'], 'accepted')

    def test_the_count_grows_with_each_retry_and_the_spacing_escalates_to_its_cap(self):
        invoice = self._failed()
        document = self._document(invoice)
        self.assertEqual(document.liwan_zatca_retry_count, 0)
        self.assertEqual(RETRY_SPACING_SECONDS, (30, 120, 300, 900, 3600))
        for _attempt in range(7):
            self.elapse_retry_spacing(invoice)
            self.assertRefused(self.submit(invoice, 'retry'), 502, 'zatca_unavailable')
        self.assertEqual(document.liwan_zatca_retry_count, 7)
        refused = self.submit(invoice, 'retry')
        self.assertRefused(refused, 422, 'retry_too_soon')
        waited = datetime.datetime.fromisoformat(refused.json()['details']['next_retry_at'].rstrip('Z')) - document.liwan_zatca_last_attempt_at
        self.assertEqual(waited, datetime.timedelta(seconds=3600))

    def test_the_schedule_is_30_120_300_900_then_the_hour_cap(self):
        invoice = self._failed()
        document = self._document(invoice)
        waits = []
        for _attempt in range(6):
            allowed_at = retry_allowed_at(document)
            waits.append(int((allowed_at - document.liwan_zatca_last_attempt_at).total_seconds()))
            self.elapse_retry_spacing(invoice)
            self.assertRefused(self.submit(invoice, 'retry'), 502, 'zatca_unavailable')
        self.assertEqual(waits, [30, 120, 300, 900, 3600, 3600])

    def test_the_serializer_exposes_the_count_and_the_next_allowed_time(self):
        invoice = self._failed()
        submission = self.api('GET', f'/api/v1/finance/invoices/{invoice["id"]}/zatca').json()
        self.assertEqual(submission['retry_count'], 0)
        self.assertTrue(submission['last_attempt_at'])
        self.assertTrue(submission['next_retry_at'])
        self.elapse_retry_spacing(invoice)
        self.submit(invoice, 'retry')
        listed = self.api('GET', '/api/v1/finance/zatca/documents').json()['items']
        row = next(item for item in listed if item['invoice']['id'] == invoice['id'])
        self.assertEqual(row['submission']['retry_count'], 1)
        self.assertGreater(row['submission']['next_retry_at'], row['submission']['last_attempt_at'])

    def test_an_accepted_document_has_no_next_retry(self):
        self.onboarded_journal()
        invoice = self.sale_invoice()
        body = self.submit(invoice).json()
        self.assertEqual((body['state'], body['retry_count'], body['next_retry_at']), ('accepted', 0, None))

    def test_the_same_idempotency_key_replays_the_first_answer_without_a_second_send(self):
        invoice = self._failed()
        self.elapse_retry_spacing(invoice)
        key = f'zatca-retry-{invoice["id"]}-0'
        url = f'/api/v1/finance/invoices/{invoice["id"]}/zatca/retry'
        headers = {'Content-Type': 'application/json', 'Idempotency-Key': key}
        with self.zatca.patched():
            first = self.url_open(url, json={}, headers=headers, method='POST')
            calls = len(self.zatca.calls)
            second = self.url_open(url, json={}, headers=headers, method='POST')
        self.assertRefused(first, 502, 'zatca_unavailable')
        self.assertEqual((second.status_code, second.json()), (first.status_code, first.json()))
        self.assertEqual(len(self.zatca.calls), calls)
        self.assertEqual(self._document(invoice).liwan_zatca_retry_count, 1)

    def test_a_refused_retry_leaves_no_key_and_no_count(self):
        invoice = self._failed()
        self.assertRefused(self._keyed_retry(invoice), 422, 'retry_too_soon')
        self.assertEqual(self._document(invoice).liwan_zatca_retry_count, 0)
        self.elapse_retry_spacing(invoice)
        self.assertRefused(self._keyed_retry(invoice), 502, 'zatca_unavailable')
        self.assertEqual(self._document(invoice).liwan_zatca_retry_count, 1)

    def test_a_replayed_key_does_not_bypass_the_capability(self):
        invoice = self._failed()
        self.elapse_retry_spacing(invoice)
        key = f'zatca-retry-{invoice["id"]}-0'
        url = f'/api/v1/finance/invoices/{invoice["id"]}/zatca/retry'
        headers = {'Content-Type': 'application/json', 'Idempotency-Key': key}
        with self.zatca.patched():
            self.url_open(url, json={}, headers=headers, method='POST')
        self.authenticate('zatca_reader', 'finance_write_pass_123')
        with self.zatca.patched():
            self.assertRefused(self.url_open(url, json={}, headers=headers, method='POST'), 403, 'forbidden')

    def test_a_submit_only_user_can_retry_with_a_key(self):
        """The idempotency store is granted to the submit capability: a user holding only submit (and the reads it needs) is not 403.

        No built-in role holds the submit capability without an invoices/payments/entries/bank management one, so the
        supported submit-only sets are custom roles: the shared fixture and a second custom role.
        """
        invoice = self._failed()
        self.user_with('zatca_second_submitter', ['finance.zatca.read', 'finance.zatca.submit', 'finance.invoices.read'])
        for login in ('zatca_submitter', 'zatca_second_submitter'):
            with self.subTest(login=login):
                self.elapse_retry_spacing(invoice)
                self.authenticate(login, 'finance_write_pass_123')
                self.assertRefused(self._keyed_retry(invoice), 502, 'zatca_unavailable')

    def test_a_resubmit_after_a_failed_send_is_throttled_and_counted_like_a_retry(self):
        invoice = self._failed()
        document = self._document(invoice)
        self.assertRefused(self.submit(invoice), 422, 'retry_too_soon')
        self.assertEqual(document.liwan_zatca_retry_count, 0)
        self.elapse_retry_spacing(invoice)
        self.assertRefused(self.submit(invoice), 502, 'zatca_unavailable')
        self.assertEqual(document.liwan_zatca_retry_count, 1)
        self.assertRefused(self.submit(invoice), 422, 'retry_too_soon')
        self.elapse_retry_spacing(invoice)
        self.zatca.answers.clear()
        self.assertEqual(self.submit(invoice).json()['state'], 'accepted')
        self.assertEqual(document.liwan_zatca_retry_count, 2)

    def test_the_first_send_is_not_throttled(self):
        self.onboarded_journal()
        invoice = self.sale_invoice()
        self.assertEqual(self.submit(invoice).json()['state'], 'accepted')
        self.assertEqual(self._document(invoice).liwan_zatca_retry_count, 0)

    def test_the_concurrent_send_guard_still_wins_after_the_spacing(self):
        invoice = self._failed()
        self.elapse_retry_spacing(invoice)
        busy = UserError('This document is being sent by another process already. ')
        with patch.object(type(self.env['account.move']), 'action_process_edi_web_services', side_effect=busy):
            self.assertRefused(self.submit(invoice), 422, 'invalid_state')
        self.assertEqual(self._document(invoice).liwan_zatca_retry_count, 0)


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceZatcaProductionSwitch(LiwanZatcaCase):
    """Entering production: complete profile, no stuck documents, the acknowledged responsibility; and never leaving it."""

    CONFIRMATIONS = {'sandbox': 'SANDBOX', 'preprod': 'SIMULATION', 'prod': 'PRODUCTION'}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.environment_holder = cls.user_with(
            'zatca_environment_holder', ['finance.invoices.read', 'finance.zatca.read', 'finance.zatca.environment'],
        )

    def _switch(self, mode, **extra):
        # Only the environment holder switches; setup (onboarding, invoices) runs as the default finance manager.
        self.login_as(self.environment_holder.login)
        return self.api('POST', MODE, json={'mode': mode, 'confirmation': self.CONFIRMATIONS[mode], **extra})

    def _mode(self):
        self.company.invalidate_recordset(['l10n_sa_api_mode'])
        return self.company.l10n_sa_api_mode

    def _events(self, action):
        return self.env['liwan.finance.audit.event'].search([('company_id', '=', self.company.id), ('action', '=', action)])

    def test_the_sandbox_goes_straight_to_production_and_the_acknowledgement_is_audited(self):
        self.onboarded_journal()
        with patch.object(type(self.sale_journal), '_l10n_sa_reset_certificates', autospec=True) as reset:
            response = self._switch('prod', acknowledge_responsibility=True)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {'api_mode': 'prod', 'changed': True, 'test_documents': 0})
        reset.assert_called_once()
        self.assertEqual(self._mode(), 'prod')
        event = self._events('zatca_production_enabled')
        self.assertEqual(
            (event.res_model, event.res_id, event.fields_written, event.outcome, event.create_uid),
            ('res.company', self.company.id, 'l10n_sa_api_mode', 'sandbox>prod', self.environment_holder),
        )
        self.assertTrue(event.create_date)
        self.assertFalse(self._events('company_written'))
        # Asking again is a no-op: it needs no new acknowledgement and writes no second row.
        again = self._switch('prod')
        self.assertEqual(again.json(), {'api_mode': 'prod', 'changed': False, 'test_documents': 0})
        self.assertEqual(len(self._events('zatca_production_enabled')), 1)
        self.assertEqual(self.api('GET', STATUS).json()['api_mode'], 'prod')

    def test_the_simulation_goes_to_production_too(self):
        self.assertEqual(self._switch('preprod').status_code, 200)
        response = self._switch('prod', acknowledge_responsibility=True)
        self.assertEqual(response.json(), {'api_mode': 'prod', 'changed': True, 'test_documents': 0})
        self.assertEqual(self._events('zatca_production_enabled').mapped('outcome'), ['preprod>prod'])
        self.assertEqual(self._events('company_written').mapped('outcome'), ['sandbox>preprod'])

    def test_production_needs_the_acknowledgement(self):
        for extra in ({}, {'acknowledge_responsibility': False}):
            with self.subTest(extra=extra):
                self.assertRefused(
                    self._switch('prod', **extra), 422, 'zatca_responsibility_not_acknowledged',
                    'acknowledge_responsibility',
                )
        self.assertRefused(self._switch('prod', acknowledge_responsibility='yes'), 422, 'invalid', 'acknowledge_responsibility')
        self.assertEqual(self._mode(), 'sandbox')
        self.assertFalse(self._events('zatca_production_enabled'))

    def test_the_acknowledgement_is_ignored_for_the_test_environments(self):
        self.assertRefused(self._switch('preprod', acknowledge_responsibility=1), 422, 'invalid', 'acknowledge_responsibility')
        self.assertEqual(self._switch('preprod', acknowledge_responsibility=True).status_code, 200)
        self.assertFalse(self._events('zatca_production_enabled'))

    def test_the_environment_only_moves_forward(self):
        self.assertEqual(self._switch('preprod').status_code, 200)
        with patch.object(type(self.sale_journal), '_l10n_sa_reset_certificates', autospec=True) as reset:
            self.assertRefused(self._switch('sandbox'), 422, 'zatca_mode_not_allowed')
        reset.assert_not_called()
        self.assertEqual(self._mode(), 'preprod')
        self.assertEqual(self._events('company_written').mapped('outcome'), ['sandbox>preprod'])

    def test_production_needs_the_company_profile(self):
        self.company.write({'street': False, 'city': False})
        response = self._switch('prod', acknowledge_responsibility=True)
        self.assertRefused(response, 422, 'company_profile_incomplete')
        self.assertEqual(response.json()['details']['missing'], ['street', 'city'])
        self.assertEqual(self._mode(), 'sandbox')
        self.assertFalse(self._events('zatca_production_enabled'))
        # Every move is final, so the simulation asks for it too.
        self.assertRefused(self._switch('preprod'), 422, 'company_profile_incomplete')
        self.assertEqual(self._mode(), 'sandbox')
        self.company.write({'street': 'Olaya St', 'city': 'Riyadh'})
        self.assertEqual(self._switch('preprod').status_code, 200)

    def test_a_waiting_document_holds_the_switch_until_it_is_sent_or_returned_to_draft(self):
        self.onboarded_journal()
        rejected, blocked, retry, pending = (self.sale_invoice() for _index in range(4))
        for invoice, level, error in (
            (rejected, 'error', '<p>BR-KSA-F-06-C01 : The invoice type code is not valid</p>'),
            (blocked, 'error', 'signing failed'),
            (retry, 'warning', 'ZATCA could not be reached'),
        ):
            self.env['account.move'].browse(invoice['id']).edi_document_ids.write({'blocking_level': level, 'error': error})
        response = self._switch('prod', acknowledge_responsibility=True)
        self.assertRefused(response, 422, 'zatca_backlog_pending')
        self.assertEqual(
            response.json()['details'], {'to_send': 1, 'retry': 1, 'rejected': 1, 'blocked': 1, 'in_flight': 0},
        )
        self.assertEqual(self._mode(), 'sandbox')
        # Every document that only waits holds the switch back too: it would be sent to the later environment.
        for invoice in (rejected, blocked, retry):
            self.env['account.move'].browse(invoice['id']).button_draft()
        response = self._switch('preprod')
        self.assertRefused(response, 422, 'zatca_backlog_pending')
        self.assertEqual(
            response.json()['details'], {'to_send': 1, 'retry': 0, 'rejected': 0, 'blocked': 0, 'in_flight': 0},
        )
        self.env['account.move'].browse(pending['id']).button_draft()
        self.assertEqual(self._switch('prod', acknowledge_responsibility=True).status_code, 200)

    def test_a_document_sent_without_an_answer_holds_the_switch_until_it_resolves(self):
        self.onboarded_journal()
        invoice = self.sale_invoice()
        self.zatca.answers['invoices/clearance/single'] = unreachable
        self.assertRefused(self.submit(invoice), 502, 'zatca_unavailable')
        self.assertTrue(self.env['account.move'].browse(invoice['id']).l10n_sa_chain_index)
        response = self._switch('prod', acknowledge_responsibility=True)
        self.assertRefused(response, 422, 'zatca_backlog_pending')
        self.assertEqual(
            response.json()['details'], {'to_send': 0, 'retry': 1, 'rejected': 0, 'blocked': 0, 'in_flight': 1},
        )
        self.assertEqual(self._mode(), 'sandbox')
        self.assertFalse(self._events('zatca_production_enabled'))
        # ZATCA answers: the document leaves the chain and the switch passes, once its accepted document is acknowledged.
        self.login_as('finance_manager')
        self.zatca.answers.clear()
        self.elapse_retry_spacing(invoice)
        self.assertEqual(self.submit(invoice, 'retry').json()['state'], 'accepted')
        self.assertEqual(self._switch(
            'prod', acknowledge_responsibility=True, acknowledge_test_documents=True, test_documents=1,
        ).status_code, 200)

    def test_the_simulation_waits_for_the_stuck_documents_too(self):
        self.onboarded_journal()
        invoice = self.sale_invoice()
        self.zatca.answers['invoices/clearance/single'] = unreachable
        self.assertRefused(self.submit(invoice), 502, 'zatca_unavailable')
        response = self._switch('preprod')
        self.assertRefused(response, 422, 'zatca_backlog_pending')
        self.assertEqual(
            response.json()['details'], {'to_send': 0, 'retry': 1, 'rejected': 0, 'blocked': 0, 'in_flight': 1},
        )
        self.assertEqual(self._mode(), 'sandbox')

    def test_production_never_moves_to_another_environment(self):
        self.onboarded_journal()
        self.assertEqual(self._switch('prod', acknowledge_responsibility=True).status_code, 200)
        events = len(self.env['liwan.finance.audit.event'].search([('company_id', '=', self.company.id)]))
        with patch.object(type(self.sale_journal), '_l10n_sa_reset_certificates', autospec=True) as reset:
            for mode in ('sandbox', 'preprod'):
                with self.subTest(mode=mode):
                    self.assertRefused(self._switch(mode), 422, 'zatca_mode_not_allowed')
        reset.assert_not_called()
        self.assertEqual(self._mode(), 'prod')
        self.assertEqual(len(self.env['liwan.finance.audit.event'].search([('company_id', '=', self.company.id)])), events)

    def test_a_company_outside_saudi_arabia_has_no_environment(self):
        self.company.write({'country_id': self.env.ref('base.us').id, 'account_fiscal_country_id': self.env.ref('base.us').id})
        self.assertRefused(self._switch('prod', acknowledge_responsibility=True), 422, 'zatca_not_applicable')


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceZatcaInProduction(LiwanZatcaCase):
    """A company in production onboards its journals and submits invoices through the production gateway."""

    def setUp(self):
        super().setUp()
        self.force_api_mode('prod')

    def test_a_production_company_onboards_through_the_production_gateway(self):
        result = self.onboard()
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(self.zatca.endpoints(), ONBOARDING_ENDPOINTS)
        self.assertEqual(self.zatca.gateways, {PRODUCTION_URL})
        self.assertNoSecrets(result)
        self.assertEqual(self.api('GET', STATUS).json()['api_mode'], 'prod')

    def test_a_valid_production_certificate_is_never_renewed_early(self):
        self.onboarded_journal()
        calls = len(self.zatca.calls)
        valid_until = self.sale_journal.sudo().l10n_sa_production_csid_validity
        response = self.onboard()
        self.assertRefused(response, 422, 'zatca_certificate_still_valid')
        self.assertEqual(response.json()['details'], {'valid_until': iso(valid_until)})
        self.assertEqual(len(self.zatca.calls), calls)
        self.assertEqual(self.sale_journal.sudo().l10n_sa_production_csid_validity, valid_until)
        # Once it ended, the journal onboards again.
        self.expire_certificate()
        self.assertEqual(self.onboard().status_code, 200)
        self.assertGreater(self.sale_journal.sudo().l10n_sa_production_csid_validity, datetime.datetime.now(datetime.UTC).replace(tzinfo=None))

    def _chain_index(self, invoice):
        move = self.env['account.move'].browse(invoice['id'])
        move.invalidate_recordset(['l10n_sa_chain_index'])
        return move.l10n_sa_chain_index

    def _submission_state(self, invoice):
        return self.api('GET', f'/api/v1/finance/invoices/{invoice["id"]}/zatca').json()['state']

    def _journal_status(self):
        rows = self.api('GET', STATUS).json()['journals']
        return next(row for row in rows if row['journal']['id'] == self.sale_journal.id)

    def test_only_an_ended_certificate_is_offered_for_renewal(self):
        self.onboarded_journal()
        valid = self._journal_status()
        self.assertEqual((valid['onboarded'], valid['renewable'], valid['expiry_warning_days']), (True, False, None))
        self.expire_certificate()
        ended = self._journal_status()
        self.assertEqual((ended['onboarded'], ended['renewable'], ended['expiry_warning_days']), (True, True, 0))
        self.assertEqual(self.onboard().status_code, 200)
        self.assertFalse(self._journal_status()['renewable'])

    def test_a_certificate_zatca_refused_is_replaced_and_the_document_is_sent_again(self):
        self.onboarded_journal()
        invoice = self.sale_invoice()
        self.zatca.answers['invoices/clearance/single'] = lambda _body: reply(401, None, text='RAW-ZATCA-401-BODY')
        self.assertRefused(self.submit(invoice), 422, 'zatca_unauthorized')
        # Stock keeps the chain index of an answer it cannot read, which would hold the journal back.
        self.assertTrue(self._chain_index(invoice))
        self.assertEqual(self._submission_state(invoice), 'unauthorized')
        refused = self._journal_status()
        self.assertEqual((refused['renewable'], refused['expiry_warning_days']), (True, None))
        # The certificate is still valid by its dates, but ZATCA refuses it: the journal is onboarded again.
        before = self.sale_journal.sudo().l10n_sa_production_csid_json
        self.assertEqual(self.onboard().status_code, 200)
        self.assertNotEqual(self.sale_journal.sudo().l10n_sa_production_csid_json, before)
        self.assertFalse(self._chain_index(invoice))
        self.assertFalse(self._journal_status()['renewable'])
        self.assertEqual(self._submission_state(invoice), 'pending')
        self.zatca.answers.clear()
        self.elapse_retry_spacing(invoice)
        self.assertEqual(self.submit(invoice).json()['state'], 'accepted')
        self.assertTrue(self._chain_index(invoice))
        self.assertEqual(self.zatca.gateways, {PRODUCTION_URL})

    def test_every_refused_document_of_the_journal_is_released_by_the_onboarding(self):
        self.onboarded_journal()
        first, second = self.sale_invoice(), self.sale_invoice()
        self.zatca.answers['invoices/clearance/single'] = lambda _body: reply(401, None, text='RAW-ZATCA-401-BODY')
        self.assertRefused(self.submit(first), 422, 'zatca_unauthorized')
        # Stock blocks a document behind one that holds a chain index, so the second refusal is staged by letting it
        # go first: the first document gives its index up for that send and takes the next one back afterwards.
        moves = self.env['account.move'].sudo()
        moves.browse(first['id']).l10n_sa_chain_index = False
        self.assertRefused(self.submit(second), 422, 'zatca_unauthorized')
        moves.browse(first['id']).l10n_sa_chain_index = self._chain_index(second) + 1
        self.assertEqual({self._submission_state(first), self._submission_state(second)}, {'unauthorized'})
        self.assertTrue(self._journal_status()['renewable'])
        self.assertEqual(self.onboard().status_code, 200)
        for invoice in (first, second):
            self.assertFalse(self._chain_index(invoice))
            self.assertEqual(self._submission_state(invoice), 'pending')
        # No refused document is left, so the fresh certificate is not offered for renewal again.
        self.assertFalse(self._journal_status()['renewable'])
        self.assertRefused(self.onboard(), 422, 'zatca_certificate_still_valid')
        self.zatca.answers.clear()
        for invoice in (first, second):
            self.elapse_retry_spacing(invoice)
            self.assertEqual(self.submit(invoice).json()['state'], 'accepted')
        self.assertEqual(self.zatca.gateways, {PRODUCTION_URL})

    def test_a_failed_onboarding_keeps_the_chain_index_of_a_refused_document(self):
        self.onboarded_journal()
        invoice = self.sale_invoice()
        self.zatca.answers['invoices/clearance/single'] = lambda _body: reply(401, None, text='RAW-ZATCA-401-BODY')
        self.assertRefused(self.submit(invoice), 422, 'zatca_unauthorized')
        index = self._chain_index(invoice)
        self.assertTrue(index)
        self.zatca.answers['compliance'] = answer(400, {'errors': [{'code': 'Invalid-OTP', 'message': 'Invalid OTP'}]})
        self.assertRefused(self.onboard(), 422, 'zatca_rejected')
        self.assertEqual(self._chain_index(invoice), index)

    def test_a_timed_out_document_still_holds_the_onboarding_of_a_valid_certificate(self):
        self.onboarded_journal()
        invoice = self.sale_invoice()
        self.zatca.answers['invoices/clearance/single'] = unreachable
        self.assertRefused(self.submit(invoice), 502, 'zatca_unavailable')
        self.assertFalse(self._journal_status()['renewable'])
        self.assertRefused(self.onboard(), 422, 'zatca_certificate_still_valid')

    def test_a_production_company_submits_through_the_production_gateway(self):
        self.onboarded_journal()
        invoice = self.sale_invoice()
        response = self.submit(invoice)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['state'], 'accepted')
        self.assertIn('invoices/clearance/single', self.zatca.endpoints())
        self.assertEqual(self.zatca.gateways, {PRODUCTION_URL})
        detail = self.api('GET', f'/api/v1/finance/invoices/{invoice["id"]}').json()
        self.assertFalse({'zatca_submit', 'zatca_retry'} & {item['action'] for item in detail['blocked_actions']})

    def test_a_rejected_document_is_retried_in_production(self):
        self.onboarded_journal()
        invoice = self.sale_invoice()
        self.zatca.answers['invoices/clearance/single'] = answer(
            400, {'validationResults': results('ERROR', errors=[ERROR])},
        )
        self.assertRefused(self.submit(invoice), 422, 'zatca_rejected')
        self.zatca.answers.clear()
        self.elapse_retry_spacing(invoice)
        self.assertEqual(self.submit(invoice, 'retry').json()['state'], 'accepted')

    def test_the_stock_cron_delegates_a_production_company(self):
        self.onboarded_journal()
        invoice = self.sale_invoice()
        with self.zatca.patched():
            self.env['account.edi.document']._cron_process_documents_web_services(job_count=20)
        document = zatca_document(self.env['account.move'].browse(invoice['id']))
        self.assertEqual(document.state, 'sent')
        self.assertEqual(self.zatca.gateways, {PRODUCTION_URL})


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceZatcaCertificateExpiryAlerts(LiwanZatcaCase):
    """The daily bell row that warns the ZATCA managers before a production certificate ends."""

    KIND = 'finance.zatca_certificate_expiring'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = cls.user_with('zatca_expiry_manager', ['finance.invoices.read', 'finance.zatca.read', 'finance.zatca.manage'])
        cls.submitter_only = cls.user_with('zatca_expiry_submitter', ['finance.invoices.read', 'finance.zatca.read', 'finance.zatca.submit'])

    def setUp(self):
        super().setUp()
        self.started = datetime.datetime.now(datetime.UTC)
        self.zatca.validity_days = 40

    def _production_onboarding(self, journal=None):
        self.force_api_mode('prod')
        result = self.onboard(journal)
        self.assertEqual(result.status_code, 200, result.text)

    def _run(self, days_later):
        """Run the cron as the clock stands ``days_later`` days after the certificate was issued."""
        with freeze_time(self.started + datetime.timedelta(days=days_later)):
            self.env['liwan.finance.zatca.expiry']._liwan_run_expiry_alerts()

    def _bell(self, user, password=PASSWORD):
        self.authenticate(user.login, password)
        response = self.api('GET', '/api/v1/notifications')
        self.assertEqual(response.status_code, 200, response.text)
        return [item for item in response.json()['items'] if item['kind'] == self.KIND]

    def test_each_threshold_speaks_once_per_certificate(self):
        self._production_onboarding()
        self._run(9)  # 31 days left: not yet
        self.assertEqual(self._bell(self.manager), [])
        # 30 days, 7 days, 1 day and the end; every day after one of them repeats nothing.
        for days_later in (11, 12, 33.5, 34.5, 39.5, 40.5, 50):
            self._run(days_later)
            self._run(days_later)
        rows = self._bell(self.manager)
        self.assertEqual(len(rows), 4)
        self.assertEqual({row['journal_id'] for row in rows}, {self.sale_journal.id})
        self.assertEqual({row['title'] for row in rows}, {self.sale_journal.name})
        bodies = ' '.join(row['body'] for row in rows)
        self.assertEqual(bodies.count('expires on'), 3)
        self.assertEqual(bodies.count('early renewal is not available'), 3)
        self.assertEqual(bodies.count('FATOORA portal'), 4)
        self.assertIn('has expired', bodies)

    def test_only_the_managers_of_the_company_are_told(self):
        self._production_onboarding()
        self._run(15)
        self.assertEqual(len(self._bell(self.manager)), 1)
        self.assertEqual(self._bell(self.submitter_only), [])
        self.assertEqual(self._bell(self.reader), [])

    def test_a_renewed_certificate_warns_again(self):
        self._production_onboarding()
        self._run(15)
        self.assertEqual(len(self._bell(self.manager)), 1)
        # No early renewal: the certificate ends, then the journal onboards again with a shorter certificate.
        self.expire_certificate()
        self.zatca.validity_days = 20
        self.assertEqual(self.onboard().status_code, 200)
        self._run(1)
        self.assertEqual(len(self._bell(self.manager)), 2)

    def test_a_company_outside_production_is_not_warned(self):
        self.assertEqual(self.onboard().status_code, 200)
        self._run(15)
        self.assertEqual(self._bell(self.manager), [])

    def test_a_journal_that_was_never_onboarded_is_not_warned(self):
        self.force_api_mode('prod')
        self._run(15)
        self.assertEqual(self._bell(self.manager), [])

    def test_a_far_certificate_is_not_warned(self):
        self.zatca.validity_days = 300
        self._production_onboarding()
        self._run(15)
        self.assertEqual(self._bell(self.manager), [])

    def test_a_row_is_hidden_without_the_zatca_read_capability(self):
        self._production_onboarding()
        self._run(15)
        self.assertEqual(self._bell(self.env['res.users'].search([('login', '=', OUTSIDER_LOGIN)]), OUTSIDER_PASSWORD), [])
