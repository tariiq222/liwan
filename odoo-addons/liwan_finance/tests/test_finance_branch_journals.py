# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A branch invoice is recorded in the branch's own journal. An older one recorded in a journal of the parent company stays
readable from the branch, names nothing of that journal and refuses every write of the branch's staff with one code."""
import base64
import os
from types import SimpleNamespace
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .cheque_common import CHEQUES, DAY
from .common import MANAGER_LOGIN, MANAGER_PASSWORD
from .oca_common import BANK, BANK_LINES, REPORTS
from .test_finance_branch_payments import (
    AMOUNT,
    JOURNALS,
    SETTINGS,
    BranchPaymentCase,
)
from .write_common import INVOICES, PASSWORD, PAYMENTS
from odoo.addons.account.models.account_move import AccountMove as StockMove
from odoo.addons.liwan_api.tests.common import FIXTURE_DIR_ENV
from odoo.addons.liwan_core.models.secret_box import KEY_ID_ENV, KEYS_ENV
from odoo.addons.liwan_finance.models import approval_control as control
from odoo.addons.liwan_finance.models.account_payment_cheque import cheque_method
from odoo.addons.liwan_finance.models.posting_gate import PARENT_JOURNAL, PostingRefused
from odoo.addons.liwan_payments.tests.common import PAYMOB_CREDENTIALS

ENTRIES = '/api/v1/finance/entries'
SECRET_BANK_NUMBER = '99988877766'
SECRETS = ('Private Head Office', 'ZQXP', SECRET_BANK_NUMBER)
INVOICE_TYPES = {
    'out_invoice': 'sale', 'out_refund': 'sale', 'out_receipt': 'sale',
    'in_invoice': 'purchase', 'in_refund': 'purchase', 'in_receipt': 'purchase',
}


class BranchJournalCase(BranchPaymentCase):
    """The branch case plus two private journals of the parent and a finance manager of both companies, who works in the
    parent."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # A branch user's view must never become a recorded contract fixture.
        cls.startClassPatcher(patch.dict(os.environ, {FIXTURE_DIR_ENV: ''}))
        cls.parent_journals = cls.env['account.journal'].create([
            {'name': f'Private Head Office {name}', 'code': code, 'type': journal_type, 'company_id': cls.company.id, 'sequence': 1}
            for name, code, journal_type in (('Sales', 'HOS', 'sale'), ('Bills', 'HOP', 'purchase'))
        ])
        cls._unlink_zatca(cls.company)
        parent_bank = cls._journal(cls.company, 'bank')
        parent_bank.name = 'Private Head Office Bank'
        parent_bank.set_bank_account(SECRET_BANK_NUMBER)
        cls.parent_staff = cls._member('parent_staff', cls.company | cls.branch, granted=cls.company | cls.branch)
        for company in cls.company | cls.branch | cls.sibling:
            cls.env['liwan.finance.settings']._liwan_ensure(company).write({
                'module_cheques': True, 'module_approvals': True, 'module_recurring': True,
            })

    def move_values(self, move_type, company, **values):
        return {
            'move_type': move_type, 'company_id': company.id, 'invoice_date': '2026-10-18',
            'partner_id': (self.partner if INVOICE_TYPES[move_type] == 'sale' else self.vendor).id,
            'invoice_line_ids': [Command.create({
                'name': 'Service', 'quantity': 1, 'price_unit': AMOUNT, 'tax_ids': [Command.clear()],
            })], **values,
        }

    def legacy(self, move_type='out_invoice', post=True, company=None, **values):
        """A document of a branch recorded in the parent's private journal, as they were made before."""
        company = company or self.branch
        journal = self.parent_journals.filtered(lambda item: item.type == INVOICE_TYPES[move_type])
        move = self.env['account.move'].with_company(company).create(
            self.move_values(move_type, company, journal_id=journal.id, **values),
        )
        if post:
            move.action_post()
        self.assertEqual((move.company_id, move.journal_id), (company, journal))
        return move

    def open_line(self, move):
        return move.line_ids.filtered(lambda line: line.account_id.account_type in ('asset_receivable', 'liability_payable'))

    def branch_payment(self, move=None, journal=None, **values):
        """A posted receipt of the branch, set against ``move`` when one is given."""
        payment = self.env['account.payment'].with_company(self.branch).create({
            'payment_type': 'inbound', 'partner_type': 'customer', 'partner_id': self.partner.id, 'amount': AMOUNT,
            'date': DAY, 'journal_id': (journal or self._journal(self.branch, 'bank')).id, **values,
        })
        payment.action_post()
        if move:
            (self.open_line(move) | self.open_line(payment.move_id)).reconcile()
            self.assertEqual(move.amount_residual, 0)
        return payment

    def assert_own_journal(self, move, company=None):
        company = company or self.branch
        self.assertEqual((move.company_id, move.journal_id.company_id), (company, company))
        self.assertEqual(move.journal_id.type, INVOICE_TYPES[move.move_type])


