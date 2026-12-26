# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A ZATCA document is only ever sent to the environment it was created in.

The sandbox and the simulation accept documents that ZATCA never receives as real invoices. After a forward switch they
stay accepted and are marked as test documents: counted, acknowledged by the user at the switch, and never sent to the
later environment. A document that still waits holds the switch back, so every document at the switch is an accepted one.
"""
import datetime
import importlib.util
from pathlib import Path

from odoo.exceptions import UserError
from odoo.tests import tagged

from .zatca_common import PRODUCTION_URL, LiwanZatcaCase, unreachable
from odoo.addons.liwan_finance.serializers.zatca import zatca_document

MODE = '/api/v1/finance/zatca/mode'
STATUS = '/api/v1/finance/zatca/status'
INVOICES = '/api/v1/finance/invoices'
CLEARANCE = 'invoices/clearance/single'
CONFIRMATIONS = {'preprod': 'SIMULATION', 'prod': 'PRODUCTION'}
MIGRATION = Path(__file__).parents[1] / 'migrations' / '19.0.1.13.0' / 'post-zatca-document-environment.py'
PREVIOUS_VERSION = '19.0.1.12.0'
ACKNOWLEDGED = 'zatca_test_documents_acknowledged'


class ZatcaEnvironmentCase(LiwanZatcaCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.environment_holder = cls.user_with(
            'zatca_test_documents_holder', ['finance.invoices.read', 'finance.zatca.read', 'finance.zatca.environment'],
        )
        cls.zatca_format = cls.env.ref('l10n_sa_edi.edi_sa_zatca')

    def _document(self, invoice):
        return zatca_document(self.env['account.move'].browse(invoice['id']))

    def _accepted(self, count=1):
        """``count`` invoices that the current environment accepted."""
        self.login_as('finance_manager')
        invoices = [self.sale_invoice() for _index in range(count)]
        for invoice in invoices:
            self.assertEqual(self.submit(invoice).json()['state'], 'accepted')
        return invoices

    def _switch(self, mode, **extra):
        """As the environment holder; the setup (onboarding, invoices) runs as the default finance manager."""
        self.login_as(self.environment_holder.login)
        return self.api('POST', MODE, json={'mode': mode, 'confirmation': CONFIRMATIONS[mode], **extra})

    def _status(self):
        self.login_as(self.environment_holder.login)
        return self.api('GET', STATUS).json()

    def _mode(self):
        self.company.invalidate_recordset(['l10n_sa_api_mode'])
        return self.company.l10n_sa_api_mode

    def _events(self, action):
        return self.env['liwan.finance.audit.event'].search([('company_id', '=', self.company.id), ('action', '=', action)])

    def _draft_invoice(self):
        self.login_as('finance_manager')
        return self.env['account.move'].browse(self.create_invoice()['id'])

    def _document_for(self, move, state='sent'):
        """A ZATCA document of ``move`` as stock would create it in the company's environment now."""
        return self.env['account.edi.document'].create({'move_id': move.id, 'edi_format_id': self.zatca_format.id, 'state': state})


