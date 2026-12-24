# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A finance manager of one branch only pays through any bank or cash journal of the branch, whether or not its payment
methods name an outstanding account: the payment books the account of the shared chart, as stock does for a member of
the root company."""
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from .cheque_common import CHEQUES, DAY, DEPOSITS
from .common import MANAGER_LOGIN, MANAGER_PASSWORD
from .oca_common import BANK, BANK_LINES
from .write_common import INVOICES, PASSWORD, PAYMENTS, LiwanFinanceWriteCase
from odoo.addons.account.models.account_payment import AccountPayment as StockPayment

ACCOUNTS = '/api/v1/finance/accounts'
JOURNALS = '/api/v1/finance/journals'
STANDALONE = f'{PAYMENTS}/standalone'
PARTNER_STATEMENT = '/api/v1/finance/reports/partner-statement'
RECEIPTS = 'account_journal_payment_debit_account_id'
DISBURSEMENTS = 'account_journal_payment_credit_account_id'
AMOUNT = 100


class BranchPaymentCase(LiwanFinanceWriteCase):
    """A root company with two branches, and a finance manager who is a member of the first branch only."""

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
        cls.policy_admin = new_test_user(
            cls.env, login='branch_policy_admin', groups='base.group_user', company_id=cls.company.id,
            company_ids=[Command.set((cls.company | cls.branch | cls.sibling).ids)],
        )
        cls.env['liwan.access.assignment'].create({
            'user_id': cls.policy_admin.id, 'company_id': cls.company.id, 'role_id': cls.env.ref('liwan_core.role_system_admin').id,
        })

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

    def set_branch_access(self, mode):
        """The root's branch access mode; ``inherited`` also passes the finance manager role down to the branch."""
        role = self.env.ref('liwan_finance.role_finance_manager')
        service = self.env['liwan.access.service'].with_user(self.policy_admin).with_context(
            allowed_company_ids=(self.company | self.branch | self.sibling).ids,
        )
        inherit = mode == 'inherited'
        service._liwan_update_branch_policy(service._liwan_branch_policy()['version'], mode, [
            {'id': self.branch.id, 'inherit': inherit, 'role_ids': role.ids if inherit else []},
        ])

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
        return {'invoice_ids': move.ids, 'amount': AMOUNT, 'payment_date': DAY, 'journal_id': journal.id}

    def standalone_body(self, journal, payment_type='inbound'):
        return {
            'payment_type': payment_type, 'partner_id': (self.partner if payment_type == 'inbound' else self.vendor).id,
            'amount': AMOUNT, 'payment_date': DAY, 'journal_id': journal.id,
        }

    def answer(self, method, path, body=None, status=200):
        result = self.api(method, path, json=body)
        self.assertEqual(result.status_code, status, f'{method} {path}: {result.text}')
        self.env.invalidate_all()
        return result.json()

    @classmethod
    def _open_cheques(cls, companies):
        for company in companies:
            cls.env['liwan.finance.settings']._liwan_ensure(company).module_cheques = True

    def cheque_journal(self):
        """The journal of received cheques, set up by the branch manager through the API."""
        return self.env['account.journal'].browse(self.answer('POST', f'{CHEQUES}/setup-journal', {}, status=201)['id'])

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


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceBranchPayments(BranchPaymentCase):

    def test_a_later_bank_journal_pays(self):
        self.assert_pays_both_ways(self.later_journal('bank', '01'))

    def test_a_later_cash_journal_pays(self):
        self.assert_pays_both_ways(self.later_journal('cash', '02'))

    def test_a_journal_whose_method_account_was_cleared_pays(self):
        self.assert_pays_both_ways(self.cleared_journal())

    def test_each_posting_policy_books_the_chart_account(self):
        """The branch follows the root's payment posting mode, or its own once its branch policy is ``own``."""
        settings = self.env['liwan.finance.settings']
        root, own = settings._liwan_ensure(self.company), settings._liwan_ensure(self.branch)
        journal = self.later_journal('bank', '03')
        for policy, root_mode, own_mode, drafts in (
            ('inherit_parent', 'immediate', 'draft_then_post', False),
            ('inherit_parent', 'draft_then_post', 'immediate', True),
            ('own', 'draft_then_post', 'immediate', False),
            ('own', 'immediate', 'draft_then_post', True),
        ):
            with self.subTest(policy=policy, root=root_mode, own=own_mode):
                root.payment_posting_mode = root_mode
                own.write({'branch_policy': policy, 'payment_posting_mode': own_mode})
                move = self.document(self.branch)
                result = self.api('POST', PAYMENTS, json=self.register_body(move, journal))
                self.assertEqual(result.status_code, 201, result.text)
                self.assertEqual(result.json()['state'] == 'draft', drafts)
                if drafts:
                    self.assertEqual(move.amount_residual, AMOUNT)
                    posted = self.api('POST', f'{PAYMENTS}/{result.json()["id"]}/post', json={})
                    self.assertEqual(posted.status_code, 200, posted.text)
                self.assert_booked(result, self.branch, self.receipts)
                self.assertEqual(move.amount_residual, 0)

    def test_each_branch_access_mode_pays_in_the_branch_only(self):
        journal = self.later_journal('bank', '06')
        for mode in ('isolated', 'delegated', 'inherited'):
            self.set_branch_access(mode)
            with self.subTest(mode=mode):
                move = self.document(self.branch)
                self.assert_booked(self.api('POST', PAYMENTS, json=self.register_body(move, journal)), self.branch, self.receipts)
                self.assert_booked(self.api('POST', STANDALONE, json=self.standalone_body(journal)), self.branch, self.receipts)
                for company in self.sibling | self.company:
                    foreign = self.document(company)
                    self.assertEqual(self.api('GET', f'{INVOICES}/{foreign.id}').status_code, 404)
                    self.assert_nothing_created('POST', PAYMENTS, self.register_body(foreign, journal), (403, 404, 422))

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
            'date': DAY, 'journal_id': self._journal(self.branch, 'bank').id,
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


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceBranchCheques(BranchPaymentCase):
    """The branch manager walks received and issued cheques on journals made after the branch was provisioned."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._open_cheques(cls.branch)

    def register_cheque(self, move, journal, number):
        """A cheque against ``move``, an invoice or a bill booked in the branch's own journal."""
        self.assertEqual(move.journal_id.company_id, self.branch)
        received = {'cheque_bank_name': 'Drawer Bank'} if move.move_type == 'out_invoice' else {}
        cheque = self.answer('POST', CHEQUES, {**self.register_body(move, journal), 'cheque_number': number, **received}, status=201)
        payment = self.env['account.payment'].browse(cheque['id'])
        self.assertEqual((payment.company_id, payment.move_id.company_id), (self.branch, self.branch))
        self.assertEqual(move.amount_residual, 0)
        return payment

    def cheque_status(self, payment):
        return self.answer('GET', f'{CHEQUES}/{payment.id}')['cheque_status']

    def bounce(self, payment, move):
        bounced = self.answer('POST', f'{CHEQUES}/{payment.id}/bounce', {'bounce_date': DAY, 'reason': 'Bank returned it'})
        self.assertEqual(bounced['cheque_status'], 'bounced')
        self.assertEqual(payment.liwan_cheque_bounced_move_id.company_id, self.branch)
        self.assertEqual(move.amount_residual, AMOUNT)

    def clear_at_bank(self, journal, item, amount):
        """Match ``item`` with a line of a statement of ``journal``."""
        statement = self.answer('POST', BANK, {
            'name': 'Cheques', 'journal_id': journal.id, 'date': DAY, 'balance_start': 0, 'balance_end_real': amount,
            'lines': [{'date': DAY, 'payment_ref': 'Cheque', 'amount': amount}],
        }, status=201)
        self.answer('POST', f'{BANK_LINES}/{statement["lines"][0]["id"]}/reconcile', {'move_line_ids': item.ids})

    def deposit(self, journal, bank, payment):
        return self.answer('POST', DEPOSITS, {
            'journal_id': journal.id, 'bank_journal_id': bank.id, 'deposit_date': DAY, 'cheque_ids': payment.ids,
        }, status=201)['id']

    def test_received_cheques(self):
        receiving, bank = self.cheque_journal(), self.later_journal('bank', '11')
        self.assertEqual((receiving.company_id, bank.company_id), (self.branch, self.branch))
        self.answer('PATCH', f'{JOURNALS}/{bank.id}', {'bank_acc_number': '11100023456'})

        # A deposit bank without a receipts account is a setup refusal for everyone, not an access error.
        move = self.document(self.branch)
        payment = self.register_cheque(move, receiving, 'BR-1')
        self.assertEqual(self.cheque_status(payment), 'in_hand')
        path = f'{DEPOSITS}/{self.deposit(receiving, bank, payment)}'
        self.assertRefused(self.api('POST', f'{path}/validate', json={}), 422, 'invalid_deposit_accounts')
        self.answer('PATCH', f'{JOURNALS}/{bank.id}', {
            'inbound_payment_methods': [{'code': 'manual', 'payment_account_id': self.receipts.id}],
        })
        self.assertEqual(self.answer('POST', f'{path}/validate', {})['state'], 'done')
        batch = self.env['account.check.deposit'].browse(int(path.rsplit('/', 1)[1]))
        self.assertEqual((batch.company_id, batch.move_id.company_id, batch.move_id.state), (self.branch, self.branch, 'posted'))
        self.assertEqual(self.cheque_status(payment), 'deposited')
        self.bounce(payment, move)

        with self.subTest(step='reset the deposit and cancel the cheque'):
            move = self.document(self.branch)
            payment = self.register_cheque(move, receiving, 'BR-2')
            path = f'{DEPOSITS}/{self.deposit(receiving, bank, payment)}'
            self.answer('POST', f'{path}/validate', {})
            self.assertEqual(self.answer('POST', f'{path}/reset-to-draft', {})['state'], 'draft')
            self.assertEqual(self.api('DELETE', path).status_code, 204)
            self.assertEqual(self.answer('POST', f'{CHEQUES}/{payment.id}/cancel', {})['cheque_status'], 'canceled')
            self.assertEqual(move.amount_residual, AMOUNT)
        with self.subTest(step='collect at the bank'):
            payment = self.register_cheque(self.document(self.branch), receiving, 'BR-3')
            deposit = self.deposit(receiving, bank, payment)
            self.answer('POST', f'{DEPOSITS}/{deposit}/validate', {})
            self.clear_at_bank(bank, self.env['account.check.deposit'].browse(deposit)._liwan_deposit_counterpart(), AMOUNT)
            self.assertEqual(self.cheque_status(payment), 'cleared')

    def test_issued_cheques(self):
        bank = self.later_journal('bank', '12')
        with self.subTest(step='print and bounce'):
            move = self.document(self.branch, 'in_invoice')
            payment = self.register_cheque(move, bank, '00021')
            self.assertEqual(payment.outstanding_account_id, self.disbursements)
            self.assertEqual(self.cheque_status(payment), 'issued')
            self.answer('POST', f'{CHEQUES}/{payment.id}/mark-printed', {})
            self.bounce(payment, move)
        with self.subTest(step='cancel and post again'):
            move = self.document(self.branch, 'in_invoice')
            payment = self.register_cheque(move, bank, '00022')
            self.assertEqual(self.answer('POST', f'{CHEQUES}/{payment.id}/cancel', {})['cheque_status'], 'canceled')
            self.assertEqual(move.amount_residual, AMOUNT)
            self.assertEqual(self.answer('POST', f'{CHEQUES}/{payment.id}/reset-to-draft', {})['cheque_status'], 'draft')
            self.assertEqual(self.answer('POST', f'{CHEQUES}/{payment.id}/post', {})['cheque_status'], 'issued')
        with self.subTest(step='paid by the bank'):
            payment = self.register_cheque(self.document(self.branch, 'in_invoice'), bank, '00023')
            self.clear_at_bank(bank, payment._seek_for_lines()[0], -AMOUNT)
            self.assertEqual(self.cheque_status(payment), 'cleared')

    def test_a_cheque_needs_a_method_account_unlike_a_payment(self):
        """A cheque method whose account was cleared is a setup refusal (422), never booked on the chart's default."""
        bank = self.later_journal('bank', '13')
        self.answer('PATCH', f'{JOURNALS}/{bank.id}', {
            'outbound_payment_methods': [{'code': 'check_printing', 'payment_account_id': None}],
        })
        body = {**self.register_body(self.document(self.branch, 'in_invoice'), bank), 'cheque_number': '00031'}
        self.assert_nothing_created('POST', CHEQUES, body, (422,))
        self.assertRefused(self.api('POST', CHEQUES, json=body), 422, 'cheque_account_not_reconcilable', 'journal_id')

    def test_a_draft_cheque_is_posted(self):
        self.env['liwan.finance.settings']._liwan_ensure(self.company).payment_posting_mode = 'draft_then_post'
        receiving, bank = self.cheque_journal(), self.later_journal('bank', '14')
        for move_type, journal, details, status in (
            ('out_invoice', receiving, {'cheque_number': 'BR-9', 'cheque_bank_name': 'Drawer Bank'}, 'in_hand'),
            ('in_invoice', bank, {'cheque_number': '00041'}, 'issued'),
        ):
            with self.subTest(move_type=move_type):
                move = self.document(self.branch, move_type)
                draft = self.answer('POST', CHEQUES, {**self.register_body(move, journal), **details}, status=201)
                self.assertEqual((draft['cheque_status'], move.amount_residual), ('draft', AMOUNT))
                self.assertEqual(self.answer('POST', f'{CHEQUES}/{draft["id"]}/post', {})['cheque_status'], status)
                self.assertEqual(move.amount_residual, 0)


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceBranchIsolation(BranchPaymentCase):
    """The branch manager reaches no posted invoice, payment or cheque of the sibling branch or of the root company."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._open_cheques(cls.company | cls.branch | cls.sibling)

    def books(self, company):
        """A posted invoice, a posted unallocated payment and a posted issued cheque of ``company``."""
        bank = self._journal(company, 'bank')
        payments = self.env['account.payment'].with_company(company)
        payment = payments.create({
            'payment_type': 'inbound', 'partner_type': 'customer', 'partner_id': self.partner.id, 'amount': AMOUNT,
            'date': DAY, 'journal_id': bank.id,
        })
        cheque = payments.create({
            'payment_type': 'outbound', 'partner_type': 'supplier', 'partner_id': self.vendor.id, 'amount': AMOUNT, 'date': DAY,
            'journal_id': bank.id, 'check_number': '00051',
            'payment_method_line_id': bank.outbound_payment_method_line_ids.filtered(lambda line: line.code == 'check_printing').id,
        })
        (payment | cheque).action_post()
        self.assertEqual((payment | cheque).company_id, company)
        return self.document(company), payment, cheque

    def aggregates(self):
        """What the manager reads without naming a record."""
        paths = [f'{INVOICES}/summary', f'{CHEQUES}/summary', *(
            f'{PARTNER_STATEMENT}?type=outstanding&date_to=2026-12-31&partner_id={partner.id}&kind={kind}'
            for partner, kind in ((self.partner, 'receivable'), (self.vendor, 'payable'))
        )]
        return [self.answer('GET', path) for path in paths]

    def test_reads_lists_and_exports(self):
        own = self.books(self.branch)
        before = self.aggregates()
        foreign = [self.books(company) for company in self.sibling | self.company]
        self.assertEqual(self.aggregates(), before)
        for index, path in enumerate((INVOICES, PAYMENTS, CHEQUES)):
            listed = {item['id'] for item in self.answer('GET', f'{path}?limit=100')['items']}
            self.assertIn(own[index].id, listed, path)
            self.assertFalse(listed & {books[index].id for books in foreign}, path)

        def paths(invoice, payment, cheque):
            return (
                f'{INVOICES}/{invoice.id}', f'{INVOICES}/{invoice.id}/pdf', f'{INVOICES}/{invoice.id}/approval',
                f'{INVOICES}/{invoice.id}/zatca', f'{PAYMENTS}/{payment.id}', f'{PAYMENTS}/{payment.id}/approval',
                f'{CHEQUES}/{cheque.id}', f'{CHEQUES}/{cheque.id}/pdf',
            )
        with patch.object(type(self.env['ir.actions.report']), '_render_qweb_pdf', return_value=(b'%PDF-branch', 'pdf')) as render:
            for path in paths(*own):
                self.assertEqual(self.api('GET', path).status_code, 200, path)
            self.assertEqual(render.call_count, 2)
            for books in foreign:
                for path in paths(*books):
                    with self.subTest(company=books[0].company_id.name, path=path):
                        self.assertIn(self.api('GET', path).status_code, (403, 404))
            self.assertEqual(render.call_count, 2)

    def test_writes(self):
        invoice, payment, _cheque = self.books(self.branch)
        receiving, bank = self.cheque_journal(), self.later_journal('bank', '21')
        for company in self.sibling | self.company:
            foreign_invoice, _foreign_payment, foreign_cheque = records = self.books(company)
            state = [(record.state, record.write_date) for record in records]
            at_invoice, at_payment, at_cheque = (
                f'{path}/{record.id}' for path, record in zip((INVOICES, PAYMENTS, CHEQUES), records)
            )
            cheque_body = {
                **self.register_body(foreign_invoice, receiving), 'cheque_number': 'X-1', 'cheque_bank_name': 'Drawer Bank',
            }
            for method, path, body, statuses in (
                ('POST', PAYMENTS, self.register_body(foreign_invoice, bank), (403, 404, 422)),
                ('POST', CHEQUES, cheque_body, (403, 404, 422)),
                ('POST', f'{PAYMENTS}/{payment.id}/allocate', {'invoice_ids': foreign_invoice.ids}, (403, 404, 422)),
                ('POST', f'{PAYMENTS}/{payment.id}/allocate', {'payment_ids': foreign_cheque.ids}, (403, 404, 422)),
                ('POST', f'{at_payment}/allocate', {'invoice_ids': invoice.ids}, (403, 404)),
                ('POST', f'{at_payment}/cancel', {}, (403, 404)),
                ('PATCH', at_payment, {'memo': 'Taken'}, (403, 404)),
                ('POST', f'{at_cheque}/cancel', {}, (403, 404)),
                ('POST', f'{at_cheque}/mark-printed', {}, (403, 404)),
                ('POST', f'{at_cheque}/bounce', {'bounce_date': DAY, 'reason': 'Taken'}, (403, 404)),
                ('PATCH', at_invoice, {'ref': 'Taken'}, (403, 404)),
                ('POST', f'{at_invoice}/credit-note', {}, (403, 404)),
                ('POST', f'{at_invoice}/reset-to-draft', {}, (403, 404)),
            ):
                with self.subTest(company=company.name, method=method, path=path, body=body):
                    self.assert_nothing_created(method, path, body, statuses)
            self.env.invalidate_all()
            self.assertEqual([(record.state, record.write_date) for record in records], state)
            self.assertEqual(foreign_invoice.amount_residual, AMOUNT)

    def test_attachments(self):
        """No route lists, uploads or downloads the files of an invoice or a payment and ``/web/content`` is closed, so the
        fence on the records themselves is what protects them."""
        def attach(record):
            return self.env['ir.attachment'].create({
                'name': 'evidence.txt', 'raw': b'evidence', 'res_model': record._name, 'res_id': record.id,
            })
        attachments = self.env['ir.attachment'].with_user(self.branch_manager).with_context(allowed_company_ids=self.branch.ids)
        own = attach(self.books(self.branch)[0])
        self.assertEqual(attachments.browse(own.id).raw, b'evidence')
        for company in self.sibling | self.company:
            for record in self.books(company)[:2]:
                with self.subTest(company=company.name, model=record._name):
                    foreign = attach(record)
                    self.assertFalse(attachments.search([('res_model', '=', record._name), ('res_id', '=', record.id)]))
                    with self.assertRaises(AccessError):
                        attachments.browse(foreign.id).read(['raw'])
                    with self.assertRaises(AccessError):
                        attachments.create({'name': 'planted.txt', 'raw': b'x', 'res_model': record._name, 'res_id': record.id})
                    self.assertEqual(self.api('GET', f'/web/content/{foreign.id}').status_code, 404)
