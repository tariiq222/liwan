# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A received customer cheque stays in the credit exposure until the bank collects it (``credit_open_cheques``)."""
from unittest.mock import patch

from odoo import Command
from odoo.tests import new_test_user, tagged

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
        values = {
            'liwan_is_cheque': True, 'liwan_cheque_number': number, 'liwan_cheque_bank_name': 'Drawer Bank', 'amount': amount,
            'date': DAY, 'journal_id': journal.id, 'partner_id': partner.id, 'payment_type': 'inbound', 'partner_type': 'customer',
            'payment_method_line_id': cheque_method(journal, 'inbound').id,
        }
        payment = self.env['account.payment'].with_company(company).create(values)
        payment.action_post()
        return payment

    def _settle(self, invoice, payment):
        """Reconcile the cheque's receivable line with ``invoice`` as the cheque route does (a contact's cheque too)."""
        lines = (invoice.line_ids | payment.move_id.line_ids).filtered(lambda line: line.account_id.account_type == 'asset_receivable')
        lines.reconcile()

    def _credit(self, partner=None):
        partner = (partner or self.customer).with_company(self.company)
        partner.invalidate_recordset(['credit'])
        return partner.credit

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

    def test_branch_cheques_group_with_the_main_company_and_a_stranger_stays_out(self):
        branch = self.env['res.company'].create({'name': 'Credit Cheque Branch', 'parent_id': self.company.id})
        self._unlink_zatca(branch)
        self.env['liwan.finance.settings']._liwan_ensure(branch)
        stranger = self.env['res.partner'].create({'name': 'Other Customer', 'liwan_party': True})
        branch_journal = self.env['account.journal'].with_company(branch)._liwan_setup_cheque_journal()
        self.env['liwan.finance.settings']._liwan_ensure(branch).write({'module_cheques': True, 'cheques_postdated': 'on'})
        self._model_cheque(self.customer, 120, self.company, self.receiving, number='K-1')
        self._model_cheque(self.customer, 80, branch, branch_journal, number='K-2')
        self._model_cheque(stranger, 999, self.company, self.receiving, number='K-3')
        self.assertEqual(self._open(), 200.0)
        self.assertEqual(self._open(company=branch), 200.0)
        self.assertEqual(self._open(stranger), 999.0)

    def test_the_cheques_section_is_judged_by_each_cheques_own_company(self):
        branch = self.env['res.company'].create({'name': 'Credit Cheque Branch Off', 'parent_id': self.company.id})
        self._unlink_zatca(branch)
        branch_settings = self.env['liwan.finance.settings']._liwan_ensure(branch)
        branch_journal = self.env['account.journal'].with_company(branch)._liwan_setup_cheque_journal()
        branch_settings.write({'module_cheques': True, 'cheques_postdated': 'on'})
        self._model_cheque(self.customer, 120, self.company, self.receiving, number='B-1')
        self._model_cheque(self.customer, 80, branch, branch_journal, number='B-2')
        self.assertEqual(self._open(), 200.0)
        branch_settings.write({'module_cheques': False})
        self.assertEqual(self._open(), 120.0)
        self.assertEqual(self._open(company=branch), 120.0)
        self.settings.write({'module_cheques': False})
        branch_settings.write({'module_cheques': True})
        self.assertEqual(self._open(), 80.0)

    # --- what the cheque took out of the customer's credit ---

    def test_a_contacts_unallocated_cheque_never_lowered_the_credit_so_it_adds_nothing(self):
        contact = self.env['res.partner'].create({'name': 'Customer Contact', 'parent_id': self.customer.id})
        self._model_cheque(contact, 120, self.company, self.receiving, number='U-1')
        self.assertEqual(self._credit(), 0.0)
        self.assertEqual((self._open(), self._exposure()), (0.0, 0.0))
        self.assertEqual(self._verdict(amount=LIMIT), 'allow')

    def test_a_contacts_partly_allocated_cheque_adds_back_only_the_reconciled_part(self):
        contact = self.env['res.partner'].create({'name': 'Customer Contact', 'parent_id': self.customer.id})
        invoice = self._invoice(amount=300)
        cheque = self._model_cheque(contact, 500, self.company, self.receiving, number='P-1')
        self._settle(invoice, cheque)
        self.assertEqual(self._credit(), 0.0)  # the invoice closed; the contact's 200 left over is not the customer's credit
        self.assertEqual((self._open(), self._exposure()), (300.0, 300.0))

    def test_a_contacts_fully_allocated_cheque_and_an_archived_contact_count_their_invoices(self):
        contact = self.env['res.partner'].create({'name': 'Customer Contact', 'parent_id': self.customer.id})
        invoice = self._invoice(amount=300)
        cheque = self._model_cheque(contact, 300, self.company, self.receiving, number='A-1')
        self._settle(invoice, cheque)
        self.assertEqual((self._open(), self._exposure()), (300.0, 300.0))
        contact.active = False
        self.assertEqual((self._open(), self._exposure()), (300.0, 300.0))

    def test_the_customers_own_partly_allocated_cheque_adds_back_its_whole_amount(self):
        invoice = self._invoice(amount=300)
        cheque = self._model_cheque(self.customer, 500, self.company, self.receiving, number='O-1')
        self._settle(invoice, cheque)
        self.assertEqual(self._credit(), -200.0)
        self.assertEqual((self._open(), self._exposure()), (500.0, 300.0))

    def test_an_early_payment_discount_keeps_the_whole_invoice_in_the_exposure(self):
        term = self.env['account.payment.term'].create({
            'name': '2/10 net 30', 'early_discount': True, 'discount_percentage': 2.0, 'discount_days': 10,
            'line_ids': [Command.create({'value': 'percent', 'value_amount': 100.0, 'delay_type': 'days_after', 'nb_days': 30})],
        })
        invoice = self._invoice(amount=1000, invoice_payment_term_id=term.id)
        cheque = self._cheque_for(invoice, amount=980)
        payment = self.env['account.payment'].browse(cheque['id'])
        self.assertEqual(sum(payment.move_id.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable').mapped('balance')), -1000.0)
        self.assertEqual(self._credit(), 0.0)
        self.assertEqual((self._open(), self._exposure()), (1000.0, 1000.0))

    def test_a_contacts_foreign_currency_cheque_counts_its_booked_reconciled_part(self):
        usd = self.env.ref('base.USD')
        usd.active = True
        self.env['res.currency.rate'].create({'name': DAY, 'rate': 0.25, 'currency_id': usd.id, 'company_id': self.company.id})
        account = self.env['account.account'].create({
            'code': '102096', 'name': 'USD contact checks', 'account_type': 'asset_current', 'reconcile': True,
            'company_ids': [Command.set(self.company.ids)],
        })
        journal = self.env['account.journal'].with_company(self.company).create({
            'name': 'USD cheques contact', 'code': 'CQD', 'type': 'bank', 'currency_id': usd.id, 'company_id': self.company.id,
        })
        cheque_method(journal, 'inbound').payment_account_id = account
        contact = self.env['res.partner'].create({'name': 'Customer Contact USD', 'parent_id': self.customer.id})
        unallocated = self._model_cheque(contact, 100, self.company, journal, number='X-1')
        self.assertEqual(unallocated.currency_id, usd)
        self.assertEqual(self._open(), 0.0)
        invoice = self._invoice(amount=50, currency_id=usd.id, invoice_date=DAY)
        self._settle(invoice, unallocated)
        self.assertEqual(self._open(), 200.0)  # 50 USD of the 100 USD cheque at the booked 4 SAR per USD

    # --- the amount is what left the customer's credit, whatever the rate and the partner ---

    def _usd_cheque_journal(self, code):
        usd = self.env.ref('base.USD')
        usd.active = True
        account = self.env['account.account'].create({
            'code': f'1020{code}', 'name': f'USD exact {code}', 'account_type': 'asset_current', 'reconcile': True,
            'company_ids': [Command.set(self.company.ids)],
        })
        journal = self.env['account.journal'].with_company(self.company).create({
            'name': f'USD cheques {code}', 'code': f'X{code}', 'type': 'bank', 'currency_id': usd.id, 'company_id': self.company.id,
        })
        cheque_method(journal, 'inbound').payment_account_id = account
        return usd, journal

    def _set_rate(self, usd, day, sar_per_usd):
        rate = self.env['res.currency.rate'].search([('name', '=', day), ('currency_id', '=', usd.id), ('company_id', '=', self.company.id)])
        values = {'name': day, 'rate': 1 / sar_per_usd, 'currency_id': usd.id, 'company_id': self.company.id}
        rate.write(values) if rate else rate.create(values)

    def _assert_exact_then_bounce(self, cheque, before, partner):
        """Credit plus the added amount is the credit before the cheque, and a bounce gives that credit back."""
        self.assertAlmostEqual(self._credit(partner) + self._open(partner), before, places=2)
        self.return_cheque({'id': cheque['id'] if isinstance(cheque, dict) else cheque.id})
        self.assertEqual(self._open(partner), 0.0)
        self.assertAlmostEqual(self._credit(partner), before, places=2)

    def _foreign_case(self, code, cheque_rate, paid):
        usd, journal = self._usd_cheque_journal(code)
        self._set_rate(usd, '2026-10-18', 4.0)
        self._set_rate(usd, DAY, cheque_rate)
        partner = self.env['res.partner'].create({'name': f'Rate {code} {cheque_rate}', 'liwan_party': True})
        invoice = self._invoice(partner, 100, currency_id=usd.id, invoice_date='2026-10-18')
        before = self._credit(partner)
        self.assertEqual(before, 400.0)
        cheque = self._cheque_for(invoice, journal=journal, amount=paid)
        self.assertEqual(self.env['account.payment'].browse(cheque['id']).currency_id, usd)
        return cheque, before, partner

    def test_a_higher_cheque_rate_adds_back_only_what_the_invoice_gave_up(self):
        cheque, before, partner = self._foreign_case('81', 4.2, 100)
        self.assertEqual(self._credit(partner), 0.0)
        self.assertEqual(self._open(partner), 400.0)  # the 420 booked for the cheque includes 20 of exchange difference
        self._assert_exact_then_bounce(cheque, before, partner)

    def test_a_lower_cheque_rate_adds_back_the_invoice_part_closed_by_the_exchange_entry(self):
        cheque, before, partner = self._foreign_case('82', 3.8, 100)
        self.assertEqual(self._credit(partner), 0.0)
        self.assertEqual(self._open(partner), 400.0)  # 380 reconciled plus 20 the exchange entry closed on the invoice
        self._assert_exact_then_bounce(cheque, before, partner)

    def test_a_partly_paid_foreign_invoice_is_exact_at_a_higher_and_a_lower_rate(self):
        for code, rate in (('83', 4.2), ('84', 3.8)):
            cheque, before, partner = self._foreign_case(code, rate, 40)
            self.assertEqual(self._credit(partner), 240.0)
            self.assertEqual(self._open(partner), 160.0)
            self._assert_exact_then_bounce(cheque, before, partner)

    def test_a_contacts_cheque_against_the_contacts_own_debit_adds_nothing(self):
        contact = self.env['res.partner'].create({'name': 'Customer Contact Own Debit', 'parent_id': self.customer.id})
        self._invoice(amount=200)
        # An invoice is booked on the commercial party; a manual entry keeps the contact on its receivable line.
        receivable = self.customer.with_company(self.company).property_account_receivable_id
        income = self.env['account.account'].search([('account_type', '=', 'income'), ('company_ids', 'in', self.company.id)], limit=1)
        contact_debit = self.env['account.move'].with_company(self.company).create({
            'move_type': 'entry', 'date': '2026-10-18', 'line_ids': [
                Command.create({'account_id': receivable.id, 'partner_id': contact.id, 'debit': 300, 'name': 'contact debit'}),
                Command.create({'account_id': income.id, 'credit': 300, 'name': 'contact debit'}),
            ],
        })
        contact_debit.action_post()
        before = self._credit()
        self.assertEqual(before, 200.0)
        cheque = self._model_cheque(contact, 500, self.company, self.receiving, number='D-1')
        self._settle(contact_debit, cheque)
        self.assertEqual(self._open(), 0.0)  # nothing the customer owed was settled
        self._assert_exact_then_bounce(cheque, before, self.customer)

    def _receivable_lines(self, *records):
        lines = self.env['account.move.line']
        for record in records:
            lines |= record.line_ids if record._name == 'account.move' else record.move_id.line_ids
        return lines.filtered(lambda line: line.account_id.account_type == 'asset_receivable')

    def _shared_batch(self, code, *, other_day):
        """One reconciliation of a 200 USD invoice (4.00) with the cheque (3.80, on DAY) and another payment at 4.00.

        Stock reconciles the lines by date, so the earlier of the two payments takes the first partial, and that
        partial takes the invoice's exchange entry.
        """
        usd, journal = self._usd_cheque_journal(code)
        for day, rate in (('2026-10-18', 4.0), (DAY, 3.8), ('2026-10-20', 4.0)):
            self._set_rate(usd, day, rate)
        partner = self.env['res.partner'].create({'name': f'Shared batch {code}', 'liwan_party': True})
        invoice = self._invoice(partner, 200, currency_id=usd.id, invoice_date='2026-10-18')
        cheque = self._model_cheque(partner, 100, self.company, journal, number=f'S{code}')
        other = self.env['account.payment'].with_company(self.company).create({
            'amount': 100, 'date': other_day, 'journal_id': journal.id, 'partner_id': partner.id, 'payment_type': 'inbound',
            'partner_type': 'customer', 'payment_method_line_id': cheque_method(journal, 'inbound').id,
        })
        other.action_post()
        self.assertEqual(cheque.currency_id, usd)
        self._receivable_lines(invoice, cheque, other).reconcile()
        cheque_line = self._receivable_lines(cheque)
        attached = bool((cheque_line.matched_debit_ids | cheque_line.matched_credit_ids).exchange_move_id)
        return cheque, partner, attached

    def test_a_cheque_in_a_batch_with_another_payment_adds_back_what_its_bounce_reopens(self):
        """Stock hangs the invoice's exchange entry on one partial of the batch: the cheque's or the other payment's."""
        results = {}
        for code, other_day in (('85', '2026-10-20'), ('86', '2026-10-18')):
            cheque, partner, attached = self._shared_batch(code, other_day=other_day)
            credit, added = self._credit(partner), self._open(partner)
            self.assertEqual(credit, 0.0)
            self.return_cheque({'id': cheque.id})
            reopened = self._credit(partner) - credit
            self.assertAlmostEqual(added, reopened, places=2)
            self.assertEqual(self._open(partner), 0.0)
            results[attached] = added
        # With the entry on the cheque's partial a bounce reverses it too (400); on the other payment's it stays (380).
        self.assertEqual(results, {True: 400.0, False: 380.0})

    def test_one_cheque_settling_several_foreign_invoices_at_mixed_rates_is_exact(self):
        usd, journal = self._usd_cheque_journal('87')
        for day, rate in (('2026-10-16', 4.0), ('2026-10-17', 4.4), (DAY, 4.2)):
            self._set_rate(usd, day, rate)
        partner = self.env['res.partner'].create({'name': 'Mixed rates', 'liwan_party': True})
        cheaper = self._invoice(partner, 100, currency_id=usd.id, invoice_date='2026-10-16')
        dearer = self._invoice(partner, 100, currency_id=usd.id, invoice_date='2026-10-17')
        before = self._credit(partner)
        self.assertEqual(before, 840.0)
        cheque = self._model_cheque(partner, 200, self.company, journal, number='MX-1')
        self._receivable_lines(cheaper, dearer, cheque).reconcile()
        self.assertEqual(self._credit(partner), 0.0)
        self.assertEqual(self._open(partner), 840.0)  # 420 booked above the first invoice and 440 on the second
        self._assert_exact_then_bounce(cheque, before, partner)

    def test_a_cleared_cheque_on_the_same_invoice_is_not_counted_with_the_open_one(self):
        invoice = self._invoice()
        self._clear(self._cheque_for(invoice, amount=400))
        self.assertEqual((self._credit(), self._open()), (600.0, 0.0))
        second = self._cheque_for(invoice, amount=600, cheque_number='C-2')
        self.assertEqual((self._credit(), self._open()), (0.0, 600.0))
        self._assert_exact_then_bounce(second, 600.0, self.customer)

    def test_a_bounced_cheque_on_the_same_foreign_invoice_is_not_counted_with_the_open_one(self):
        usd, journal = self._usd_cheque_journal('88')
        self._set_rate(usd, '2026-10-18', 4.0)
        self._set_rate(usd, DAY, 4.2)
        partner = self.env['res.partner'].create({'name': 'Two cheques foreign', 'liwan_party': True})
        invoice = self._invoice(partner, 100, currency_id=usd.id, invoice_date='2026-10-18')
        first = self._cheque_for(invoice, journal=journal, amount=40)
        self.return_cheque({'id': first['id']})
        self.assertEqual((self._credit(partner), self._open(partner)), (400.0, 0.0))
        self._set_rate(usd, DAY, 3.8)  # the second cheque is booked at a lower rate than the first
        second = self._cheque_for(invoice, journal=journal, amount=60, cheque_number='C-2')
        self.assertEqual(self._credit(partner), 160.0)
        self.assertEqual(self._open(partner), 240.0)
        self._assert_exact_then_bounce(second, 400.0, partner)

    # --- cleared history, partial bank matching ---

    def test_cleared_history_is_not_loaded_again_and_again(self):
        def checked_after(history):
            partner = self.env['res.partner'].create({'name': f'History {history}', 'liwan_party': True})
            for index in range(history):
                self._clear({'id': self._model_cheque(partner, 10, self.company, self.receiving, number=f'H{history}-{index}').id})
            self._model_cheque(partner, 25, self.company, self.receiving, number=f'H{history}-open')
            seen = []
            original = type(self.env['account.payment'])._liwan_cheque_status

            def spy(record):
                seen.append(record.id)
                return original(record)

            with patch.object(type(self.env['account.payment']), '_liwan_cheque_status', spy):
                self.assertEqual(self._open(partner), 25.0)
            return len(seen)

        self.assertEqual(checked_after(1), checked_after(3))
        self.assertEqual(checked_after(3), 1)

    def test_a_partly_matched_batch_deposit_keeps_all_its_cheques_counted(self):
        payments = self.env['account.payment']
        for index in range(2):
            payments |= self._model_cheque(self.customer, 100, self.company, self.receiving, number=f'BD-{index}')
        batch = self.env['account.check.deposit'].with_company(self.company).create({
            'journal_id': self.receiving.id, 'bank_journal_id': self.bank.id, 'deposit_date': DAY,
        })
        batch._liwan_edit_batch({}, payments)
        batch.validate_deposit()
        counterpart = batch._liwan_deposit_counterpart()
        matching = self.env['account.move'].with_company(self.company).create({
            'journal_id': self.bank.id, 'date': DAY, 'line_ids': [
                Command.create({'account_id': counterpart.account_id.id, 'credit': 120, 'name': 'part of the deposit'}),
                Command.create({'account_id': self.bank.default_account_id.id, 'debit': 120, 'name': 'part of the deposit'}),
            ],
        })
        matching.action_post()
        (counterpart | matching.line_ids.filtered(lambda line: line.account_id == counterpart.account_id)).reconcile()
        self.assertEqual({payment._liwan_cheque_status() for payment in payments}, {'deposited'})
        self.assertEqual(self._open(), 200.0)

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

    def _reader(self, login, company, caps, *, companies=None):
        user = new_test_user(
            self.env, login=login, password='finance_write_pass_123', name=login, groups='liwan_core.group_employee',
            company_id=company.id, company_ids=[Command.set((companies or company).ids)],
        )
        role = self.env['liwan.access.role'].with_company(company)._liwan_access_create({
            'key': f'role_{login}', 'name_ar': login, 'name_en': login,
            'permission_ids': [Command.set(self.env['liwan.access.permission'].search([('key', 'in', caps)]).ids)],
        })
        self.env['liwan.access.assignment']._liwan_access_create({'user_id': user.id, 'role_id': role.id, 'company_id': company.id})
        return user

    def test_partner_credit_limit_api_shows_the_open_cheque_amount_only_where_a_check_applies(self):
        self._cheque_for(self._invoice(amount=250))
        url = _partner_credit_url(self.customer.id)
        self.assertEqual(self.api('GET', url).json()['open_cheque_amount'], 250.0)
        self.settings.write({'credit_open_cheques': 'ignore'})
        self.assertEqual(self.api('GET', url).json()['open_cheque_amount'], 0.0)
        self.settings.write({'credit_open_cheques': 'count'})
        # No check applies when the mode is off or the customer has no ceiling.
        self.company.write({'account_use_credit_limit': False})
        self.assertEqual(self.api('GET', url).json()['open_cheque_amount'], 0.0)
        self.company.write({'account_use_credit_limit': True})
        self.assertEqual(self.api('GET', url).json()['open_cheque_amount'], 250.0)
        self.env['ir.default'].set('res.partner', 'credit_limit', 0.0, company_id=self.company.id)
        self.assertEqual(self.api('GET', url).json()['open_cheque_amount'], 0.0)
        self.env['ir.default'].set('res.partner', 'credit_limit', LIMIT, company_id=self.company.id)
        self.assertEqual(self.api('GET', url).json()['open_cheque_amount'], 250.0)

    def test_the_open_cheque_amount_needs_payments_read_in_the_main_company(self):
        self._cheque_for(self._invoice(amount=250))
        url = _partner_credit_url(self.customer.id)
        caps = ('finance.partners.read', 'finance.setup.read')
        no_payments = self.user_with('open_cheque_no_payments', caps)
        self.authenticate(no_payments.login, 'finance_write_pass_123')
        answer = self.api('GET', url)
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertIsNone(answer.json()['open_cheque_amount'])
        reader = self.user_with('open_cheque_reader_all', (*caps, 'finance.payments.read'))
        self.authenticate(reader.login, 'finance_write_pass_123')
        self.assertEqual(self.api('GET', url).json()['open_cheque_amount'], 250.0)

    def test_a_branch_only_reader_does_not_see_the_open_cheque_amount_of_the_whole_group(self):
        branch = self.env['res.company'].create({'name': 'Credit Cheque Reader Branch', 'parent_id': self.company.id})
        self._unlink_zatca(branch)
        self.env['liwan.finance.settings']._liwan_ensure(branch)
        self._cheque_for(self._invoice(amount=250))
        caps = ('finance.partners.read', 'finance.setup.read', 'finance.payments.read')
        branch_reader = self._reader('open_cheque_branch_reader', branch, caps)
        self.authenticate(branch_reader.login, 'finance_write_pass_123')
        answer = self.api('GET', _partner_credit_url(self.customer.id))
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertIsNone(answer.json()['open_cheque_amount'])
        # Payments rights in the branch and the main company, a member of both: the main company's grant decides.
        both = self._reader('open_cheque_both_reader', branch, caps, companies=self.company | branch)
        parent_role = self.env['liwan.access.role'].with_company(self.company)._liwan_access_create({
            'key': 'role_open_cheque_both_parent', 'name_ar': 'p', 'name_en': 'p',
            'permission_ids': [Command.set(self.env['liwan.access.permission'].search([('key', 'in', caps)]).ids)],
        })
        self.env['liwan.access.assignment']._liwan_access_create({'user_id': both.id, 'role_id': parent_role.id, 'company_id': self.company.id})
        self.authenticate(both.login, 'finance_write_pass_123')
        self.assertEqual(self.api('GET', _partner_credit_url(self.customer.id)).json()['open_cheque_amount'], 250.0)

    def test_a_root_reader_sees_the_amount_only_with_the_right_in_every_branch(self):
        branch = self.env['res.company'].create({'name': 'Credit Cheque Isolated Branch', 'parent_id': self.company.id})
        self._cheque_for(self._invoice(amount=250))
        caps = ('finance.partners.read', 'finance.setup.read', 'finance.payments.read')
        self._reader('open_cheque_root_reader', self.company, caps)
        granted = self._reader('open_cheque_granted', self.company, caps, companies=self.company | branch)
        branch_role = self.env['liwan.access.role'].with_company(branch)._liwan_access_create({
            'key': 'role_open_cheque_granted_branch', 'name_ar': 'b', 'name_en': 'b',
            'permission_ids': [Command.set(self.env['liwan.access.permission'].search([('key', '=', 'finance.payments.read')]).ids)],
        })
        self.env['liwan.access.assignment']._liwan_access_create({'user_id': granted.id, 'role_id': branch_role.id, 'company_id': branch.id})
        for mode in ('isolated', 'delegated'):
            self.company.liwan_branch_access_mode = mode
            for login, amount in (('open_cheque_root_reader', None), ('open_cheque_granted', 250.0)):
                with self.subTest(mode=mode, login=login):
                    self.authenticate(login, 'finance_write_pass_123')
                    answer = self.api('GET', _partner_credit_url(self.customer.id))
                    self.assertEqual(answer.status_code, 200, answer.text)
                    self.assertEqual(answer.json()['open_cheque_amount'], amount)
        # The credit check still counts every cheque: the invoice leaves the exposure at the limit less 750.
        self.assertEqual(self._verdict(amount=LIMIT), 'warn')
        branch.active = False
        self.authenticate('open_cheque_root_reader', 'finance_write_pass_123')
        self.assertEqual(self.api('GET', _partner_credit_url(self.customer.id)).json()['open_cheque_amount'], 250.0)
