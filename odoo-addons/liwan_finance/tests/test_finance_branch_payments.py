# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A finance manager of one branch only pays through any bank or cash journal of the branch, whether or not its payment
methods name an outstanding account: the payment books the account of the shared chart, as stock does for a member of
the root company."""
import os
from types import SimpleNamespace
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from .cheque_common import CHEQUES, DAY, DEPOSITS
from .common import MANAGER_LOGIN, MANAGER_PASSWORD
from .oca_common import BANK, BANK_LINES
from .write_common import INVOICES, PASSWORD, PAYMENTS, LiwanFinanceWriteCase
from odoo.addons.account.models.account_payment import AccountPayment as StockPayment
from odoo.addons.liwan_api.tests.common import FIXTURE_DIR_ENV
from odoo.addons.liwan_finance.models.account_payment_cheque import cheque_method

ACCOUNTS = '/api/v1/finance/accounts'
JOURNALS = '/api/v1/finance/journals'
STANDALONE = f'{PAYMENTS}/standalone'
PARTNER_STATEMENT = '/api/v1/finance/reports/partner-statement'
RECEIPTS = 'account_journal_payment_debit_account_id'
DISBURSEMENTS = 'account_journal_payment_credit_account_id'
SETTINGS = '/api/v1/finance/settings'
PROCESSES = '/api/v1/finance/approval-processes'
AMOUNT = 100
# Above the approval threshold the isolation tests set; every other document stays under it.
LARGE = 10 * AMOUNT


class BranchPaymentCase(LiwanFinanceWriteCase):
    """A root company with two branches, and a finance manager who is a member of the first branch only."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # A branch user's view must never become a recorded contract fixture.
        cls.startClassPatcher(patch.dict(os.environ, {FIXTURE_DIR_ENV: ''}))
        cls.branch, cls.sibling = cls.env['res.company'].create([{
            'name': name, 'parent_id': cls.company.id, 'country_id': cls.company.country_id.id,
            'currency_id': cls.company.currency_id.id,
        } for name in ('Paying Branch', 'Sibling Branch')])
        # Stock loads a branch's chart from ``cr.precommit``, at the next flush, and that relinks the ZATCA format to its
        # journals: load it now, before the format is taken off.
        cls.env.cr.flush()
        for company in cls.branch | cls.sibling:
            cls._unlink_zatca(company)
        cls.receipts = cls.env.ref(f'account.{cls.company.id}_{RECEIPTS}')
        cls.disbursements = cls.env.ref(f'account.{cls.company.id}_{DISBURSEMENTS}')
        cls.branch_manager = cls._member('branch_payer', cls.branch, granted=cls.branch)
        cls.branch_colleague = cls._member('branch_colleague', cls.branch)
        cls.policy_admin = new_test_user(
            cls.env, login='branch_policy_admin', groups='base.group_user', company_id=cls.company.id,
            company_ids=[Command.set((cls.company | cls.branch | cls.sibling).ids)],
        )
        cls.env['liwan.access.assignment'].create({
            'user_id': cls.policy_admin.id, 'company_id': cls.company.id, 'role_id': cls.env.ref('liwan_core.role_system_admin').id,
        })

    @classmethod
    def _member(cls, login, companies, granted=None):
        """A member of ``companies`` only, working in the first one and finance manager in each of ``granted`` only."""
        user = new_test_user(
            cls.env, login=login, password=PASSWORD, name=login, groups='liwan_core.group_employee',
            company_id=companies[0].id, company_ids=[Command.set(companies.ids)],
        )
        for company in granted or ():
            cls.env['liwan.access.assignment']._liwan_access_create({
                'user_id': user.id, 'role_id': cls.env.ref('liwan_finance.role_finance_manager').id, 'company_id': company.id,
            })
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

    def document(self, company, move_type='out_invoice', post=True, amount=AMOUNT):
        journal = self._journal(company, 'sale' if move_type == 'out_invoice' else 'purchase')
        move = self.env['account.move'].with_company(company).create({
            'move_type': move_type, 'company_id': company.id, 'journal_id': journal.id, 'invoice_date': '2026-10-18',
            'partner_id': (self.partner if move_type == 'out_invoice' else self.vendor).id,
            'invoice_line_ids': [Command.create({
                'name': 'Service', 'quantity': 1, 'price_unit': amount, 'tax_ids': [Command.clear()],
            })],
        })
        if post:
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

    def assert_unavailable(self, result, field):
        """The refusal of a record id in the body that the caller cannot see, told by its message from any other 422."""
        self.assertRefused(result, 422, 'invalid', field)
        self.assertEqual(result.json()['message'], f'{field} does not reference an available record')

    def assert_nothing_created(self, path, body, status, code, field=None):
        """``POST path`` is refused with exactly this answer and leaves no payment or entry behind."""
        counts = [self.env[model].search_count([]) for model in ('account.payment', 'account.move')]
        result = self.api('POST', path, json=body)
        if code == 'invalid':
            self.assert_unavailable(result, field)
        else:
            self.assertRefused(result, status, code, field)
        self.assertEqual([self.env[model].search_count([]) for model in ('account.payment', 'account.move')], counts)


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

    def test_the_payment_books_in_the_branch_under_every_access_mode(self):
        """The manager's grant is on the branch itself, so no branch access mode gives or takes it. The parent's manager,
        whose grant reaches the branch only when the branch inherits, shows that each mode is really in force."""
        journal = self.later_journal('bank', '06')
        self._member('parent_heir', self.company | self.branch, granted=self.company)
        for mode, parent_reads in (('isolated', False), ('delegated', False), ('inherited', True)):
            self.set_branch_access(mode)
            with self.subTest(mode=mode):
                self.authenticate('branch_payer', PASSWORD)
                move = self.document(self.branch)
                self.assert_booked(self.api('POST', PAYMENTS, json=self.register_body(move, journal)), self.branch, self.receipts)
                self.assert_booked(self.api('POST', STANDALONE, json=self.standalone_body(journal)), self.branch, self.receipts)
                self.authenticate('parent_heir', PASSWORD)
                self.assertEqual(self.api('GET', f'{INVOICES}/{move.id}').status_code, 200 if parent_reads else 404)

    def test_the_bank_of_another_company_is_refused(self):
        for company in self.sibling | self.company:
            foreign = self._journal(company, 'bank')
            with self.subTest(bank_of=company.name):
                body = self.register_body(self.document(self.branch), foreign)
                self.assert_nothing_created(PAYMENTS, body, 422, 'invalid', 'journal_id')
                self.assert_nothing_created(STANDALONE, self.standalone_body(foreign), 422, 'invalid', 'journal_id')

    def test_a_member_without_a_finance_grant_is_refused(self):
        journal = self.later_journal('bank', '05')
        requests = (PAYMENTS, self.register_body(self.document(self.branch), journal)), (STANDALONE, self.standalone_body(journal))
        self.authenticate('branch_colleague', PASSWORD)
        for path, body in requests:
            self.assert_nothing_created(path, body, 403, 'forbidden')
        self.authenticate('branch_payer', PASSWORD)
        for path, body in requests:
            self.assert_booked(self.api('POST', path, json=body), self.branch, self.receipts)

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
        cls.env['liwan.finance.settings']._liwan_ensure(cls.branch).module_cheques = True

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
        self.assert_nothing_created(CHEQUES, body, 422, 'cheque_account_not_reconcilable', 'journal_id')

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
    """The branch manager reaches his own invoices, payments, cheques and deposits, and none of the sibling branch or of
    the root company. Each request is first sent for his own records, so a foreign refusal comes from the company fence and
    not from a section, a capability or a state."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for company in cls.company | cls.branch | cls.sibling:
            cls.env['liwan.finance.settings']._liwan_ensure(company).write({'module_cheques': True, 'module_approvals': True})

    def setUp(self):
        super().setUp()
        renderer = patch.object(type(self.env['ir.actions.report']), '_render_qweb_pdf', return_value=(b'%PDF-branch', 'pdf'))
        renderer.start()
        self.addCleanup(renderer.stop)

    def payment(self, journal, payment_type='inbound', post=True, **values):
        payment = self.env['account.payment'].with_company(journal.company_id).create({
            'payment_type': payment_type, 'partner_type': 'customer', 'partner_id': self.partner.id, 'amount': AMOUNT,
            'date': DAY, 'journal_id': journal.id, **values,
        })
        if post:
            payment.action_post()
        return payment

    def require_approval(self):
        """The root company, whose policy its branches follow, asks for an approval above the threshold."""
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        kinds = ('customer_invoice', 'payment')
        for kind in kinds:
            self.answer('POST', f'{PROCESSES}/{kind}/default', {'revision': self.answer('GET', SETTINGS)['revision']}, status=201)
        self.answer('PATCH', SETTINGS, {
            'revision': self.answer('GET', SETTINGS)['revision'], 'payment_posting_mode': 'draft_then_post',
            'policy': {kind: {'approval': 'above_threshold', 'threshold': 2 * AMOUNT} for kind in kinds},
        })
        self.authenticate('branch_payer', PASSWORD)

    def received_cheque(self, receiving, number):
        return self.payment(
            receiving, liwan_is_cheque=True, liwan_cheque_number=number, liwan_cheque_bank_name='Drawer Bank',
            payment_method_line_id=cheque_method(receiving, 'inbound').id,
        )

    def draft_deposit(self, receiving, bank):
        return self.env['account.check.deposit'].with_company(bank.company_id).create({
            'journal_id': receiving.id, 'bank_journal_id': bank.id, 'company_id': bank.company_id.id, 'deposit_date': DAY,
        })

    def books(self, company):
        """The records of ``company`` that ``requests`` names, each in the state its request needs."""
        bank = self._journal(company, 'bank')
        receiving = self.env['account.journal'].with_company(company)._liwan_setup_cheque_journal()
        bank.set_bank_account('11100023456')
        cheque_method(bank, 'inbound').payment_account_id = self.receipts
        issued = {
            'payment_type': 'outbound', 'partner_type': 'supplier', 'partner_id': self.vendor.id,
            'payment_method_line_id': cheque_method(bank, 'outbound').id,
        }
        received, *loose = (self.received_cheque(receiving, number) for number in ('IN-1', 'IN-2', 'IN-3'))
        deposit = self.draft_deposit(receiving, bank)
        deposit._liwan_edit_batch({}, received)
        return SimpleNamespace(
            bank=bank, receiving=receiving, received=received, loose=self.env['account.payment'].union(*loose), deposit=deposit,
            invoices=self.env['account.move'].union(*(self.document(company) for _index in range(3))),
            draft=self.document(company, post=False), unwanted=self.document(company, post=False),
            payment=self.payment(bank), refund=self.payment(bank, 'outbound'), draft_payment=self.payment(bank, post=False),
            cheque=self.payment(bank, check_number='00051', **issued),
            draft_cheque=self.payment(bank, check_number='00052', post=False, **issued),
        )

    def approvals(self, books, maker):
        """``{route: documents}``: an invoice and a payment to submit, then one of each submitted to approve, to reject and
        to withdraw. A requester never decides his own request and only he withdraws it, so ``maker`` submits them all
        except the one the branch manager withdraws in his own branch."""
        company = books.bank.company_id
        requests = self.env['liwan.operation.request'].with_context(
            allowed_company_ids=company.ids, liwan_pinned_company_ids=company.ids,
        )
        withdrawer = self.branch_manager if company == self.branch else maker
        documents = {
            INVOICES: self.env['account.move'].union(*(self.document(company, post=False, amount=LARGE) for _index in range(4))),
            PAYMENTS: self.env['account.payment'].union(*(self.payment(books.bank, post=False, amount=LARGE) for _index in range(4))),
        }
        for records in documents.values():
            for record, requester in zip(records[1:], (maker, maker, withdrawer)):
                submission = requests.with_user(requester)
                submission._liwan_submit_finance(record.with_env(submission.env), record.liwan_control_revision)
        return documents

    def counterparts(self, books):
        """Fresh open records of the manager, to settle or deposit the records of a company against."""
        return SimpleNamespace(
            invoice=self.document(books.bank.company_id), credit=self.payment(books.bank, amount=2 * AMOUNT),
            deposit=self.draft_deposit(books.receiving, books.bank), bank=books.bank, receiving=books.receiving,
        )

    def requests(self, books, mine):
        """``(method, path, body, answer, field)`` of the routes under ``/invoices``, ``/payments`` and ``/cheques`` that take
        the id of a record of ``books``. ``answer`` is what the manager gets when the record is his own: a status, or a status
        and a refusal code where the fixture cannot succeed (no journal is onboarded with ZATCA). ``field`` is the body field
        naming the record, none when the path or ``invoice_id`` names it. ``mine`` are the manager's ``counterparts``. The
        order lets each request succeed."""
        def at(route, record, action=''):
            return f'{route}/{record.id}{action}'

        def decision(record, **values):
            request = record.liwan_approval_request_id
            return {'request_id': request.id, 'revision': request.revision, **values}

        paid, by_cheque, allocated = books.invoices
        to_batch, to_deposit = books.loose
        cheque = {'cheque_number': 'IN-9', 'cheque_bank_name': 'Drawer Bank'}
        batch = {'journal_id': mine.receiving.id, 'bank_journal_id': mine.bank.id, 'deposit_date': DAY}
        preview = {
            'invoice_id': books.draft.id, 'move_type': 'out_invoice', 'partner_id': self.partner.id,
            'lines': [{'name': 'Service', 'quantity': 1, 'price_unit': AMOUNT, 'tax_ids': []}],
        }
        not_zatca = (422, 'zatca_not_applicable')
        return (
            *(('GET', path, None, 200, None) for path in (
                at(INVOICES, paid), at(INVOICES, paid, '/pdf'), at(INVOICES, paid, '/approval'), at(INVOICES, paid, '/zatca'),
                at(PAYMENTS, books.payment), at(PAYMENTS, books.payment, '/approval'), at(PAYMENTS, books.cheque),
                at(CHEQUES, books.cheque), at(CHEQUES, books.cheque, '/pdf'), at(DEPOSITS, books.deposit), at(DEPOSITS, books.deposit, '/pdf'),
            )),
            *(('POST', at(INVOICES, paid, action), {}, not_zatca, None) for action in ('/zatca/submit', '/zatca/retry')),
            ('POST', f'{INVOICES}/tax-preview', preview, 200, None),
            ('POST', f'{PAYMENTS}/withholding-preview', self.register_body(paid, books.bank), 200, 'invoice_ids'),
            ('POST', PAYMENTS, self.register_body(paid, books.bank), 201, 'invoice_ids'),
            ('POST', CHEQUES, {**self.register_body(by_cheque, books.receiving), **cheque}, 201, 'invoice_ids'),
            ('POST', at(PAYMENTS, mine.credit, '/allocate'), {'invoice_ids': allocated.ids}, 200, 'invoice_ids'),
            ('POST', at(PAYMENTS, mine.credit, '/allocate'), {'payment_ids': books.refund.ids}, 200, 'payment_ids'),
            ('POST', at(PAYMENTS, books.payment, '/allocate'), {'invoice_ids': mine.invoice.ids}, 200, None),
            ('POST', at(PAYMENTS, books.payment, '/unallocate'), {}, 200, None),
            ('PATCH', at(PAYMENTS, books.draft_payment), {'memo': 'Taken'}, 200, None),
            *(('POST', at(PAYMENTS, books.draft_payment, action), {}, 200, None) for action in ('/post', '/cancel', '/reset-to-draft')),
            ('PATCH', at(CHEQUES, books.draft_cheque), {'memo': 'Taken'}, 200, None),
            *(('POST', at(CHEQUES, books.draft_cheque, action), {}, 200, None)
              for action in ('/post', '/mark-printed', '/cancel', '/reset-to-draft')),
            ('POST', at(CHEQUES, books.cheque, '/bounce'), {'bounce_date': DAY, 'reason': 'Taken'}, 200, None),
            ('PATCH', at(DEPOSITS, mine.deposit), {'cheque_ids': to_batch.ids}, 200, 'cheque_ids'),
            ('POST', DEPOSITS, {**batch, 'cheque_ids': to_deposit.ids}, 201, 'cheque_ids'),
            ('PATCH', at(DEPOSITS, books.deposit), {'deposit_date': '2026-10-20'}, 200, None),
            *(('POST', at(DEPOSITS, books.deposit, action), {}, 200, None) for action in ('/validate', '/reset-to-draft')),
            ('DELETE', at(DEPOSITS, books.deposit), None, 204, None),
            ('PATCH', at(INVOICES, books.draft), {'ref': 'Taken'}, 200, None),
            ('PUT', at(INVOICES, books.draft, '/schedule'), {'auto_post': 'at_date', 'until': None}, 200, None),
            ('DELETE', at(INVOICES, books.draft, '/schedule'), None, 200, None),
            *(('POST', at(INVOICES, books.draft, action), {}, 200, None) for action in ('/post', '/reset-to-draft', '/cancel')),
            ('DELETE', at(INVOICES, books.unwanted), None, 204, None),
            ('POST', at(INVOICES, allocated, '/credit-note'), {}, 201, None),
            ('POST', at(INVOICES, allocated, '/debit-note'), {'copy_lines': True}, 201, None),
            *(('POST', at(route, record, f'/approval/{action}'), body, answer, None)
              for route, (fresh, approved, rejected, withdrawn) in books.approvals.items()
              for record, action, body, answer in (
                  (fresh, 'submit', {'document_revision': fresh.liwan_control_revision}, 201),
                  (approved, 'approve', decision(approved), 200),
                  (rejected, 'reject', decision(rejected, comment='Taken'), 200),
                  (withdrawn, 'withdraw', decision(withdrawn, reason='Taken'), 200),
              )),
        )

    def contents(self, books, mine):
        """What the writes of ``requests`` change on ``books`` and on ``mine``, and how many documents exist at all."""
        self.env.invalidate_all()
        moves = books.invoices | books.draft | books.unwanted | mine.invoice | books.approvals[INVOICES]
        cheques = books.received | books.loose
        payments = (books.payment | books.refund | books.draft_payment | books.cheque | books.draft_cheque | cheques | mine.credit
                    | books.approvals[PAYMENTS])
        return (
            moves.read(['state', 'ref', 'amount_residual', 'payment_state', 'auto_post', 'liwan_approval_request_id']),
            payments.read(['state', 'memo', 'is_sent', 'is_reconciled', 'liwan_cheque_bounce_date', 'liwan_approval_request_id']),
            cheques.move_id.line_ids.read(['check_deposit_id']),
            (moves.liwan_approval_request_id | payments.liwan_approval_request_id).read(['state', 'revision']),
            (books.deposit | mine.deposit).read(['state', 'deposit_date', 'check_payment_ids']),
            [self.env[model].search_count([]) for model in (
                'account.move', 'account.payment', 'account.check.deposit', 'liwan.operation.request')],
        )

    def test_routes_serve_own_records_and_refuse_foreign_ones(self):
        companies = self.branch | self.sibling | self.company
        maker = self._member('approval_maker', companies, granted=companies)
        self._member('approval_reviewer', companies, granted=companies)
        self.require_approval()
        own, *foreign = (self.books(company) for company in companies)
        for books in (own, *foreign):
            books.approvals = self.approvals(books, maker)
        for method, path, body, answer, _field in self.requests(own, self.counterparts(own)):
            result = self.api(method, path, json=body)
            if isinstance(answer, tuple):
                self.assertRefused(result, *answer)
            else:
                self.assertEqual(result.status_code, answer, f'{method} {path}: {result.text}')

        # Open again, so that only the fence stands between them and the foreign records.
        mine = self.counterparts(own)
        for mode in ('isolated', 'delegated', 'inherited'):
            self.set_branch_access(mode)
            for books in foreign:
                before = self.contents(books, mine)
                for method, path, body, _answer, field in self.requests(books, mine):
                    with self.subTest(mode=mode, company=books.bank.company_id.name, method=method, path=path, field=field):
                        result = self.api(method, path, json=body)
                        if field:
                            self.assert_unavailable(result, field)
                        else:
                            self.assertRefused(result, 404, 'not_found')
                self.assertEqual(self.contents(books, mine), before)

    def test_lists_and_totals_hold_own_records_only(self):
        def totals():
            return [self.answer('GET', path) for path in (f'{INVOICES}/summary', f'{CHEQUES}/summary', *(
                f'{PARTNER_STATEMENT}?type=outstanding&date_to=2026-12-31&partner_id={partner.id}&kind={kind}'
                for partner, kind in ((self.partner, 'receivable'), (self.vendor, 'payable'))
            ))]

        def listed(books):
            cheques = books.cheque | books.draft_cheque | books.received | books.loose
            payments = cheques | books.payment | books.refund | books.draft_payment
            return (INVOICES, books.invoices | books.draft), (PAYMENTS, payments), (CHEQUES, cheques), (DEPOSITS, books.deposit)

        empty = totals()
        own = self.books(self.branch)
        before = totals()
        for nothing, something in zip(empty, before):
            self.assertNotEqual(nothing, something)
        foreign = [self.books(company) for company in self.sibling | self.company]
        self.assertEqual(totals(), before)
        others = [dict(listed(books)) for books in foreign]
        for path, records in listed(own):
            with self.subTest(path=path):
                found = {item['id'] for item in self.answer('GET', f'{path}?limit=100')['items']}
                self.assertLessEqual(set(records.ids), found)
                for books in others:
                    self.assertFalse(found & set(books[path].ids))

    def test_attachments(self):
        """No route lists, uploads or downloads the files of an invoice or a payment, so what protects them is the fence on
        the records: the ORM gives the manager the files of his own records and refuses those of the others."""
        attachments = self.env['ir.attachment'].with_user(self.branch_manager).with_context(allowed_company_ids=self.branch.ids)

        def values(record):
            return {'name': 'evidence.txt', 'raw': b'evidence', 'res_model': record._name, 'res_id': record.id}

        for company in self.branch | self.sibling | self.company:
            for record in (self.document(company), self.payment(self._journal(company, 'bank'))):
                with self.subTest(company=company.name, model=record._name):
                    evidence = self.env['ir.attachment'].create(values(record))
                    found = attachments.search([('res_model', '=', record._name), ('res_id', '=', record.id)])
                    if company == self.branch:
                        self.assertIn(evidence, found)
                        self.assertEqual(attachments.browse(evidence.id).raw, b'evidence')
                        self.assertTrue(attachments.create(values(record)))
                        continue
                    self.assertFalse(found)
                    with self.assertRaises(AccessError):
                        attachments.browse(evidence.id).read(['raw'])
                    with self.assertRaises(AccessError):
                        attachments.create(values(record))