@tagged('post_install', '-at_install', 'liwan')
class TestBranchInvoiceJournal(BranchJournalCase):
    """Every way to make an invoice of a branch ends in the branch's own journal, or in ``no_journal``."""

    def without_own_journal(self):
        journals = self.env['account.journal'].search([('company_id', '=', self.branch.id), ('type', 'in', ('sale', 'purchase'))])
        self.env['account.move'].search([('journal_id', 'in', journals.ids), ('state', '=', 'draft')]).unlink()
        journals.active = False

    def test_stock_still_picks_a_parent_journal(self):
        """Canary: when stock keeps to the branch's own journals, delete ``_search_default_journal`` and ``copy_data``."""
        self.without_own_journal()
        move = self.env['account.move'].with_company(self.branch).new({'move_type': 'out_invoice', 'company_id': self.branch.id})
        self.assertEqual(StockMove._search_default_journal(move).company_id, self.company)

    def test_a_document_without_a_journal_takes_the_branch_journal(self):
        for move_type in INVOICE_TYPES:
            with self.subTest(move_type=move_type):
                self.assert_own_journal(self.env['account.move'].with_company(self.branch).create(self.move_values(move_type, self.branch)))
        self.without_own_journal()
        for move_type in INVOICE_TYPES:
            with self.subTest(move_type=move_type, own_journal=False), self.assertRaises(PostingRefused) as refused:
                self.env['account.move'].with_company(self.branch).create(self.move_values(move_type, self.branch))
            self.assertEqual((refused.exception.code, refused.exception.field), ('no_journal', 'journal_id'))
        root = self.env['account.move'].with_company(self.company).create(self.move_values('out_invoice', self.company))
        self.assertEqual(root.journal_id.company_id, self.company)

    def test_a_journal_in_the_invoice_currency_comes_first_among_the_branch_ones(self):
        usd = self.env.ref('base.USD')
        usd.active = True
        own, in_usd, parent_usd = self._journal(self.branch, 'sale'), *self.env['account.journal'].create([
            {'name': f'USD {company.name}', 'code': code, 'type': 'sale', 'company_id': company.id, 'currency_id': usd.id, 'sequence': 90}
            for company, code in ((self.branch, 'USB'), (self.company, 'USP'))
        ])

        def journal_of(currency):
            values = self.move_values('out_invoice', self.branch, currency_id=currency.id)
            return self.env['account.move'].with_company(self.branch).create(values).journal_id

        self.assertEqual((journal_of(usd), journal_of(self.branch.currency_id)), (in_usd, own))
        self.env['account.move'].search([('journal_id', '=', in_usd.id)]).unlink()
        in_usd.active = False
        self.assertNotEqual(parent_usd, own)
        self.assertEqual(journal_of(usd), own)

    def test_the_route_never_takes_a_parent_journal(self):
        sale, _purchase = self.parent_journals
        body = {
            'move_type': 'out_invoice', 'partner_id': self.partner.id, 'invoice_date': '2026-10-18',
            'lines': [{'name': 'Service', 'quantity': 1, 'price_unit': AMOUNT, 'tax_ids': []}],
        }
        made = self.answer('POST', INVOICES, body, status=201)
        self.assert_own_journal(self.env['account.move'].browse(made['id']))
        self.assert_nothing_created(INVOICES, {**body, 'journal_id': sale.id}, 422, 'invalid', 'journal_id')
        with self.subTest(user='a manager of both, who reads the parent journal'):
            self.authenticate('parent_staff', PASSWORD)
            preview = {**body, 'invoice_id': made['id'], 'journal_id': sale.id}
            self.assert_unavailable(self.api('POST', f'{INVOICES}/tax-preview', json=preview), 'journal_id')
            older = self.legacy(post=False)
            self.answer('POST', f'{INVOICES}/tax-preview', {**preview, 'invoice_id': older.id, 'journal_id': older.journal_id.id})
            self.authenticate('branch_payer', PASSWORD)
        self.without_own_journal()
        self.assert_nothing_created(INVOICES, body, 422, 'no_journal', 'journal_id')

    def test_copies_of_an_older_document_take_the_branch_journal(self):
        """The credit and debit notes a manager of both makes, and the next occurrence of a recurring document."""
        self.authenticate('parent_staff', PASSWORD)
        for move_type in ('out_invoice', 'in_invoice'):
            for action, body in (('credit-note', {}), ('debit-note', {'copy_lines': True})):
                with self.subTest(move_type=move_type, action=action):
                    made = self.answer('POST', f'{INVOICES}/{self.legacy(move_type).id}/{action}', body, status=201)
                    self.assert_own_journal(self.env['account.move'].browse(made['id']))
        series = self.legacy(post=False, date='2026-10-18')
        series.write({'auto_post': 'monthly'})
        series._copy_recurring_entries()
        following = self.env['account.move'].search([('auto_post_origin_id', '=', series.id), ('id', '!=', series.id)])
        self.assertTrue(following)
        self.assert_own_journal(following)

    def test_a_copy_needs_a_branch_journal(self):
        self.authenticate('parent_staff', PASSWORD)
        origin = self.legacy()
        self.without_own_journal()
        self.assertRefused(self.api('POST', f'{INVOICES}/{origin.id}/credit-note', json={}), 422, 'no_journal', 'journal_id')
        with self.assertRaises(UserError):
            origin.copy()