@tagged('post_install', '-at_install', 'liwan')
class TestZatcaDocumentEnvironment(ZatcaEnvironmentCase):

    def test_a_document_is_stamped_with_the_environment_its_company_is_in_when_it_is_created(self):
        self.onboarded_journal()
        sandbox = self.sale_invoice()
        self.assertEqual(self._document(sandbox).liwan_zatca_environment, 'sandbox')
        self.assertEqual(self.submit(sandbox).json()['state'], 'accepted')
        self.assertEqual(self._document(sandbox).liwan_zatca_environment, 'sandbox')
        self.force_api_mode('preprod')
        self.assertEqual(self._document_for(self._draft_invoice()).liwan_zatca_environment, 'preprod')
        self.force_api_mode('prod')
        self.assertEqual(self._document_for(self._draft_invoice()).liwan_zatca_environment, 'prod')
        # The stamp is set once: a later switch does not move it, and a copy does not carry it.
        self.assertEqual(self._document(sandbox).liwan_zatca_environment, 'sandbox')
        self.assertFalse(self._document(sandbox).copy_data()[0].get('liwan_zatca_environment'))

    def test_a_document_of_another_environment_is_never_ready_to_be_mailed(self):
        self.onboarded_journal()
        invoice, bill = self.sale_invoice(), self.posted_invoice(self.bill_body())
        move, bill = self.env['account.move'].browse([invoice['id'], bill['id']])
        self.assertFalse(move._is_ready_to_be_sent())  # stock's own answer: the document waits
        self.assertEqual(self.submit(invoice).json()['state'], 'accepted')
        self.assertTrue(move._is_ready_to_be_sent())
        for mode in ('preprod', 'prod'):
            self.force_api_mode(mode)
            self.assertFalse(move._is_ready_to_be_sent())
            self.assertTrue(bill._is_ready_to_be_sent())  # no ZATCA document

    def test_the_submission_and_the_invoice_rows_show_the_environment(self):
        self.onboarded_journal()
        invoice = self.sale_invoice()
        bill = self.posted_invoice(self.bill_body())
        self.assertEqual(self.api('GET', f'{INVOICES}/{invoice["id"]}/zatca').json()['environment'], 'sandbox')
        detail = self.api('GET', f'{INVOICES}/{invoice["id"]}').json()
        self.assertEqual((detail['zatca_environment'], detail['zatca']['submission']['environment']), ('sandbox', 'sandbox'))
        rows = {row['id']: row for row in self.api('GET', INVOICES).json()['items']}
        self.assertEqual((rows[invoice['id']]['zatca_environment'], rows[bill['id']]['zatca_environment']), ('sandbox', None))
        draft = self._draft_invoice()
        self.assertIsNone(self.api('GET', f'{INVOICES}/{draft.id}/zatca').json()['environment'])

    def test_a_document_of_an_earlier_environment_is_never_sent(self):
        self.onboarded_journal()
        by_hand, by_cron, unmarked = (self.sale_invoice() for _index in range(3))
        self._document(unmarked).write({'liwan_zatca_environment': False})
        self.force_api_mode('prod')
        # The manual send and its retry stop at the one place every send passes.
        for action in ('submit', 'retry'):
            with self.subTest(action=action):
                response = self.submit(by_hand, action)
                self.assertRefused(response, 422, 'zatca_local_error')
                self.assertIn('another ZATCA environment', response.json()['details']['submission']['errors'][0]['message'])
                self.elapse_retry_spacing(by_hand)
        # One job per run: stock commits between several jobs, which a test cursor refuses.
        for _job in range(3):
            with self.zatca.patched():
                self.env['account.edi.document']._cron_process_documents_web_services(job_count=1)
        self.assertNotIn(CLEARANCE, self.zatca.endpoints())
        for invoice in (by_hand, by_cron, unmarked):
            move = self.env['account.move'].browse(invoice['id'])
            move.invalidate_recordset(['l10n_sa_chain_index'])
            document = zatca_document(move)
            # Stock marks a job without a callback as sent without sending it: the callback stays and answers an error.
            self.assertEqual((document.state, document.blocking_level), ('to_send', 'error'), invoice)
            self.assertFalse(move.l10n_sa_chain_index, 'a chain index was taken by a document that is never sent')
        # The unmarked document is refused too (fails closed), and a document of the current environment is sent.
        self.assertRefused(self.submit(unmarked, 'retry'), 422, 'zatca_local_error')
        self.login_as('finance_manager')
        self.zatca.gateways.clear()
        current = self.sale_invoice()
        self.assertEqual(self._document(current).liwan_zatca_environment, 'prod')
        self.assertEqual(self.submit(current).json()['environment'], 'prod')
        self.assertEqual(self.zatca.endpoints().count(CLEARANCE), 1)
        self.assertEqual(self.zatca.gateways, {PRODUCTION_URL})


