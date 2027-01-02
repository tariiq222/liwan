# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A link to a ZATCA test environment is no link, unless the operator of the installation allows test documents."""
from unittest.mock import patch

from odoo import Command, fields
from odoo.tests import tagged

from .common import zatca_test_documents
from .test_finance_zatca import secret_keys
from .test_finance_zatca_flow import ONBOARDING_ENDPOINTS
from .write_common import INVOICES
from .zatca_common import PRODUCTION_URL, LiwanZatcaCase, reply, unreachable
from odoo.addons.liwan_finance.models.posting_gate import PARENT_JOURNAL
from odoo.addons.liwan_finance.models.zatca_runtime import test_documents_allowed
from odoo.addons.liwan_finance.serializers.zatca import zatca_document

STATUS = '/api/v1/finance/zatca/status'
SETUP = '/api/v1/finance/setup'
SETTINGS = '/api/v1/finance/settings'
MODE = '/api/v1/finance/zatca/mode'
CLEARANCE = 'invoices/clearance/single'
ISSUED = 'zatca_test_document_issued'


@tagged('post_install', '-at_install', 'liwan')
class TestZatcaTestLink(LiwanZatcaCase):

    def _forbid_test_documents(self):
        """The rest of the test runs as on a production installation: the operator set nothing."""
        self.enterContext(zatca_test_documents(''))

    def _get(self, path):
        result = self.api('GET', path)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(secret_keys(result.json()), set())
        return result.json()

    def _issued(self):
        return self.env['liwan.finance.audit.event'].search([('company_id', '=', self.company.id), ('action', '=', ISSUED)])

    def _draft(self):
        return self.create_invoice(self.invoice_body(partner_id=self.b2b_buyer.id, invoice_date=self.today()))

    def assertTestLinkRefused(self, result):  # noqa: N802
        self.assertRefused(result, 422, 'zatca_not_onboarded')
        self.assertEqual(result.json()['details']['reason'], 'test_link')

    def test_only_the_exact_value_allows_test_documents(self):
        for value, allowed in (('1', True), ('', False), ('0', False), ('true', False), ('yes', False), (' 1', False), ('11', False)):
            with self.subTest(value=value), zatca_test_documents(value):
                self.assertIs(test_documents_allowed(), allowed)

    def test_canary_stock_counts_a_test_link_as_ready(self):
        """Fails once stock tells a test link from a production one: then remove ``_check_move_configuration`` from
        ``account.edi.format`` (docs/odoo-update-assessment.md, section 9, entry 12)."""
        self.onboarded_journal()
        self._forbid_test_documents()
        self.assertEqual(self.company.l10n_sa_api_mode, 'sandbox')
        self.assertTrue(self.sale_journal._l10n_sa_ready_to_submit_einvoices())
        # A real boolean, never the certificate secret that the stock helper answers with.
        self.assertIs(self.sale_journal._liwan_zatca_linked(), False)
        self.assertIs(self.sale_journal._liwan_zatca_test_link(), True)

    def test_a_sandbox_journal_is_certified_but_not_linked_and_its_invoices_do_not_post(self):
        self._forbid_test_documents()
        onboarded = self.onboard()
        self.assertEqual(onboarded.status_code, 200, onboarded.text)
        self.assertEqual((onboarded.json()['state'], onboarded.json()['onboarded']), ('test_link', False))
        status = self._get(STATUS)
        self.assertEqual((status['onboarded'], status['test_documents_allowed']), (False, False))
        self.assertEqual([(row['state'], row['onboarded'], row['renewable']) for row in status['journals']], [('test_link', False, False)])
        setup = self._get(SETUP)
        self.assertEqual((setup['blockers'], setup['warnings'], setup['ready']), (['zatca_test_environment'], [], False))
        self.assertEqual(
            self.env['liwan.integration.registry']._liwan_external_status('zatca', self.company)['state'], 'not_configured',
        )

        draft = self._draft()
        detail = self._get(f'{INVOICES}/{draft["id"]}')
        self.assertIn({'action': 'post', 'reason': 'zatca_not_onboarded'}, detail['blocked_actions'])
        with self.zatca.patched():
            refused = self.api('POST', f'{INVOICES}/{draft["id"]}/post', json={})
        self.assertTestLinkRefused(refused)
        self.assertIn('test environment', refused.json()['details']['detail'])
        self.assertEqual(self.env['account.move'].browse(draft['id']).state, 'draft')
        self.assertEqual(self.zatca.endpoints(), ONBOARDING_ENDPOINTS)
        self.assertFalse(self._issued())

    def test_a_simulation_journal_is_a_test_link_without_the_variable(self):
        self.onboarded_journal()
        self.force_api_mode('preprod')
        self._forbid_test_documents()
        self.assertIs(self.sale_journal._liwan_zatca_test_link(), True)
        self.assertIs(self.sale_journal._liwan_zatca_linked(), False)
        self.assertEqual(self._get(SETUP)['blockers'], ['zatca_test_environment'])
        draft = self._draft()
        with self.zatca.patched():
            refused = self.api('POST', f'{INVOICES}/{draft["id"]}/post', json={})
        self.assertTestLinkRefused(refused)
        self.assertEqual(self.zatca.endpoints(), ONBOARDING_ENDPOINTS)
        with zatca_test_documents():
            self.assertIs(self.sale_journal._liwan_zatca_linked(), True)

    def test_a_test_link_does_not_block_a_company_not_registered_for_vat(self):
        self.onboarded_journal()
        self._forbid_test_documents()
        self.assertEqual(self._get(SETUP)['blockers'], ['zatca_test_environment'])
        self.company.liwan_vat_registered = False
        setup = self._get(SETUP)
        self.assertIs(setup['company']['vat_registered'], False)
        self.assertEqual([row['state'] for row in setup['zatca']['journals']], ['test_link'])
        self.assertEqual(setup['blockers'], [])

    def test_a_journal_that_was_never_linked_keeps_its_own_answer(self):
        self._forbid_test_documents()
        self.assertEqual(self._get(SETUP)['blockers'], ['zatca_not_onboarded'])
        refused = self.api('POST', f'{INVOICES}/{self._draft()["id"]}/post', json={})
        self.assertRefused(refused, 422, 'zatca_not_onboarded')
        self.assertNotIn('reason', refused.json()['details'])

    def test_a_document_that_waits_is_not_sent_once_test_documents_are_no_longer_allowed(self):
        self.onboarded_journal()
        by_hand, by_cron = self.sale_invoice(), self.sale_invoice()
        self._forbid_test_documents()
        for action in ('submit', 'retry'):
            with self.subTest(action=action):
                self.assertTestLinkRefused(self.submit(by_hand, action))
        # One job per run: stock commits between several jobs, which a test cursor refuses.
        for _job in range(2):
            with self.zatca.patched():
                self.env['account.edi.document']._cron_process_documents_web_services(job_count=1)
        self.assertEqual(self.zatca.endpoints(), ONBOARDING_ENDPOINTS)
        for invoice in (by_hand, by_cron):
            move = self.env['account.move'].browse(invoice['id'])
            document = zatca_document(move)
            self.assertEqual((document.state, document.blocking_level, move.l10n_sa_chain_index), ('to_send', 'error', 0))
            self.assertIn('test environment', document.error)

    def _unanswered(self):
        """Two test invoices that kept their chain index: ZATCA timed out on one and refused the certificate of the other."""
        invoices = {}
        for label, answer in (('timeout', unreachable), ('401', lambda _body: reply(401, None, text='refused'))):
            # Each on a journal of its own: an unanswered document holds the next one of its journal back.
            if invoices:
                self.sale_journal = self.env['account.journal'].create({
                    'name': 'Second sales', 'code': 'SAL2', 'type': 'sale', 'company_id': self.company.id,
                })
            self.onboarded_journal()
            invoice = self.posted_invoice(self.invoice_body(
                partner_id=self.b2b_buyer.id, invoice_date=self.today(), journal_id=self.sale_journal.id,
            ))
            self.zatca.answers[CLEARANCE] = answer
            self.assertGreaterEqual(self.submit(invoice).status_code, 400)
            invoices[label] = self.env['account.move'].browse(invoice['id'])
        self.env.invalidate_all()
        for label, move in invoices.items():
            self.assertTrue(move.l10n_sa_chain_index, label)
            self.assertEqual((zatca_document(move).state, zatca_document(move).blocking_level), ('to_send', 'warning'), label)
        return invoices

    def _actions(self, move):
        body = self._get(f'{INVOICES}/{move.id}')
        return set(body['allowed_actions'])

    def test_an_unanswered_test_document_returns_to_draft_and_no_longer_holds_the_switch(self):
        invoices = self._unanswered()
        for label, move in invoices.items():
            with self.subTest(label, allowed=True):
                # Where test documents count, the answer may still come: the content stays final.
                self.assertFalse({'reset_to_draft', 'cancel'} & self._actions(move))
                self.assertRefused(self.api('POST', f'{INVOICES}/{move.id}/reset-to-draft', json={}), 422, 'invalid')
        self._forbid_test_documents()
        for label, move in invoices.items():
            with self.subTest(label):
                self.assertTestLinkRefused(self.submit({'id': move.id}))
                self.assertLessEqual({'reset_to_draft', 'cancel'}, self._actions(move))
                reset = self.api('POST', f'{INVOICES}/{move.id}/reset-to-draft', json={})
                self.assertEqual(reset.status_code, 200, reset.text)
                move.invalidate_recordset()
                self.assertEqual((move.state, move.l10n_sa_chain_index), ('draft', 0))
                self.assertFalse(zatca_document(move))
        self.user_with('zatca_switcher', ['finance.invoices.read', 'finance.zatca.read', 'finance.zatca.environment'])
        self.login_as('zatca_switcher')
        switched = self.api('POST', MODE, json={'mode': 'prod', 'confirmation': 'PRODUCTION', 'acknowledge_responsibility': True})
        self.assertEqual(switched.status_code, 200, switched.text)

    def test_the_cron_frees_the_chain_index_of_an_unanswered_test_document(self):
        invoices = self._unanswered()
        self._forbid_test_documents()
        calls = list(self.zatca.calls)
        for _job in invoices:
            with self.zatca.patched():
                self.env['account.edi.document']._cron_process_documents_web_services(job_count=1)
        self.assertEqual(self.zatca.calls, calls)
        for label, move in invoices.items():
            with self.subTest(label):
                move.invalidate_recordset()
                self.assertEqual((move.l10n_sa_chain_index, zatca_document(move).blocking_level), (0, 'error'))
                self.assertIn('reset_to_draft', self._actions(move))

    def test_a_waiting_document_of_production_or_without_a_stamp_is_never_a_dead_test_document(self):
        invoices = self._unanswered()
        self._forbid_test_documents()
        for move, stamp in zip(invoices.values(), ('prod', False)):
            with self.subTest(stamp=stamp):
                zatca_document(move).liwan_zatca_environment = stamp
                move._liwan_free_zatca_test_document()
                self.assertTrue(move.l10n_sa_chain_index)
                self.assertFalse({'reset_to_draft', 'cancel'} & self._actions(move))

    def _branch_documents_in_the_root_journal(self):
        """An invoice of a branch to a company and one to a person, posted in the journal of the root, each with its chain index
        and no answer yet. The clerk of the branch, who cannot read that journal, is signed in."""
        self.onboarded_journal()
        branch = self.env['res.company'].create({'name': 'Waiting Branch', 'parent_id': self.company.id})
        branch.write({key: self.company[key] for key in ('street', 'city', 'zip')} | {'state_id': self.company.state_id.id})
        # Stock loads the chart of a new branch, its receivable account among it, only before the commit.
        self.env.cr.flush()
        moves = self.env['account.move'].with_company(branch).create([{
            'move_type': 'out_invoice', 'company_id': branch.id, 'journal_id': self.sale_journal.id, 'partner_id': buyer.id,
            'invoice_date': self.today(), 'invoice_line_ids': [Command.create({
                'name': 'Consulting', 'quantity': 1, 'price_unit': 1000, 'tax_ids': [Command.set(self.sale_vat.ids)],
            })],
        } for buyer in (self.b2b_buyer, self.b2c_buyer)])
        moves.action_post()
        for index, move in enumerate(moves, 1):
            move.l10n_sa_chain_index = index
        self.assertEqual({(zatca_document(move).state, zatca_document(move).liwan_zatca_environment) for move in moves}, {('to_send', 'sandbox')})
        self._forbid_test_documents()
        self.user_with('branch_clerk', [
            'finance.invoices.read', 'finance.invoices.manage', 'finance.invoices.post', 'finance.zatca.read',
            'finance.payments.read', 'finance.payments.manage', 'finance.payments.post',
        ], branch)
        self.login_as('branch_clerk')
        return moves

    def _read_closed(self, move):
        """What the clerk of the branch reads of ``move``, and its blocked actions: every write is one, for the one reason."""
        self.env.invalidate_all()
        shown = self._get(f'{INVOICES}/{move.id}')
        blocked = {item['action']: item['reason'] for item in shown['blocked_actions']}
        self.assertEqual((shown['journal'], shown['allowed_actions'], set(blocked.values())), (None, ['pdf'], {PARENT_JOURNAL}))
        return shown, set(blocked)

    def test_a_branch_reads_its_unanswered_test_document_in_a_journal_of_the_root(self):
        """Whether the content is final depends on the link of the journal, which the staff of the branch cannot read."""
        for move in self._branch_documents_in_the_root_journal():
            with self.subTest(buyer=move.partner_id.name):
                _shown, blocked = self._read_closed(move)
                self.assertLessEqual({'reset_to_draft', 'cancel', 'send'}, blocked)
                for action in ('reset-to-draft', 'send'):
                    self.assertRefused(self.api('POST', f'{INVOICES}/{move.id}/{action}', json={}), 422, PARENT_JOURNAL)

    def test_a_branch_is_not_offered_to_undo_a_final_document_in_a_journal_of_the_root(self):
        """The content of an accepted document, or of one that waits in production, is final whatever its journal says."""
        accepted_xml = b'<Invoice><Reference><ID>QR</ID><Attachment><Code>RkFLRS1RUg==</Code></Attachment></Reference></Invoice>'
        for move in self._branch_documents_in_the_root_journal():
            document = zatca_document(move)
            for state, environment, submission in (
                ('to_send', 'prod', 'pending'), ('sent', 'sandbox', 'accepted'), ('sent', 'prod', 'accepted'),
            ):
                with self.subTest(buyer=move.partner_id.name, state=state, environment=environment):
                    document.write({
                        'state': state, 'liwan_zatca_environment': environment,
                        'attachment_id': state == 'sent' and self.env['ir.attachment'].create({
                            'name': 'accepted.xml', 'raw': accepted_xml, 'res_model': 'account.move', 'res_id': move.id,
                        }).id,
                    })
                    shown, blocked = self._read_closed(move)
                    self.assertFalse({'reset_to_draft', 'cancel'} & blocked)
                    self.assertIn('register_payment', blocked)
                    self.assertEqual(shown['zatca']['submission']['state'], submission)
                    self.assertEqual(self._get(f'{INVOICES}/{move.id}/zatca')['state'], submission)
                    if state == 'sent':
                        self.assertEqual(shown['zatca']['qr_code'], 'RkFLRS1RUg==')
                    for action in ('reset-to-draft', 'cancel'):
                        self.assertRefused(self.api('POST', f'{INVOICES}/{move.id}/{action}', json={}), 422, PARENT_JOURNAL)

    def test_an_accepted_test_document_stays_final(self):
        self.onboarded_journal()
        invoice = self.sale_invoice()
        self.assertEqual(self.submit(invoice).json()['state'], 'accepted')
        self._forbid_test_documents()
        self.assertRefused(self.api('POST', f'{INVOICES}/{invoice["id"]}/reset-to-draft', json={}), 422, 'invalid')
        self.assertTrue(self.env['account.move'].browse(invoice['id']).l10n_sa_chain_index)

    def test_each_time_an_invoice_is_posted_leaves_a_row(self):
        self.onboarded_journal()
        invoice = self.sale_invoice()
        for action in ('reset-to-draft', 'post'):
            answer = self.api('POST', f'{INVOICES}/{invoice["id"]}/{action}', json={})
            self.assertEqual(answer.status_code, 200, answer.text)
        self.assertEqual(self._issued().mapped('res_id'), [invoice['id']] * 2)

    def test_an_invoice_that_the_schedule_posts_leaves_a_row(self):
        self.onboarded_journal()
        revision = self._get(SETTINGS)['revision']
        enabled = self.api('PATCH', SETTINGS, json={'revision': revision, 'modules': {'recurring': True}})
        self.assertEqual(enabled.status_code, 200, enabled.text)
        today = fields.Date.context_today(self.company.with_context(tz='Asia/Riyadh'))
        draft = self.create_invoice(self.invoice_body(partner_id=self.b2b_buyer.id, invoice_date=str(today)))
        move = self.env['account.move'].browse(draft['id'])
        move.with_user(self.manager).auto_post = 'at_date'
        with patch.object(type(self.env['ir.cron']), '_commit_progress'), patch.object(self.env.cr, 'rollback'):
            self.env['account.move'].with_context(tz='Asia/Riyadh')._autopost_draft_entries()
        self.assertEqual(move.state, 'posted', move.liwan_hold_reason)
        event = self._issued()
        self.assertEqual((event.res_id, event.outcome, event.company_id), (move.id, 'sandbox', self.company))

    def test_where_test_documents_are_allowed_every_surface_says_so_and_each_document_is_audited(self):
        self.onboarded_journal()
        status = self._get(STATUS)
        self.assertEqual((status['onboarded'], status['test_documents_allowed']), (True, True))
        setup = self._get(SETUP)
        self.assertEqual((setup['blockers'], setup['warnings'], setup['ready']), ([], ['zatca_test_documents_allowed'], True))
        first, second = self.sale_invoice(), self.sale_invoice()
        self.assertEqual(self.submit(first).json()['state'], 'accepted')
        # A bill has no ZATCA document.
        self.posted_invoice(self.bill_body())
        events = self._issued()
        self.assertEqual(sorted(events.mapped('res_id')), sorted((first['id'], second['id'])))
        self.assertEqual(
            {(event.res_model, event.outcome, event.create_uid) for event in events}, {('account.move', 'sandbox', self.manager)},
        )

    def test_a_production_link_posts_and_sends_without_the_variable(self):
        self._forbid_test_documents()
        self.force_api_mode('prod')
        onboarded = self.onboard()
        self.assertEqual((onboarded.json()['state'], onboarded.json()['onboarded']), ('onboarded', True))
        self.assertEqual(self._get(SETUP)['blockers'], [])
        self.zatca.gateways.clear()
        invoice = self.sale_invoice()
        self.assertEqual(self.submit(invoice).json()['state'], 'accepted')
        self.assertEqual(self.zatca.gateways, {PRODUCTION_URL})
        self.assertFalse(self._issued())
        # An expired certificate is still a link: the document is issued and waits for the new one.
        self.expire_certificate()
        self.assertIs(self.sale_journal._liwan_zatca_linked(), True)
        self.assertTrue(self.sale_invoice())
