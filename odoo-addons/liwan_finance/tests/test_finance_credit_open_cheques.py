# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A received customer cheque stays in the credit exposure until the bank collects it (``credit_open_cheques``)."""
from odoo import Command
from odoo.tests import tagged

from .cheque_common import CHEQUES, DAY, DEPOSITS, ChequeCase
from .common import MANAGER_PASSWORD
from odoo.addons.liwan_finance.models.account_payment_cheque import cheque_method
from odoo.addons.liwan_finance.models.credit_limit import (
    credit_verdict,
    open_cheque_exposure,
)
from odoo.addons.liwan_finance.models.finance_settings import AUDIT_ACTION

SETTINGS = '/api/v1/finance/settings'
LIMIT = 1000.0


def _partner_credit_url(partner_id):
    return f'/api/v1/finance/partners/{partner_id}/credit-limit'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceCreditOpenCheques(ChequeCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.write({'account_use_credit_limit': True})
        cls.env['ir.default'].set('res.partner', 'credit_limit', LIMIT, company_id=cls.company.id)
        cls.customer_seq = 0

    def setUp(self):
        super().setUp()
        self.customer = self.env['res.partner'].create({'name': 'Credit Cheque Customer', 'liwan_party': True})

    # --- helpers ---

    def _invoice(self, partner=None, amount=LIMIT, *, post=True, company=None, **values):
        invoice = self.env['account.move'].with_company(company or self.company).create({
            'move_type': 'out_invoice', 'partner_id': (partner or self.customer).id, 'invoice_date': '2026-10-18',
            'invoice_line_ids': [Command.create({'name': 'Credit item', 'quantity': 1, 'price_unit': amount, 'tax_ids': [Command.clear()]})],
            **values,
        })
        if post:
            invoice.action_post()
        return invoice

    def _verdict(self, partner=None, amount=1.0):
        """What posting one more invoice of ``amount`` for the customer would say."""
        draft = self._invoice(partner, amount, post=False)
        return credit_verdict(draft, operation='post')

    def _open(self, partner=None, company=None):
        return self.env['account.payment']._liwan_open_cheque_amount(partner or self.customer, company or self.company)

    def _cheque_for(self, invoice, *, amount=None, journal=None, **changes):
        return self.invoice_cheque(
            invoice, journal or self.receiving, amount=amount,
            **{'cheque_number': 'C-1', 'cheque_bank_name': 'Drawer Bank', **changes},
        )

    def _clear(self, cheque):
        batch = self.deposit(cheque)
        self.answer('POST', f'{DEPOSITS}/{batch["id"]}/validate', {})
        deposit = self.env['account.check.deposit'].browse(batch['id'])
        counterpart = deposit._liwan_deposit_counterpart()
        amount = sum(counterpart.mapped('balance'))
        matching = self.env['account.move'].with_company(self.company).create({
            'journal_id': self.bank.id, 'date': DAY, 'line_ids': [
                Command.create({'account_id': counterpart.account_id.id, 'credit': amount, 'name': 'bank match'}),
                Command.create({'account_id': self.bank.default_account_id.id, 'debit': amount, 'name': 'bank match'}),
            ],
        })
        matching.action_post()
        (counterpart | matching.line_ids.filtered(lambda line: line.account_id == counterpart.account_id)).reconcile()
        self.assertEqual(self.answer('GET', f'{CHEQUES}/{cheque["id"]}')['cheque_status'], 'cleared')
        return deposit

    def _model_cheque(self, partner, amount, company, journal, *, number='M-1'):
        payment = self.env['account.payment'].with_company(company).create({
            'liwan_is_cheque': True, 'liwan_cheque_number': number, 'liwan_cheque_bank_name': 'Drawer Bank', 'amount': amount,
            'date': DAY, 'journal_id': journal.id, 'partner_id': partner.id, 'payment_type': 'inbound', 'partner_type': 'customer',
            'payment_method_line_id': cheque_method(journal, 'inbound').id,
        })
        payment.action_post()
        return payment

    def _exposure(self, partner=None):
        partner = (partner or self.customer).with_company(self.company)
        partner.invalidate_recordset(['credit'])
        return partner.credit + self._open(partner)

    # --- the owner's example ---

    def test_post_dated_cheque_keeps_the_invoice_in_exposure_until_it_clears_then_bounces(self):
        invoice = self._invoice()
        self.assertEqual(self._verdict(), 'warn')
        cheque = self._cheque_for(invoice, maturity_date='2026-12-19')
        self.assertEqual(cheque['cheque_status'], 'in_hand')
        self.assertEqual(invoice.payment_state in ('in_payment', 'paid'), True)
        self.assertEqual(self.customer.with_company(self.company).credit, 0.0)
        self.assertEqual(self._open(), LIMIT)
        # Stock alone would free the credit: a new order of the same size would pass. Counted, it does not.
        self.assertEqual(self._verdict(amount=LIMIT), 'warn')
        self.assertEqual(self._verdict(amount=0.01), 'warn')
        # The cheque bounces: the invoice is open again and nothing is counted twice.
        self.return_cheque({'id': cheque['id']})
        self.assertEqual(self._open(), 0.0)
        self.assertEqual(self.customer.with_company(self.company).credit, LIMIT)
        self.assertEqual(self._exposure(), LIMIT)

    def test_cleared_cheque_leaves_the_exposure(self):
        invoice = self._invoice()
        cheque = self._cheque_for(invoice)
        self.assertEqual(self._verdict(), 'warn')
        self._clear(cheque)
        self.assertEqual(self._open(), 0.0)
        self.assertEqual(self._verdict(amount=LIMIT), 'allow')
        self.assertEqual(self._verdict(amount=LIMIT + 0.01), 'warn')

    def test_ignore_setting_restores_the_stock_exposure_and_count_is_the_default(self):
        invoice = self._invoice()
        self._cheque_for(invoice)
        self.assertEqual(self.settings.credit_open_cheques, 'count')
        self.assertEqual(self._verdict(amount=LIMIT), 'warn')
        self.settings.write({'credit_open_cheques': 'ignore'})
        self.assertEqual(open_cheque_exposure(self.customer, self.company), 0.0)
        self.assertEqual(self._verdict(amount=LIMIT), 'allow')
        self.settings.write({'credit_open_cheques': 'count'})
        self.assertEqual(self._verdict(amount=LIMIT), 'warn')

    def test_cheques_section_off_counts_nothing(self):
        self._cheque_for(self._invoice())
        self.assertEqual(open_cheque_exposure(self.customer, self.company), LIMIT)
        self.settings.write({'module_cheques': False})
        self.assertEqual(open_cheque_exposure(self.customer, self.company), 0.0)
        self.assertEqual(self._verdict(amount=LIMIT), 'allow')

    # --- each cheque state ---

    def test_each_cheque_state_counts_or_not(self):
        self.settings.payment_posting_mode = 'draft_then_post'
        invoice = self._invoice()
        draft = self._cheque_for(invoice)
        self.assertEqual(draft['cheque_status'], 'draft')
        self.assertEqual(self._open(), 0.0)  # the invoice is still open: the receivable carries it
        self.assertEqual(self._exposure(), LIMIT)
        posted = self.post_cheque(draft)
        self.assertEqual(posted['cheque_status'], 'in_hand')
        self.assertEqual((self._open(), self._exposure()), (LIMIT, LIMIT))
        batch = self.deposit(posted)
        self.assertEqual(self._open(), LIMIT)  # in a draft deposit
        self.answer('POST', f'{DEPOSITS}/{batch["id"]}/validate', {})
        self.assertEqual(self.answer('GET', f'{CHEQUES}/{posted["id"]}')['cheque_status'], 'deposited')
        self.assertEqual((self._open(), self._exposure()), (LIMIT, LIMIT))
        payment = self.env['account.payment'].browse(posted['id'])
        deposit = self.env['account.check.deposit'].browse(batch['id'])
        counterpart = deposit._liwan_deposit_counterpart()
        matching = self.env['account.move'].with_company(self.company).create({
            'journal_id': self.bank.id, 'date': DAY, 'line_ids': [
                Command.create({'account_id': counterpart.account_id.id, 'credit': LIMIT, 'name': 'bank match'}),
                Command.create({'account_id': self.bank.default_account_id.id, 'debit': LIMIT, 'name': 'bank match'}),
            ],
        })
        matching.action_post()
        (counterpart | matching.line_ids.filtered(lambda line: line.account_id == counterpart.account_id)).reconcile()
        self.assertEqual(payment._liwan_cheque_status(), 'cleared')
        self.assertEqual((self._open(), self._exposure()), (0.0, 0.0))

    def test_bounced_after_deposit_and_cancelled_cheques_are_not_counted_twice(self):
        invoice = self._invoice()
        cheque = self._cheque_for(invoice)
        batch = self.deposit(cheque)
        self.answer('POST', f'{DEPOSITS}/{batch["id"]}/validate', {})
        self.assertEqual(self._open(), LIMIT)
        self.return_cheque({'id': cheque['id']})
        self.assertEqual((self._open(), self._exposure()), (0.0, LIMIT))
        # A draft cheque that is cancelled never counted.
        self.settings.payment_posting_mode = 'draft_then_post'
        other = self._invoice(amount=200)
        draft = self._cheque_for(other)
        self.answer('POST', f'{CHEQUES}/{draft["id"]}/cancel', {})
        self.assertEqual((self._open(), self._exposure()), (0.0, LIMIT + 200))
        # A posted cheque that is cancelled before it is deposited reopens its invoice and leaves the count.
        posted = self.post_cheque(self._cheque_for(other, cheque_number='C-2'))
        self.assertEqual(self._open(), 200.0)
        self.answer('POST', f'{CHEQUES}/{posted["id"]}/cancel', {})
        self.assertEqual((self._open(), self._exposure()), (0.0, LIMIT + 200))

    # --- amounts ---

    def test_partial_cheque_counts_its_own_amount_not_the_invoice(self):
        invoice = self._invoice()
        self._cheque_for(invoice, amount=400)
        self.assertEqual(self.customer.with_company(self.company).credit, 600.0)
        self.assertEqual((self._open(), self._exposure()), (400.0, LIMIT))

    def test_one_cheque_settling_several_invoices_counts_once(self):
        first = self._invoice(amount=300)
        second = self._invoice(amount=500)
        body = {'invoice_ids': [first.id, second.id], 'amount': 800, 'payment_date': DAY, 'journal_id': self.receiving.id,
                'cheque_number': 'MULTI-1', 'cheque_bank_name': 'Drawer Bank'}
        self.answer('POST', CHEQUES, body, status=201)
        self.assertEqual(self.customer.with_company(self.company).credit, 0.0)
        self.assertEqual((self._open(), self._exposure()), (800.0, 800.0))

    def test_unallocated_part_is_added_back_with_the_allocated_part(self):
        invoice = self._invoice(amount=300)
        # No invoice named: the whole cheque is a credit on the receivable.
        self.answer('POST', CHEQUES, self.cheque_body(partner_id=self.customer.id, amount=500), status=201)
        self.assertEqual(self.customer.with_company(self.company).credit, 300.0 - 500.0)
        self.assertEqual((self._open(), self._exposure()), (500.0, 300.0))
        self.assertTrue(invoice.exists())

    def test_foreign_currency_counts_the_booked_company_amount(self):
        usd = self.env.ref('base.USD')
        usd.active = True
        self.env['res.currency.rate'].create({'name': DAY, 'rate': 0.25, 'currency_id': usd.id, 'company_id': self.company.id})
        account = self.env['account.account'].create({
            'code': '102097', 'name': 'USD credit checks', 'account_type': 'asset_current', 'reconcile': True,
            'company_ids': [Command.set(self.company.ids)],
        })
        journal = self.env['account.journal'].with_company(self.company).create({
            'name': 'USD cheques credit', 'code': 'CQC', 'type': 'bank', 'currency_id': usd.id, 'company_id': self.company.id,
        })
        cheque_method(journal, 'inbound').payment_account_id = account
        invoice = self._invoice(amount=100, currency_id=usd.id, invoice_date=DAY)
        cheque = self._cheque_for(invoice, journal=journal)
        payment = self.env['account.payment'].browse(cheque['id'])
        self.assertEqual(payment.currency_id, usd)
        self.assertEqual(self._open(), 400.0)
        self.assertEqual(self._open(), payment.amount_company_currency_signed)

    def test_child_contact_and_branch_cheques_group_like_the_receivable(self):
        branch = self.env['res.company'].create({'name': 'Credit Cheque Branch', 'parent_id': self.company.id})
        self._unlink_zatca(branch)
        self.env['liwan.finance.settings']._liwan_ensure(branch)
        child = self.env['res.partner'].create({'name': 'Customer Contact', 'parent_id': self.customer.id})
        stranger = self.env['res.partner'].create({'name': 'Other Customer', 'liwan_party': True})
        self._model_cheque(child, 120, self.company, self.receiving, number='K-1')
        branch_journal = self.env['account.journal'].with_company(branch)._liwan_setup_cheque_journal()
        self.env['liwan.finance.settings']._liwan_ensure(branch).write({'module_cheques': True, 'cheques_postdated': 'on'})
        self._model_cheque(self.customer, 80, branch, branch_journal, number='K-2')
        self._model_cheque(stranger, 999, self.company, self.receiving, number='K-3')
        self.assertEqual(self._open(), 200.0)
        self.assertEqual(self._open(company=branch), 200.0)
        self.assertEqual(self._open(stranger), 999.0)

    def test_query_count_does_not_grow_with_the_number_of_cheques(self):
        def measure(partner):
            self.env.invalidate_all()
            before = self.env.cr.sql_log_count
            self._open(partner)
            return self.env.cr.sql_log_count - before

        def customer(name, count, *, deposit):
            partner = self.env['res.partner'].create({'name': name, 'liwan_party': True})
            payments = self.env['account.payment']
            for index in range(count):
                payments |= self._model_cheque(partner, 10, self.company, self.receiving, number=f'{name}-{index}')
            if deposit:
                batch = self.env['account.check.deposit'].with_company(self.company).create({
                    'journal_id': self.receiving.id, 'bank_journal_id': self.bank.id, 'deposit_date': DAY,
                })
                batch._liwan_edit_batch({}, payments)
                batch.validate_deposit()
            self.assertEqual(self._open(partner), 10.0 * count)
            return partner

        self.assertEqual(measure(customer('Few in hand', 2, deposit=False)), measure(customer('Many in hand', 7, deposit=False)))
        self.assertEqual(measure(customer('Few deposited', 2, deposit=True)), measure(customer('Many deposited', 7, deposit=True)))

    # --- settings: card values, permissions, inheritance, presets, audit ---

    def _patch(self, **changes):
        current = self.api('GET', SETTINGS).json()
        return self.api('PATCH', SETTINGS, json={'revision': current['revision'], **changes})

    def test_setting_is_read_written_audited_and_validated(self):
        self.assertEqual(self.api('GET', SETTINGS).json()['credit_open_cheques'], 'count')
        result = self._patch(credit_open_cheques='ignore')
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()['credit_open_cheques'], 'ignore')
        event = self.env['liwan.finance.audit.event'].search([('action', '=', AUDIT_ACTION), ('company_id', '=', self.company.id)], order='id desc', limit=1)
        self.assertIn('credit_open_cheques: count>ignore', event.outcome)
        unchanged = self._patch(credit_open_cheques='ignore')
        self.assertEqual(unchanged.json()['revision'], result.json()['revision'])
        for bad in ('maybe', '', None, True, 1):
            self.assertEqual(self._patch(credit_open_cheques=bad).status_code, 422)
        # Mixed with another credit key in one write.
        both = self._patch(credit_open_cheques='count', credit_limit_mode='block')
        self.assertEqual((both.json()['credit_open_cheques'], both.json()['credit_limit_mode']), ('count', 'block'))

    def test_only_a_setup_manager_changes_it_and_a_new_branch_copies_it(self):
        reader = self.user_with('open_cheque_reader', ('finance.setup.read',))
        self.authenticate(reader.login, 'finance_write_pass_123')
        refused = self._patch(credit_open_cheques='ignore')
        self.assertEqual(refused.status_code, 403, refused.text)
        self.authenticate('finance_manager', MANAGER_PASSWORD)
        self.settings.write({'credit_open_cheques': 'ignore'})
        branch = self.env['res.company'].create({'name': 'Open Cheque Branch', 'parent_id': self.company.id})
        self.assertEqual(self.env['liwan.finance.settings']._liwan_row(branch).credit_open_cheques, 'ignore')
        self.settings.write({'credit_open_cheques': 'count'})
        self.assertEqual(self.env['liwan.finance.settings']._liwan_row(branch).credit_open_cheques, 'ignore')

    def test_credit_presets_carry_the_choice(self):
        presets = {item['key']: item for item in self.api('GET', f'{SETTINGS}/presets').json()['items']}
        for key in ('trading', 'contracting', 'import_distribution'):
            self.assertEqual(presets[key]['values']['credit_open_cheques'], 'count')
        self.assertNotIn('credit_open_cheques', presets['services']['values'])
        self._patch(credit_open_cheques='ignore')
        presets = {item['key']: item for item in self.api('GET', f'{SETTINGS}/presets').json()['items']}
        self.assertFalse(presets['trading']['matches'])

    # --- credit-limit API: the figure on its own ---

    def test_partner_credit_limit_api_shows_the_open_cheque_amount_to_payments_readers_only(self):
        self._cheque_for(self._invoice(amount=250))
        body = self.api('GET', _partner_credit_url(self.customer.id)).json()
        self.assertEqual(body['open_cheque_amount'], 250.0)
        self.settings.write({'credit_open_cheques': 'ignore'})
        self.assertEqual(self.api('GET', _partner_credit_url(self.customer.id)).json()['open_cheque_amount'], 0.0)
        self.settings.write({'credit_open_cheques': 'count'})
        user = self.user_with('open_cheque_no_payments', ('finance.partners.read', 'finance.setup.read'))
        self.authenticate(user.login, 'finance_write_pass_123')
        answer = self.api('GET', _partner_credit_url(self.customer.id))
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertIsNone(answer.json()['open_cheque_amount'])