@tagged('post_install', '-at_install', 'liwan')
class TestZatcaTestDocumentsSwitch(ZatcaEnvironmentCase):

    def test_the_status_counts_the_accepted_documents_of_a_test_environment_only(self):
        self.onboarded_journal()
        self.assertEqual(self._status()['test_documents'], 0)
        self._accepted(2)
        self.login_as('finance_manager')
        waiting = self.sale_invoice()
        # A waiting document is not accepted, a document of another company is not this company's.
        self._document_for(self.other_invoice)
        self.assertEqual(self._status()['test_documents'], 2)
        self.env['account.move'].browse(waiting['id']).button_draft()
        self.assertEqual(self._status()['test_documents'], 2)
        # A document accepted in production is a real one.
        self._document_for(self._draft_invoice()).write({'liwan_zatca_environment': 'prod'})
        self.assertEqual(self._status()['test_documents'], 2)

    def test_the_switch_needs_the_count_to_be_acknowledged_and_audits_it(self):
        self.onboarded_journal()
        self._accepted(2)
        refusals = (
            {},
            {'acknowledge_test_documents': False, 'test_documents': 2},
            {'acknowledge_test_documents': True},
            {'acknowledge_test_documents': True, 'test_documents': 1},
            {'acknowledge_test_documents': True, 'test_documents': 3},
            {'test_documents': 2},
        )
        for extra in refusals:
            with self.subTest(extra=extra):
                response = self._switch('preprod', **extra)
                self.assertRefused(response, 422, 'zatca_test_documents_not_acknowledged', 'acknowledge_test_documents')
                self.assertEqual(response.json()['details'], {'test_documents': 2})
        self.assertEqual(self._mode(), 'sandbox')
        self.assertFalse(self._events(ACKNOWLEDGED))
        self.assertFalse(self._events('company_written'))
        response = self._switch('preprod', acknowledge_test_documents=True, test_documents=2)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {'api_mode': 'preprod', 'changed': True, 'test_documents': 2})
        self.assertEqual(self._mode(), 'preprod')
        event = self._events(ACKNOWLEDGED)
        self.assertEqual(
            (event.res_model, event.res_id, event.fields_written, event.outcome, event.create_uid),
            ('res.company', self.company.id, False, '2', self.environment_holder),
        )
        self.assertEqual(self._events('company_written').mapped('outcome'), ['sandbox>preprod'])

    def test_the_test_documents_are_asked_for_before_the_responsibility(self):
        self.onboarded_journal()
        self._accepted()
        response = self._switch('prod', acknowledge_responsibility=True)
        self.assertRefused(response, 422, 'zatca_test_documents_not_acknowledged', 'acknowledge_test_documents')
        response = self._switch('prod', acknowledge_test_documents=True, test_documents=1)
        self.assertRefused(response, 422, 'zatca_responsibility_not_acknowledged', 'acknowledge_responsibility')
        self.assertEqual(self._mode(), 'sandbox')
        response = self._switch('prod', acknowledge_responsibility=True, acknowledge_test_documents=True, test_documents=1)
        self.assertEqual(response.json(), {'api_mode': 'prod', 'changed': True, 'test_documents': 1})
        self.assertEqual(self._events('zatca_production_enabled').mapped('outcome'), ['sandbox>prod'])
        self.assertEqual(self._events(ACKNOWLEDGED).mapped('outcome'), ['1'])

    def test_without_a_test_document_nothing_is_asked_or_audited(self):
        self.onboarded_journal()
        response = self._switch('preprod')
        self.assertEqual(response.json(), {'api_mode': 'preprod', 'changed': True, 'test_documents': 0})
        self.assertFalse(self._events(ACKNOWLEDGED))
        # An acknowledgement nobody needed is harmless and is not recorded either.
        response = self._switch('prod', acknowledge_responsibility=True, acknowledge_test_documents=True, test_documents=0)
        self.assertEqual(response.json(), {'api_mode': 'prod', 'changed': True, 'test_documents': 0})
        self.assertFalse(self._events(ACKNOWLEDGED))

    def test_every_step_asks_and_the_count_covers_every_test_environment(self):
        self.onboarded_journal()
        self._accepted()
        self.assertEqual(self._switch('preprod', acknowledge_test_documents=True, test_documents=1).status_code, 200)
        # A document the simulation accepted joins the sandbox one.
        self._document_for(self._draft_invoice())
        self.env.invalidate_all()
        self.assertEqual(self._status()['test_documents'], 2)
        response = self._switch('prod', acknowledge_responsibility=True, acknowledge_test_documents=True, test_documents=1)
        self.assertRefused(response, 422, 'zatca_test_documents_not_acknowledged', 'acknowledge_test_documents')
        self.assertEqual(response.json()['details'], {'test_documents': 2})
        response = self._switch('prod', acknowledge_responsibility=True, acknowledge_test_documents=True, test_documents=2)
        self.assertEqual(response.json(), {'api_mode': 'prod', 'changed': True, 'test_documents': 2})
        self.assertEqual(sorted(self._events(ACKNOWLEDGED).mapped('outcome')), ['1', '2'])
        # Asking for the environment the company is in changes nothing and still reports the figure.
        again = self._switch('prod')
        self.assertEqual(again.json(), {'api_mode': 'prod', 'changed': False, 'test_documents': 2})
        self.assertEqual(len(self._events(ACKNOWLEDGED)), 2)

    def test_a_malformed_acknowledgement_is_refused_before_anything_changes(self):
        self.onboarded_journal()
        self._accepted()
        cases = (
            ({'acknowledge_test_documents': 'yes'}, 'acknowledge_test_documents'),
            ({'acknowledge_test_documents': 1}, 'acknowledge_test_documents'),
            ({'acknowledge_test_documents': True, 'test_documents': -1}, 'test_documents'),
            ({'acknowledge_test_documents': True, 'test_documents': True}, 'test_documents'),
            ({'acknowledge_test_documents': True, 'test_documents': '1'}, 'test_documents'),
            ({'acknowledge_test_documents': True, 'test_documents': 1.5}, 'test_documents'),
        )
        for extra, field in cases:
            with self.subTest(extra=extra):
                self.assertRefused(self._switch('preprod', **extra), 422, 'invalid', field)
        self.assertEqual(self._mode(), 'sandbox')

    def test_a_document_that_waits_holds_the_switch_whatever_its_state(self):
        self.onboarded_journal()
        self._accepted()
        waiting = self.sale_invoice()
        response = self._switch('preprod', acknowledge_test_documents=True, test_documents=1)
        self.assertRefused(response, 422, 'zatca_backlog_pending')
        self.assertEqual(
            response.json()['details'], {'to_send': 1, 'retry': 0, 'rejected': 0, 'blocked': 0, 'in_flight': 0},
        )
        self.assertEqual(self._mode(), 'sandbox')
        self.assertFalse(self._events(ACKNOWLEDGED))
        # Returned to draft, the invoice is posted again after the switch, in the new environment.
        self.env['account.move'].browse(waiting['id']).button_draft()
        self.assertEqual(self._switch('preprod', acknowledge_test_documents=True, test_documents=1).status_code, 200)


