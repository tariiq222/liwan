# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A finance manager of one branch only pays through any bank or cash journal of the branch, whether or not its payment
methods name an outstanding account: the payment books the account of the shared chart, as stock does for a member of
the root company."""
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from .common import MANAGER_LOGIN, MANAGER_PASSWORD
from .write_common import PASSWORD, PAYMENTS, LiwanFinanceWriteCase
from odoo.addons.account.models.account_payment import AccountPayment as StockPayment

ACCOUNTS = '/api/v1/finance/accounts'
JOURNALS = '/api/v1/finance/journals'
STANDALONE = f'{PAYMENTS}/standalone'
RECEIPTS = 'account_journal_payment_debit_account_id'
DISBURSEMENTS = 'account_journal_payment_credit_account_id'
AMOUNT = 100


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceBranchPayments(LiwanFinanceWriteCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.branch, cls.sibling = cls.env['res.company'].create([{
            'name': name, 'parent_id': cls.company.id, 'country_id': cls.company.country_id.id,
            'currency_id': cls.company.currency_id.id,
        } for name in ('Paying Branch', 'Sibling Branch')])
        for company in cls.branch | cls.sibling:
            cls._unlink_zatca(company)
        cls.receipts = cls.env.ref(f'account.{cls.company.id}_{RECEIPTS}')
        cls.disbursements = cls.env.ref(f'account.{cls.company.id}_{DISBURSEMENTS}')
        cls.branch_manager = cls._branch_member('branch_payer', 'liwan_finance.role_finance_manager')
        cls.branch_colleague = cls._branch_member('branch_colleague')

    @classmethod
    def _branch_member(cls, login, role=None):
        """A member of the branch and of no other company, holding ``role`` there."""
        user = new_test_user(
            cls.env, login=login, password=PASSWORD, name=login, groups='liwan_core.group_employee',
            company_id=cls.branch.id, company_ids=[Command.set(cls.branch.ids)],
        )
        if role:
            cls.env['liwan.access.service']._liwan_replace_assignments(
                user, [{'role_id': cls.env.ref(role).id, 'company_id': cls.branch.id}],
            )
        return user

    def setUp(self):
        super().setUp()
        self.authenticate('branch_payer', PASSWORD)

    def later_journal(self, journal_type, code):
        """A journal the branch manager makes through the API, after the branch was provisioned."""
        account = self.api('POST', ACCOUNTS, json={'code': f'6099{code}', 'name': f'Liquidity {code}', 'account_type': 'asset_cash'})
        self.assertEqual(account.status_code, 201, account.text)
        created = self.api('POST', JOURNALS, json={
            'name': f'Later {code}', 'code': f'L{code}', 'type': journal_type, 'default_account_id': account.json()['id'],
        })
        self.assertEqual(created.status_code, 201, created.text)
        journal = self.env['account.journal'].browse(created.json()['id'])
        self.assertEqual(journal.company_id, self.branch)
        self.assert_no_method_account(journal)
        return journal

    def cleared_journal(self):
        """The provisioned bank journal of the branch, its manual methods cleared through the API."""
        journal = self._journal(self.branch, 'bank')
        lines = journal.inbound_payment_method_line_ids | journal.outbound_payment_method_line_ids
        self.assertEqual(lines.filtered(lambda line: line.code == 'manual').payment_account_id, self.receipts | self.disbursements)
        cleared = self.api('PATCH', f'{JOURNALS}/{journal.id}', json={
            field: [{'code': 'manual', 'payment_account_id': None}] for field in ('inbound_payment_methods', 'outbound_payment_methods')
        })
        self.assertEqual(cleared.status_code, 200, cleared.text)
        self.env.invalidate_all()
        self.assert_no_method_account(journal)
        return journal

    def assert_no_method_account(self, journal):
        lines = journal.inbound_payment_method_line_ids | journal.outbound_payment_method_line_ids
        self.assertFalse(lines.filtered(lambda line: line.code == 'manual').payment_account_id)

    def document(self, company, move_type='out_invoice'):
        journal = self._journal(company, 'sale' if move_type == 'out_invoice' else 'purchase')
        move = self.env['account.move'].with_company(company).create({
            'move_type': move_type, 'company_id': company.id, 'journal_id': journal.id, 'invoice_date': '2026-10-18',
            'partner_id': (self.partner if move_type == 'out_invoice' else self.vendor).id,
            'invoice_line_ids': [Command.create({
                'name': 'Service', 'quantity': 1, 'price_unit': AMOUNT, 'tax_ids': [Command.clear()],
            })],
        })
        move.action_post()
        return move

    def register_body(self, move, journal):
        return {'invoice_ids': move.ids, 'amount': AMOUNT, 'payment_date': '2026-10-19', 'journal_id': journal.id}

    def standalone_body(self, journal, payment_type='inbound'):
        return {
            'payment_type': payment_type, 'partner_id': (self.partner if payment_type == 'inbound' else self.vendor).id,
            'amount': AMOUNT, 'payment_date': '2026-10-19', 'journal_id': journal.id,
        }

    def assert_booked(self, result, company, outstanding):
        self.assertEqual(result.status_code, 201, result.text)
        self.env.invalidate_all()
        payment = self.env['account.payment'].browse(result.json()['id'])
        self.assertEqual((payment.company_id, payment.move_id.company_id, payment.move_id.state), (company, company, 'posted'))
        self.assertEqual(payment.outstanding_account_id, outstanding)
        self.assertIn(outstanding, payment.move_id.line_ids.account_id)
        return payment

    def assert_pays_both_ways(self, journal):
        for payment_type, move_type, outstanding in (
            ('inbound', 'out_invoice', self.receipts), ('outbound', 'in_invoice', self.disbursements),
        ):
            with self.subTest(payment_type=payment_type, route='payments'):
                move = self.document(self.branch, move_type)
                self.assert_booked(self.api('POST', PAYMENTS, json=self.register_body(move, journal)), self.branch, outstanding)
                self.assertEqual(move.amount_residual, 0)
            with self.subTest(payment_type=payment_type, route='standalone'):
                result = self.api('POST', STANDALONE, json=self.standalone_body(journal, payment_type))
                self.assert_booked(result, self.branch, outstanding)

    def assert_nothing_created(self, method, path, body, statuses):
        payments = self.env['account.payment'].search_count([])
        moves = self.env['account.move'].search_count([])
        result = self.api(method, path, json=body)
        self.assertIn(result.status_code, statuses, result.text)
        self.assertEqual(self.env['account.payment'].search_count([]), payments)
        self.assertEqual(self.env['account.move'].search_count([]), moves)

    def test_a_later_bank_journal_pays(self):
        self.assert_pays_both_ways(self.later_journal('bank', '01'))

    def test_a_later_cash_journal_pays(self):
        self.assert_pays_both_ways(self.later_journal('cash', '02'))

    def test_a_journal_whose_method_account_was_cleared_pays(self):
        self.assert_pays_both_ways(self.cleared_journal())

    def test_a_draft_payment_is_prepared_and_posted(self):
        # The branch follows its parent's posting policy (``branch_policy`` is ``inherit_parent`` by default).
        self.env['liwan.finance.settings']._liwan_ensure(self.company).payment_posting_mode = 'draft_then_post'
        journal = self.later_journal('bank', '03')
        move = self.document(self.branch)
        draft = self.api('POST', PAYMENTS, json=self.register_body(move, journal))
        self.assertEqual((draft.status_code, draft.json().get('state')), (201, 'draft'), draft.text)
        posted = self.api('POST', f'{PAYMENTS}/{draft.json()["id"]}/post', json={})
        self.assertEqual(posted.status_code, 200, posted.text)
        self.env.invalidate_all()
        payment = self.env['account.payment'].browse(draft.json()['id'])
        self.assertEqual((payment.company_id, payment.outstanding_account_id), (self.branch, self.receipts))
        self.assertEqual(move.amount_residual, 0)

    def test_other_companies_stay_refused(self):
        journal = self.later_journal('bank', '04')
        for company in self.sibling | self.company:
            with self.subTest(invoice_of=company.name):
                body = self.register_body(self.document(company), journal)
                self.assert_nothing_created('POST', PAYMENTS, body, (403, 404, 422))
            foreign = self._journal(company, 'bank')
            with self.subTest(bank_of=company.name, route='payments'):
                body = self.register_body(self.document(self.branch), foreign)
                self.assert_nothing_created('POST', PAYMENTS, body, (422,))
            with self.subTest(bank_of=company.name, route='standalone'):
                self.assert_nothing_created('POST', STANDALONE, self.standalone_body(foreign), (422,))

    def test_a_member_without_a_finance_grant_is_refused(self):
        journal = self.later_journal('bank', '05')
        move = self.document(self.branch)
        self.authenticate('branch_colleague', PASSWORD)
        self.assert_nothing_created('POST', PAYMENTS, self.register_body(move, journal), (403,))
        self.assert_nothing_created('POST', STANDALONE, self.standalone_body(journal), (403,))

    def test_a_root_company_keeps_stock(self):
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        self.bank.outbound_payment_method_line_ids.payment_account_id = False
        self.assert_no_method_account(self.bank)
        stock, resolved = StockPayment._get_outstanding_account, []

        def spy(payment, payment_type):
            resolved.append(payment.company_id)
            return stock(payment, payment_type)

        with patch.object(StockPayment, '_get_outstanding_account', spy):
            for payment_type, outstanding in (('inbound', self.receipts), ('outbound', self.disbursements)):
                result = self.api('POST', STANDALONE, json=self.standalone_body(self.bank, payment_type))
                self.assert_booked(result, self.company, outstanding)
        self.assertEqual(resolved, [self.company, self.company])

    def _branch_draft(self):
        return self.env['account.payment'].with_company(self.branch).create({
            'payment_type': 'inbound', 'partner_type': 'customer', 'partner_id': self.partner.id, 'amount': AMOUNT,
            'date': '2026-10-19', 'journal_id': self._journal(self.branch, 'bank').id,
        })

    def test_stock_still_switches_to_the_root_company(self):
        """Canary: when stock stops refusing the branch-only user, delete the ``_get_outstanding_account`` override."""
        payment = self._branch_draft()
        own = payment.with_user(self.branch_manager).with_context(allowed_company_ids=self.branch.ids)
        for payment_type in ('inbound', 'outbound'):
            with self.subTest(payment_type=payment_type):
                with self.assertRaises(AccessError):
                    StockPayment._get_outstanding_account(own, payment_type)
                # The same account stock picks where the root company is allowed.
                self.assertEqual(own._get_outstanding_account(payment_type), StockPayment._get_outstanding_account(payment, payment_type))

    def test_without_a_chart_account_the_transfer_account_serves_as_in_stock(self):
        payment = self._branch_draft()
        own = payment.with_user(self.branch_manager).with_context(allowed_company_ids=self.branch.ids)
        self.env['ir.model.data'].search([('module', '=', 'account'), ('name', '=', f'{self.company.id}_{RECEIPTS}')]).unlink()
        self.branch.transfer_account_id = self.disbursements
        self.assertEqual(own._get_outstanding_account('inbound'), self.disbursements)
        self.assertEqual(StockPayment._get_outstanding_account(payment, 'inbound'), self.disbursements)
        self.branch.transfer_account_id = False
        with self.assertRaisesRegex(UserError, 'No outstanding account'):
            own._get_outstanding_account('inbound')