@tagged('post_install', '-at_install', 'liwan')
class TestBranchParentJournal(BranchJournalCase):
    """The older documents of a branch in a journal of the parent."""

    def setUp(self):
        super().setUp()
        renderer = patch.object(type(self.env['ir.actions.report']), '_render_qweb_pdf', return_value=(b'%PDF-branch', 'pdf'))
        renderer.start()
        self.addCleanup(renderer.stop)

    def books(self, company=None):
        """The older documents of ``company``, open, draft and scheduled."""
        return SimpleNamespace(
            opened=self.legacy(company=company), bill=self.legacy('in_invoice', company=company), draft=self.legacy(post=False, company=company),
        )

    def settled(self):
        """The records of the branch that settle an older document: undoing one changes that document."""
        receiving = self.env['account.journal'].with_company(self.branch)._liwan_setup_cheque_journal()
        cheque = {
            'liwan_is_cheque': True, 'liwan_cheque_number': 'IN-1', 'liwan_cheque_bank_name': 'Drawer Bank',
            'payment_method_line_id': cheque_method(receiving, 'inbound').id,
        }
        bank = self._journal(self.branch, 'bank')
        line = self.env['account.bank.statement.line'].with_company(self.branch).create({
            'journal_id': bank.id, 'date': DAY, 'payment_ref': 'Transfer', 'amount': AMOUNT, 'partner_id': self.partner.id,
        })
        line.reconcile_data_info = line._default_reconcile_data()
        line._add_account_move_line(self.open_line(self.legacy()))
        line.reconcile_bank_line()
        receivable = self.open_line(matched := self.legacy())
        entry = self.env['account.move'].with_company(self.branch).create({
            'move_type': 'entry', 'company_id': self.branch.id, 'date': DAY, 'journal_id': self._journal(self.branch, 'general').id,
            'line_ids': [
                Command.create({'account_id': receivable.account_id.id, 'partner_id': self.partner.id, 'credit': AMOUNT, 'name': 'Set off'}),
                Command.create({'account_id': bank.default_account_id.id, 'debit': AMOUNT, 'name': 'Set off'}),
            ],
        })
        entry.action_post()
        (receivable | self.open_line(entry)).reconcile()
        self.assertEqual(matched.amount_residual, 0)
        staged_for = self.legacy()
        wizard = self.env['account.payment.register'].with_company(self.branch).with_context(
            active_model='account.move', active_ids=staged_for.ids,
        ).create({'journal_id': bank.id, 'payment_date': DAY, 'amount': AMOUNT, 'group_payment': True})
        return SimpleNamespace(
            payment=self.branch_payment(self.legacy()), cheque=self.branch_payment(self.legacy(), receiving, **cheque),
            line=line, entry=entry, staged=self.env['liwan.finance.payment.intent']._liwan_prepare(wizard, staged_for),
        )

    def writes(self, books, bank):
        """``(method, path, body, field)`` of the writes on the documents of ``books``; ``field`` is the body field naming the
        document, none when the path or ``invoice_id`` names it."""
        opened, draft = f'{INVOICES}/{books.opened.id}', f'{INVOICES}/{books.draft.id}'
        decision = {'request_id': 1, 'revision': 0}
        preview = {
            'invoice_id': books.draft.id, 'move_type': 'out_invoice', 'partner_id': self.partner.id,
            'lines': [{'name': 'Service', 'quantity': 1, 'price_unit': AMOUNT, 'tax_ids': []}],
        }
        cheque = {'cheque_number': 'IN-9', 'cheque_bank_name': 'Drawer Bank'}
        credit = self.branch_payment()
        return (
            ('PATCH', draft, {'ref': 'Taken'}, None), ('DELETE', draft, None, None),
            ('POST', f'{INVOICES}/tax-preview', preview, None),
            ('PUT', f'{draft}/schedule', {'auto_post': 'at_date', 'until': None}, None), ('DELETE', f'{draft}/schedule', None, None),
            *(('POST', path, {}, None) for path in (
                f'{draft}/post', f'{draft}/cancel', f'{opened}/cancel', f'{opened}/reset-to-draft', f'{opened}/credit-note',
                f'{INVOICES}/{books.bill.id}/credit-note', f'{opened}/zatca/submit', f'{opened}/zatca/retry', f'{opened}/send',
            )),
            ('POST', f'{opened}/debit-note', {'copy_lines': True}, None),
            ('POST', f'{draft}/approval/submit', {'document_revision': books.draft.liwan_control_revision}, None),
            ('POST', f'{draft}/approval/approve', decision, None),
            ('POST', f'{draft}/approval/reject', {**decision, 'comment': 'No'}, None),
            ('POST', f'{draft}/approval/withdraw', {**decision, 'reason': 'No'}, None),
            ('POST', PAYMENTS, self.register_body(books.opened, bank), 'invoice_ids'),
            ('POST', f'{PAYMENTS}/withholding-preview', self.register_body(books.bill, bank), 'invoice_ids'),
            ('POST', f'{PAYMENTS}/{credit.id}/allocate', {'invoice_ids': books.opened.ids}, 'invoice_ids'),
            ('POST', CHEQUES, {**self.register_body(books.opened, bank), **cheque}, 'invoice_ids'),
        )

    def state(self):
        """Every document, payment and match of the branch and its sibling, as the refused requests must leave them."""
        self.env.invalidate_all()
        companies = [('company_id', 'in', (self.branch | self.sibling).ids)]
        return (
            self.env['account.move'].search(companies, order='id').read(
                ['state', 'ref', 'journal_id', 'amount_residual', 'payment_state', 'auto_post', 'liwan_approval_request_id']),
            self.env['account.payment'].search(companies, order='id').read(['state', 'is_reconciled', 'liwan_cheque_bounce_date']),
            self.env['account.bank.statement.line'].search(companies, order='id').read(['is_reconciled']),
            self.env['account.partial.reconcile'].search(companies, order='id').ids,
        )

    def assert_closed(self, method, path, body=None):
        result = self.api(method, path, json=body)
        self.assertRefused(result, 422, PARENT_JOURNAL)
        self.assertIn('Ask the finance staff of the parent company.', result.json()['message'])
        self.assert_no_secret(result.text)

    def assert_no_secret(self, text):
        for secret in SECRETS:
            self.assertNotIn(secret, text)

    def test_every_write_is_refused_and_changes_nothing(self):
        books, settled = self.books(), self.settled()
        note = self.legacy()._reverse_moves()  # in the branch's own journal, of an invoice in the parent's
        self.assert_own_journal(note)
        requests = [(method, path, body) for method, path, body, _field in self.writes(books, self._journal(self.branch, 'bank'))]
        requests += [
            ('PATCH', f'{INVOICES}/{note.id}', {'ref': 'Taken'}), ('POST', f'{INVOICES}/{note.id}/post', {}),
            *(('POST', f'{PAYMENTS}/{settled.payment.id}/{action}', {}) for action in ('cancel', 'unallocate')),
            ('POST', f'{PAYMENTS}/{settled.staged.id}/post', {}),
            ('POST', f'{CHEQUES}/{settled.cheque.id}/cancel', {}),
            ('POST', f'{CHEQUES}/{settled.cheque.id}/bounce', {'bounce_date': DAY, 'reason': 'Returned'}),
            ('POST', f'{BANK_LINES}/{settled.line.id}/unreconcile', {}),
            ('POST', f'{ENTRIES}/{settled.entry.id}/unreconcile', {}),
        ]
        before = self.state()
        for method, path, body in requests:
            with self.subTest(method=method, path=path):
                self.assert_closed(method, path, body)
        self.assertEqual(self.state(), before)
        with self.subTest(path='the draft payment is the branch\'s own to cancel'):
            self.assertEqual(self.answer('POST', f'{PAYMENTS}/{settled.staged.id}/cancel', {})['state'], 'canceled')

    def test_the_refusal_names_the_parent_company_only_to_who_reads_it(self):
        move = self.legacy()
        clerk = self._member('branch_clerk_at_parent', self.company | self.branch, granted=self.branch)
        self.authenticate(clerk.login, PASSWORD)
        refused = self.api('POST', f'{INVOICES}/{move.id}/cancel', json={})
        self.assertRefused(refused, 422, PARENT_JOURNAL)
        self.assertIn(f'Ask the finance staff of {self.company.name}.', refused.json()['message'])
        self.assert_no_secret(refused.text)
        arabic = move.with_user(self.branch_manager).with_context(allowed_company_ids=self.branch.ids, lang='ar_001')
        with self.assertRaisesRegex(PostingRefused, 'اطلبه من موظفي المالية في الشركة الأم'):
            arabic._liwan_require_open_journal()

    def test_the_bank_does_not_match_it(self):
        move = self.legacy()
        statement = self.answer('POST', BANK, {
            'name': 'October', 'journal_id': self._journal(self.branch, 'bank').id, 'date': DAY, 'balance_start': 0,
            'balance_end_real': AMOUNT, 'lines': [{'date': DAY, 'payment_ref': f'Paid {move.name}', 'amount': AMOUNT}],
        }, status=201)
        line = statement['lines'][0]['id']
        before = self.state()
        for action in ('reconcile', 'reconcile-preview'):
            with self.subTest(action=action):
                self.assert_closed('POST', f'{BANK_LINES}/{line}/{action}', {'move_line_ids': self.open_line(move).ids})
        for body in ({}, {'apply': True}):
            with self.subTest(auto_reconcile=body):
                answer = self.answer('POST', f'{BANK}/{statement["id"]}/auto-reconcile', body)
                self.assertEqual(answer['matched'], [])
                self.assertEqual([(item['reason'], item['code']) for item in answer['review']], [('failed', PARENT_JOURNAL)])
        self.assertEqual(self.state(), before)

    def test_reads_serve_it_and_name_nothing_of_the_journal(self):
        books, settled = self.books(), self.settled()
        paid = self.env['account.move'].concat(*settled.payment.reconciled_invoice_ids)
        # A posted number carries the code of its day; the code the purchase journal has now is its own alone. That of a sales
        # journal with numbered documents never changes.
        self.parent_journals.filtered(lambda journal: journal.type == 'purchase').code = 'ZQXP'
        self.env.flush_all()
        year = 'date_from=2026-01-01&date_to=2026-12-31'
        account = self.open_line(books.opened).account_id
        for path in (
            f'{INVOICES}?limit=100', f'{INVOICES}/summary', f'{PAYMENTS}?limit=100', f'{CHEQUES}?limit=100', f'{CHEQUES}/{settled.cheque.id}',
            *(f'{INVOICES}/{move.id}{part}' for move in books.opened | books.bill | paid for part in ('', '/approval', '/zatca', '/pdf')),
            f'{INVOICES}/{books.draft.id}', f'{INVOICES}/{books.draft.id}/approval',
            *(f'{PAYMENTS}/{payment.id}' for payment in settled.payment | settled.staged),
            f'{REPORTS}/general-ledger?{year}&account_id={account.id}', f'{REPORTS}/trial-balance?{year}', f'{REPORTS}/vat?{year}',
            f'{REPORTS}/aged-partner-balance?date_to=2026-12-31&kind=receivable',
            f'{REPORTS}/partner-statement?type=outstanding&date_to=2026-12-31&partner_id={self.partner.id}&kind=receivable',
        ):
            with self.subTest(path=path):
                result = self.api('GET', path)
                self.assertEqual(result.status_code, 200, result.text)
                self.assert_no_secret(result.text)
        detail = self.answer('GET', f'{INVOICES}/{books.opened.id}')
        self.assertIsNone(detail['journal'])
        rows = {row['id']: row for row in self.answer('GET', f'{INVOICES}?limit=100')['items']}
        own = self.document(self.branch)
        self.assertIsNone(rows[books.opened.id]['journal'])
        self.assertEqual(self.answer('GET', f'{INVOICES}/{own.id}')['journal']['id'], own.journal_id.id)
        ledger = self.answer('GET', f'{REPORTS}/general-ledger?{year}&account_id={account.id}')
        codes = {item['entry']: item['journal'] for item in ledger['accounts'][0]['lines']['items']}
        self.assertEqual((codes[books.opened.name], codes[own.name]), ('', own.journal_id.code))
        closed = self.parent_journals.with_user(self.branch_manager).with_context(allowed_company_ids=self.branch.ids)
        self.assertFalse(closed._liwan_readable())
        with self.assertRaises(AccessError):  # the check left nothing in the cache that a later read would serve
            closed.mapped('name')
        # The printed invoice itself, without the PDF engine, in the environment of the branch manager.
        reader = self.env['ir.actions.report'].with_user(self.branch_manager).with_context(allowed_company_ids=self.branch.ids)
        html = reader._render_qweb_html('account.account_invoices', books.opened.ids)[0].decode()
        self.assertIn(books.opened.name, html)
        self.assert_no_secret(html)

    def test_actions_are_offered_as_blocked(self):
        books, settled = self.books(), self.settled()

        def offered(path):
            record = self.answer('GET', path)
            return set(record['allowed_actions']), {item['action']: item['reason'] for item in record['blocked_actions']}

        allowed, blocked = offered(f'{INVOICES}/{books.opened.id}')
        self.assertEqual(allowed, {'pdf'})
        self.assertLessEqual({'reset_to_draft', 'cancel', 'credit_note', 'debit_note', 'register_payment', 'send'}, set(blocked))
        self.assertEqual(set(blocked.values()), {PARENT_JOURNAL})
        allowed, blocked = offered(f'{INVOICES}/{books.draft.id}')
        self.assertEqual((allowed, blocked), (set(), dict.fromkeys(('schedule', 'edit', 'delete', 'post', 'cancel'), PARENT_JOURNAL)))
        for path, reasons, free in (
            (f'{PAYMENTS}/{settled.payment.id}', ('cancel', 'unallocate'), set()),
            (f'{PAYMENTS}/{settled.staged.id}', ('post',), {'cancel'}),
            (f'{CHEQUES}/{settled.cheque.id}', ('cancel', 'unallocate', 'bounce'), set()),
        ):
            with self.subTest(path=path):
                allowed, blocked = offered(path)
                self.assertEqual((allowed, blocked), (free, dict.fromkeys(reasons, PARENT_JOURNAL)))
        # The branch's own entry, matched with an older invoice.
        self.assertEqual(offered(f'{ENTRIES}/{settled.entry.id}'), (
            set(), {'reset_to_draft': 'has_reconciliations', 'unreconcile': PARENT_JOURNAL},
        ))
        approval = self.answer('GET', f'{INVOICES}/{books.draft.id}/approval')
        self.assertEqual((approval['allowed_actions'], approval['blocked_actions']), ([], []))
        self.assertRefused(self.api('GET', f'{INVOICES}/{self.legacy("out_receipt").id}/approval'), 404, 'not_found')

    def test_a_draft_dated_when_it_posts_is_still_read(self):
        """The date policy judges the lock dates of the posting day by the journal, which a closed document never asks for."""
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        self.answer('PATCH', SETTINGS, {
            'revision': self.answer('GET', SETTINGS)['revision'], 'policy': {'customer_invoice': {'invoice_date_on_post': 'set_at_post'}},
        })
        self.authenticate('branch_payer', PASSWORD)
        draft = self.legacy(post=False)
        self.assertTrue(control.rewrite_date(draft))
        shown = self.answer('GET', f'{INVOICES}/{draft.id}')
        self.assertIn({'action': 'post', 'reason': PARENT_JOURNAL}, shown['blocked_actions'])
        self.answer('GET', f'{INVOICES}/{draft.id}/approval')
        self.assert_closed('POST', f'{INVOICES}/{draft.id}/post', {})

    def test_the_documents_of_the_sibling_branch_and_of_the_parent_stay_unknown(self):
        bank = self._journal(self.branch, 'bank')
        root = SimpleNamespace(
            opened=self.document(self.company), bill=self.document(self.company, 'in_invoice'), draft=self.document(self.company, post=False),
        )
        attachments = self.env['ir.attachment'].with_user(self.branch_manager).with_context(allowed_company_ids=self.branch.ids)
        for company, books in ((self.sibling, self.books(self.sibling)), (self.company, root)):
            requests = self.writes(books, bank)
            before = self.state()
            for part in ('', '/approval', '/zatca', '/pdf'):
                with self.subTest(company=company.name, part=part):
                    self.assertRefused(self.api('GET', f'{INVOICES}/{books.opened.id}{part}'), 404, 'not_found')
            for method, path, body, field in requests:
                with self.subTest(company=company.name, method=method, path=path):
                    result = self.api(method, path, json=body)
                    if field:
                        self.assert_unavailable(result, field)
                    else:
                        self.assertRefused(result, 404, 'not_found')
            self.assertEqual(self.state(), before)
            evidence = self.env['ir.attachment'].create({
                'name': 'evidence.txt', 'raw': b'evidence', 'res_model': 'account.move', 'res_id': books.opened.id,
            })
            with self.subTest(company=company.name, attachment=True), self.assertRaises(AccessError):
                attachments.browse(evidence.id).read(['raw'])
        for journal in self.parent_journals:
            self.assertRefused(self.api('GET', f'{JOURNALS}/{journal.id}'), 404, 'not_found')

    def test_a_manager_of_both_who_works_in_the_parent_keeps_every_write(self):
        self.authenticate('parent_staff', PASSWORD)
        bank = self._journal(self.branch, 'bank')
        draft = self.legacy(post=False)
        path = f'{INVOICES}/{draft.id}'
        shown = self.answer('PATCH', path, {'ref': 'Corrected'})
        self.assertEqual((shown['ref'], shown['journal']['id']), ('Corrected', draft.journal_id.id))
        self.assertIn('post', shown['allowed_actions'])
        for action, state in (('post', 'posted'), ('reset-to-draft', 'draft'), ('cancel', 'cancel')):
            with self.subTest(action=action):
                self.assertEqual(self.answer('POST', f'{path}/{action}', {})['state'], state)
        with self.subTest(action='pay'):
            move = self.legacy()
            payment = self.answer('POST', PAYMENTS, self.register_body(move, bank), status=201)
            self.assertEqual(move.amount_residual, 0)
            self.answer('POST', f'{PAYMENTS}/{payment["id"]}/cancel', {})
            self.assertEqual(move.amount_residual, AMOUNT)
        with self.subTest(action='allocate'):
            move, credit = self.legacy(), self.branch_payment()
            self.answer('POST', f'{PAYMENTS}/{credit.id}/allocate', {'invoice_ids': move.ids})
            self.assertEqual(move.amount_residual, 0)

    def test_a_manager_of_both_is_offered_the_actions_of_what_was_just_made(self):
        """The register wizard works in the branch, which must not stay on the payment that is answered."""
        self.authenticate('parent_staff', PASSWORD)
        receiving = self.env['account.journal'].with_company(self.branch)._liwan_setup_cheque_journal()
        settings = self.env['liwan.finance.settings']._liwan_ensure(self.branch) | self.env['liwan.finance.settings']._liwan_ensure(self.company)
        with self.subTest(made='cheque'):
            cheque = self.answer('POST', CHEQUES, {
                **self.register_body(self.legacy(), receiving), 'cheque_number': 'IN-1', 'cheque_bank_name': 'Drawer Bank',
            }, status=201)
            self.assertLessEqual({'cancel', 'bounce'}, set(cheque['allowed_actions']))
            self.assertNotIn(PARENT_JOURNAL, {item['reason'] for item in cheque['blocked_actions']})
        settings.write({'payment_posting_mode': 'draft_then_post'})
        with self.subTest(made='draft payment'):
            payment = self.answer('POST', PAYMENTS, self.register_body(self.legacy(), self._journal(self.branch, 'bank')), status=201)
            self.assertEqual(payment['state'], 'draft')
            self.assertIn('post', payment['allowed_actions'])
            self.assertNotIn(PARENT_JOURNAL, {item['reason'] for item in payment['blocked_actions']})