@tagged('post_install', '-at_install', 'liwan')
class TestZatcaDocumentEnvironmentMigration(ZatcaEnvironmentCase):
    """19.0.1.13.0 stamps the documents that predate the marker with the environment in force when they were created."""

    FIRST_SWITCH = datetime.datetime(2026, 2, 1)
    SECOND_SWITCH = datetime.datetime(2026, 3, 1)

    def _migrate(self):
        spec = importlib.util.spec_from_file_location('post_zatca_document_environment', MIGRATION)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        self.env.flush_all()
        migration.migrate(self.env.cr, PREVIOUS_VERSION)
        self.env.invalidate_all()

    def _old_document(self, created):
        """A document as an earlier version left it: no stamp, created at ``created``."""
        document = self._document_for(self._draft_invoice())
        self.env.flush_all()
        self.env.cr.execute(
            'UPDATE account_edi_document SET liwan_zatca_environment = NULL, create_date = %s WHERE id = %s', (created, document.id),
        )
        self.env.invalidate_all()
        return document

    def _switch_row(self, outcome, created):
        row = self.env['liwan.finance.audit.event']._liwan_log(
            'zatca_production_enabled' if outcome.endswith('>prod') else 'company_written', self.company,
            fields_written=['l10n_sa_api_mode'], outcome=outcome, company=self.company,
        )
        self.env.flush_all()
        self.env.cr.execute('UPDATE liwan_finance_audit_event SET create_date = %s WHERE id = %s', (created, row.id))
        self.env.invalidate_all()

    def _environments(self, documents):
        return [document.liwan_zatca_environment for document in documents]

    def test_each_document_takes_the_environment_in_force_when_it_was_created(self):
        day = datetime.timedelta(days=1)
        documents = [
            self._old_document(created) for created in (
                self.FIRST_SWITCH - day, self.FIRST_SWITCH, self.SECOND_SWITCH - day, self.SECOND_SWITCH + day,
            )
        ]
        self._switch_row('sandbox>preprod', self.FIRST_SWITCH)
        self._switch_row('preprod>prod', self.SECOND_SWITCH)
        self.force_api_mode('prod')
        self._migrate()
        self.assertEqual(self._environments(documents), ['sandbox', 'preprod', 'preprod', 'prod'])

    def test_a_sandbox_company_that_went_straight_to_production_has_two_environments(self):
        before, after = (self._old_document(created) for created in (
            self.FIRST_SWITCH - datetime.timedelta(days=1), self.FIRST_SWITCH + datetime.timedelta(days=1),
        ))
        self._switch_row('sandbox>prod', self.FIRST_SWITCH)
        self.force_api_mode('prod')
        self._migrate()
        self.assertEqual(self._environments([before, after]), ['sandbox', 'prod'])

    def test_a_company_still_in_the_sandbox_gets_the_sandbox_and_a_second_run_changes_nothing(self):
        old, stamped = self._old_document(self.FIRST_SWITCH), self._document_for(self._draft_invoice())
        stamped.write({'liwan_zatca_environment': 'prod'})
        self._migrate()
        self.assertEqual(self._environments([old, stamped]), ['sandbox', 'prod'])
        old.write({'liwan_zatca_environment': 'preprod'})
        self._migrate()
        self.assertEqual(self._environments([old, stamped]), ['preprod', 'prod'])

    def test_a_fresh_install_has_nothing_to_stamp(self):
        old = self._old_document(self.FIRST_SWITCH)
        spec = importlib.util.spec_from_file_location('post_zatca_document_environment', MIGRATION)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        migration.migrate(self.env.cr, False)
        self.env.invalidate_all()
        self.assertFalse(old.liwan_zatca_environment)

    def test_a_company_whose_trail_does_not_explain_its_mode_stops_the_upgrade_and_is_named(self):
        old = self._old_document(self.FIRST_SWITCH)
        self.force_api_mode('prod')
        for trail in ((), (('sandbox>preprod', self.FIRST_SWITCH),), (('sandbox>preprod', self.FIRST_SWITCH), ('sandbox>prod', self.SECOND_SWITCH))):
            with self.subTest(trail=trail), self.env.cr.savepoint():
                for outcome, created in trail:
                    self._switch_row(outcome, created)
                with self.assertRaisesRegex(UserError, rf'{self.company.display_name} \(id {self.company.id}\)'):
                    self._migrate()
                self.assertFalse(old.liwan_zatca_environment)


@tagged('post_install', '-at_install', 'liwan')
class TestZatcaPostAfterSwitch(ZatcaEnvironmentCase):
    """An invoice that ZATCA never accepted follows the company's environment when it is posted again."""

    def _route(self, invoice, action):
        return self.api('POST', f'{INVOICES}/{invoice["id"]}/{action}', json={})

    def test_an_invoice_never_accepted_that_is_posted_again_after_the_switch_is_a_production_document(self):
        self.onboarded_journal()
        self.login_as('finance_manager')
        invoice = self.sale_invoice()
        document = self._document(invoice)
        self.assertEqual((document.state, document.liwan_zatca_environment), ('to_send', 'sandbox'))
        # Stock cancels a posted invoice through ``button_draft``, which deletes the document that waits: nothing of the
        # sandbox survives to be reused, so the stamp cannot go stale.
        self.assertEqual(self._route(invoice, 'cancel').status_code, 200)
        self.assertFalse(document.exists())
        self.assertEqual(self._status()['test_documents'], 0)
        self.force_api_mode('prod')
        self.login_as('finance_manager')
        self.assertEqual(self._route(invoice, 'reset-to-draft').status_code, 200)
        self.assertEqual(self._route(invoice, 'post').status_code, 200)
        self.assertEqual(self._document(invoice).liwan_zatca_environment, 'prod')
        # It is sent to production and is a real invoice, not a test one.
        self.zatca.gateways.clear()
        self.assertEqual(self.submit(invoice).json()['environment'], 'prod')
        self.assertEqual(self.zatca.gateways, {PRODUCTION_URL})
        self.assertEqual(self._status()['test_documents'], 0)
        self.assertEqual(self.api('GET', f'{INVOICES}/{invoice["id"]}').json()['zatca_environment'], 'prod')

    def test_a_cancelled_unsent_invoice_does_not_hold_the_switch_or_enter_its_count(self):
        self.onboarded_journal()
        self.login_as('finance_manager')
        cancelled = self.sale_invoice()
        self.assertEqual(self._route(cancelled, 'cancel').status_code, 200)
        response = self._switch('preprod')
        self.assertEqual(response.json(), {'api_mode': 'preprod', 'changed': True, 'test_documents': 0})
        self.assertFalse(self._events(ACKNOWLEDGED))

    def test_a_document_stamped_before_the_switch_says_to_post_the_invoice_again_and_that_works(self):
        self.onboarded_journal()
        self.login_as('finance_manager')
        invoice = self.sale_invoice()
        self.force_api_mode('prod')
        refused = self.submit(invoice)
        self.assertRefused(refused, 422, 'zatca_local_error')
        message = refused.json()['details']['submission']['errors'][0]['message']
        self.assertIn('Reset the invoice to draft and post it again', message)
        # Doing what it says: the new document takes the environment of the company and is sent to it.
        self.assertEqual(self._route(invoice, 'reset-to-draft').status_code, 200)
        self.assertEqual(self._route(invoice, 'post').status_code, 200)
        self.assertEqual(self._document(invoice).liwan_zatca_environment, 'prod')
        self.assertEqual(self.submit(invoice).json()['state'], 'accepted')

    def test_a_document_that_may_have_reached_zatca_is_not_told_to_be_posted_again(self):
        self.onboarded_journal()
        invoice = self.sale_invoice()
        self.zatca.answers['invoices/clearance/single'] = unreachable
        self.assertRefused(self.submit(invoice), 502, 'zatca_unavailable')
        self.force_api_mode('prod')
        self.elapse_retry_spacing(invoice)
        refused = self.submit(invoice, 'retry')
        self.assertRefused(refused, 422, 'zatca_local_error')
        message = refused.json()['details']['submission']['errors'][0]['message']
        self.assertIn('another ZATCA environment', message)
        self.assertNotIn('Reset the invoice', message)