@tagged('post_install', '-at_install', 'liwan')
class TestBranchPaymentLink(BranchJournalCase):
    """Making a pay link is collecting: staff who cannot pay a branch invoice in a parent journal cannot make its link."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        key = base64.urlsafe_b64encode(os.urandom(32)).decode()
        cls.startClassPatcher(patch.dict(os.environ, {KEYS_ENV: f'k1:{key}', KEY_ID_ENV: 'k1'}))
        cls.env.ref('base.SAR').active = True
        for company in cls.company | cls.branch:
            cls.env['payment.provider'].search([('code', '=', 'paymob'), ('company_id', '=', company.id)], limit=1).write({
                **PAYMOB_CREDENTIALS, 'paymob_account_country_id': cls.env.ref('base.sa').id, 'state': 'enabled', 'is_published': True,
            })
        cls._collects(cls.branch_manager, cls.branch)
        cls._collects(cls.parent_staff, cls.company | cls.branch)
        cls.env['liwan.payments.settings'].create({'company_id': cls.branch.id, 'system_admin_links': True})
        for login, companies in (('branch_admin', cls.branch), ('parent_admin', cls.company | cls.branch)):
            user = cls._member(login, companies)
            cls.env['liwan.access.assignment'].create([
                {'user_id': user.id, 'company_id': company.id, 'role_id': cls.env.ref('liwan_core.role_system_admin').id}
                for company in companies
            ])

    @classmethod
    def _collects(cls, user, companies):
        permission = cls.env['liwan.access.permission'].search([('key', '=', 'payments.links.manage')])
        for company in companies:
            role = cls.env['liwan.access.role'].with_company(company)._liwan_access_create({
                'key': f'links_{user.id}_{company.id}', 'name_ar': f'روابط {user.login} {company.id}', 'type': 'custom',
                'permission_ids': [Command.set(permission.ids)],
            })
            cls.env['liwan.access.assignment']._liwan_access_create({'user_id': user.id, 'role_id': role.id, 'company_id': company.id})

    def link(self, login, move):
        self.authenticate(login, PASSWORD)
        return self.api('POST', '/api/v1/payments/links', json={'invoice_id': move.id})

    def test_only_staff_who_may_collect_the_invoice_make_its_link(self):
        own, closed = self.document(self.branch), self.legacy()
        for login in ('branch_payer', 'branch_admin'):
            with self.subTest(login=login):
                self.assertEqual(self.link(login, own).status_code, 200)
                refused = self.link(login, closed)
                self.assertRefused(refused, 422, PARENT_JOURNAL)
                self.assertIn('Ask the finance staff of the parent company.', refused.json()['message'])
                self.assertFalse(closed.access_token)
        for login in ('parent_staff', 'parent_admin'):
            with self.subTest(login=login):
                made = self.link(login, closed)
                self.assertEqual(made.status_code, 200, made.text)
        # The payer's page of a link already sent stays open.
        self.authenticate(None, None)
        page = self.api('GET', f'/api/v1/public/payments/invoices/{closed.id}?access_token={closed.access_token}')
        self.assertEqual(page.status_code, 200, page.text)