@tagged('post_install', '-at_install', 'liwan')
class TestZatcaTestInvoiceNotes(ZatcaEnvironmentCase):
    """No credit or debit note of an invoice that only a test environment received: ZATCA would get a note of an unknown invoice."""

    NOTES = ('credit-note', 'debit-note')

    def _actions(self, invoice):
        body = self.api('GET', f'{INVOICES}/{invoice["id"]}').json()
        return set(body['allowed_actions']) | {item['action'] for item in body['blocked_actions']}

    def _moves(self):
        return self.env['account.move'].search_count([('company_id', '=', self.company.id)])

    def test_an_invoice_of_an_earlier_environment_offers_and_creates_no_note(self):
        self.onboarded_journal()
        invoice = self._accepted()[0]
        self.assertTrue({'credit_note', 'debit_note'} <= self._actions(invoice))
        self.force_api_mode('prod')
        self.login_as('finance_manager')
        self.assertFalse({'credit_note', 'debit_note'} & self._actions(invoice))
        before = self._moves()
        for note in self.NOTES:
            with self.subTest(note=note):
                self.assertRefused(self.api('POST', f'{INVOICES}/{invoice["id"]}/{note}', json={}), 422, 'zatca_test_document')
        self.assertEqual(self._moves(), before)

    def test_an_invoice_of_the_current_environment_keeps_both_notes(self):
        self.onboarded_journal()
        self.force_api_mode('prod')
        self.login_as('finance_manager')
        invoice = self.sale_invoice()
        self.assertTrue({'credit_note', 'debit_note'} <= self._actions(invoice))
        for note in self.NOTES:
            with self.subTest(note=note):
                self.assertEqual(self.api('POST', f'{INVOICES}/{invoice["id"]}/{note}', json={}).status_code, 201)
