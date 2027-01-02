# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The hourly run makes the invoice of the period that is due: once, from what Subscriptions says, and never two live ones."""
from unittest.mock import patch

from lxml import etree

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import tagged

from . import test_cheques
from .common import SubscriptionsFinanceCase
from odoo.addons.liwan_api.tests.common import set_probe_feature

INVOICING_LOGGER = 'odoo.addons.liwan_subscriptions_finance.models.subscription_invoicing'


@tagged('post_install', '-at_install', 'liwan')
class TestInvoicingDue(SubscriptionsFinanceCase):

    def test_the_first_invoice_is_made_and_posted_on_the_first_billing_day(self):
        subscription = self.make(founding_in=14)
        self.run_billing()
        self.assertFalse(self.invoices_of(subscription))
        self.today = subscription.founding_ends_on
        self.run_billing()
        invoice = self.invoices_of(subscription)
        self.assertEqual(len(invoice), 1)
        self.assertEqual(
            (invoice.state, invoice.amount_untaxed, invoice.invoice_date, invoice.invoice_date_due, invoice.journal_id.type),
            ('posted', 700.0, self.today, self.today, 'sale'),
        )
        charge = subscription.charge_ids
        self.assertEqual((charge.invoice_id, charge.sequence, charge.invoiced_on), (invoice.id, 0, self.today))
        self.assertEqual(invoice.invoice_origin, f'{subscription.reference} {charge.period_start}/{charge.period_end}')
        period = f'{charge.period_start} - {charge.period_end}'
        self.assertEqual(
            sorted(invoice.invoice_line_ids.mapped('name')),
            sorted([f'Subscriptions CRM | {period}', f'Subscriptions Helpdesk | {period}']),
        )
        self.assertEqual(invoice.liwan_subscription_id, subscription)

    def test_the_run_is_idempotent(self):
        subscription, invoice = self.billed()
        self.run_billing()
        self.run_billing()
        self.assertEqual(self.invoices_of(subscription), invoice)
        self.assertEqual(len(subscription.charge_ids), 1)

    def test_the_next_cycle_is_invoiced_after_the_coverage(self):
        subscription, invoice = self.billed()
        self.register_payment(invoice)
        self.assertEqual(subscription.status, 'active')
        self.today = self.day(1, subscription.paid_until)
        self.run_billing()
        invoices = self.invoices_of(subscription)
        self.assertEqual(len(invoices), 2)
        second = invoices - invoice
        charge = subscription.charge_ids.filtered(lambda row: row.sequence == 1)
        self.assertEqual((charge.invoice_id, charge.period_start, second.state), (second.id, self.today, 'posted'))

    def test_the_first_period_after_the_free_days_is_billed_in_full(self):
        subscription = self.make(
            founding_in=0, lines=[{'product_id': self.crm.id, 'quantity': 1, 'unit_price': 100.0, 'free_until': self.day(31)}],
        )
        self.today = subscription.founding_ends_on
        self.run_billing()
        self.assertFalse(self.invoices_of(subscription))
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.charge_ids.settlement, 'free')
        self.today = self.day(1, subscription.paid_until)
        self.run_billing()
        self.assertEqual(self.invoices_of(subscription).amount_untaxed, 100.0)

    def test_a_posted_invoice_keeps_its_lines_and_the_new_line_is_billed_from_the_next_charge(self):
        subscription, invoice = self.billed(lines=[{'product_id': self.crm.id, 'quantity': 5, 'unit_price': 100.0}])
        self.register_payment(invoice)
        subscription._liwan_set_lines(self.default_lines(), 'add a line', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines())
        self.assertEqual((invoice.amount_untaxed, len(invoice.invoice_line_ids)), (500.0, 1))
        self.today = self.day(1, subscription.paid_until)
        self.run_billing()
        self.assertEqual((self.invoices_of(subscription) - invoice).amount_untaxed, 700.0)

    def test_a_waiting_draft_that_went_stale_is_deleted_and_rebuilt(self):
        subscription = self.make(founding_in=0)
        self.today = subscription.founding_ends_on
        with patch.object(type(self.env['account.move']), 'action_post', side_effect=UserError('refused')):
            self.run_billing()
        draft = self.invoices_of(subscription)
        self.assertEqual((len(draft), draft.state, len(subscription.charge_ids)), (1, 'draft', 0))
        subscription._liwan_set_lines([{'product_id': self.crm.id, 'quantity': 2, 'unit_price': 100.0}], 'smaller', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines())
        self.run_billing()
        invoice = self.invoices_of(subscription)
        self.assertEqual((len(invoice), invoice.state, invoice.amount_untaxed), (1, 'posted', 200.0))
        self.assertFalse(draft.exists())

    def test_a_matching_draft_is_posted_not_duplicated(self):
        subscription = self.make(founding_in=0)
        self.today = subscription.founding_ends_on
        with patch.object(type(self.env['account.move']), 'action_post', side_effect=UserError('refused')):
            self.run_billing()
        draft = self.invoices_of(subscription)
        self.run_billing()
        self.assertEqual((self.invoices_of(subscription), draft.state), (draft, 'posted'))

    def test_a_draft_posted_before_is_never_deleted_or_posted_by_the_run_and_a_stale_one_is_cancelled(self):
        subscription, invoice = self.billed()
        invoice.button_draft()
        self.assertTrue(invoice.posted_before)
        self.run_billing()
        self.assertEqual((self.invoices_of(subscription), invoice.state), (invoice, 'draft'))
        self.assertFalse(subscription.charge_ids.invoice_id)
        invoice.invoice_line_ids[0].quantity = 9
        self.run_billing()
        self.assertEqual(invoice.state, 'cancel')
        self.assertEqual(len(self.invoices_of(subscription)), 1)
        self.assertEqual(self.invoices_of(subscription).amount_untaxed, 700.0)

    def test_a_draft_that_cannot_be_posted_is_reused_after_a_crash_between_create_and_report(self):
        subscription = self.make(founding_in=0)
        self.today = subscription.founding_ends_on
        with patch.object(type(self.env['liwan.subscription']), '_liwan_report_invoice_created', side_effect=UserError('boom')):
            self.run_billing()
        draft = self.invoices_of(subscription)
        self.assertEqual((len(draft), draft.state, len(subscription.charge_ids)), (1, 'draft', 0))
        self.run_billing()
        self.assertEqual((self.invoices_of(subscription), draft.state), (draft, 'posted'))
        self.assertEqual(subscription.charge_ids.invoice_id, draft.id)

    def test_a_draft_of_a_subscription_that_is_no_longer_due_cannot_be_posted(self):
        subscription = self.make(founding_in=0)
        self.today = subscription.founding_ends_on
        with patch.object(type(self.env['account.move']), 'action_post', side_effect=UserError('refused')):
            self.run_billing()
        draft = self.invoices_of(subscription)
        subscription._liwan_set_lines([{'product_id': self.crm.id, 'quantity': 2, 'unit_price': 100.0}], 'smaller', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines())
        with self.assertRaises(UserError):
            draft.action_post()
        self.assertEqual((draft.state, len(subscription.charge_ids)), ('draft', 0))

    def test_a_segregation_rule_leaves_the_waiting_draft_and_no_grace_clock_starts(self):
        subscription = self.make(founding_in=0)
        self.today = subscription.founding_ends_on
        self.configure_finance(modules={'approvals': True}, policy={'customer_invoice': {'segregation': 'creator_cannot_post'}})
        self.run_billing()
        draft = self.invoices_of(subscription)
        self.assertEqual((len(draft), draft.state, len(subscription.charge_ids)), (1, 'draft', 0))
        subscription._liwan_settle_timers()
        self.assertFalse(subscription.grace_ends_on)
        self.assertEqual(subscription.status, 'founding')

    def test_nothing_is_invoiced_while_finance_is_off_and_the_clock_waits_while_it_can_be_read(self):
        subscription = self.make(founding_in=0)
        self.today = subscription.founding_ends_on
        set_probe_feature(self, key='finance.enabled', enabled=False)
        self.run_billing()
        self.assertFalse(self.invoices_of(subscription))
        self.assertFalse(subscription._liwan_invoicing_linked())
        set_probe_feature(self, key='finance.enabled', enabled=False, retained=True)
        self.assertTrue(subscription._liwan_invoicing_linked())
        set_probe_feature(self, key='finance.enabled', enabled=True)
        self.assertTrue(subscription._liwan_invoicing_linked())

    def test_the_invoicing_group_carries_the_billing_group(self):
        self.assertIn(
            self.env.ref('liwan_subscriptions.group_subscriptions_billing'), self.env.ref('account.group_account_invoice').implied_ids,
        )


@tagged('post_install', '-at_install', 'liwan')
class TestInvoicingTaxes(SubscriptionsFinanceCase):
    """A subscription's price is tax exclusive: the VAT is added on top under both price modes."""

    def registered_with_tax(self, mode):
        self.company.write({'vat': '300000000000003', 'liwan_vat_registered': True})
        tax = self.env['account.tax'].search([
            ('company_id', '=', self.company.id), ('type_tax_use', '=', 'sale'),
            ('amount_type', '=', 'percent'), ('amount', '=', 15),
        ], limit=1)
        tax.price_include_override = mode
        (self.crm | self.desk).taxes_id = [Command.set(tax.ids)]
        zatca = self.env.ref('l10n_sa_edi.edi_sa_zatca', raise_if_not_found=False)
        if zatca:
            self.env['account.journal'].search([('company_id', '=', self.company.id)]).edi_format_ids = [Command.unlink(zatca.id)]
        return tax

    def test_the_charge_is_the_untaxed_total_exactly_and_the_tax_is_added_on_top(self):
        for mode in ('tax_included', 'tax_excluded'):
            with self.subTest(mode=mode):
                tax = self.registered_with_tax(mode)
                self.today = self.START
                _subscription, invoice = self.billed(lines=[
                    {'product_id': self.crm.id, 'quantity': 100, 'unit_price': 33.33},
                    {'product_id': self.desk.id, 'quantity': 3, 'unit_price': 99.99},
                ])
                self.assertEqual(invoice.invoice_line_ids.tax_ids, tax)
                self.assertEqual(
                    (invoice.state, invoice.amount_untaxed, invoice.amount_tax, invoice.amount_total),
                    ('posted', 3632.97, 544.95, 4177.92),
                )
                self.assertEqual(sorted(invoice.invoice_line_ids.mapped('price_unit')), [33.33, 99.99])

    def test_a_credit_note_of_the_invoice_carries_the_same_tax_and_cancels_it_exactly(self):
        self.registered_with_tax('tax_included')
        subscription, invoice = self.billed(lines=[{'product_id': self.crm.id, 'quantity': 3, 'unit_price': 33.33}])
        note = invoice._reverse_moves([{'date': invoice.date}], cancel=True)
        self.env.invalidate_all()
        self.assertEqual((note.amount_untaxed, note.amount_total), (invoice.amount_untaxed, invoice.amount_total))
        self.assertEqual((invoice.payment_state, subscription.charge_ids.invoice_id), ('reversed', False))

    def test_lines_saved_again_through_finance_leave_the_credit_note_total_unchanged(self):
        tax = self.registered_with_tax('tax_included')
        _subscription, invoice = self.billed(lines=[{'product_id': self.crm.id, 'quantity': 3, 'unit_price': 33.33}])
        note = invoice._reverse_moves([{'date': invoice.date}])
        self.assertEqual((note.state, note.amount_untaxed, note.amount_total), ('draft', 99.99, 114.99))
        line = note.invoice_line_ids
        response = self.api_as(self.finance_boss, 'PATCH', f'/api/v1/finance/invoices/{note.id}', {'lines': [{
            'product_id': self.crm.id, 'name': line.name, 'quantity': 3, 'price_unit': 33.33, 'tax_ids': tax.ids,
        }]})
        self.assertEqual(response.status_code, 200, response.text)
        self.env.invalidate_all()
        self.assertNotEqual(note.invoice_line_ids, line)
        self.assertEqual((note.amount_untaxed, note.amount_tax, note.amount_total), (99.99, 15.0, 114.99))

    def test_the_zatca_xml_states_the_price_without_tax(self):
        if 'account.edi.xml.ubl_21.zatca' not in self.env:
            self.skipTest('l10n_sa_edi is not installed: the ZATCA XML was not rendered')
        self.registered_with_tax('tax_included')
        _subscription, invoice = self.billed(lines=[{'product_id': self.crm.id, 'quantity': 3, 'unit_price': 33.33}])
        content, _errors = self.env['account.edi.xml.ubl_21.zatca']._export_invoice(invoice)
        root = etree.fromstring(content)
        namespaces = {
            'cac': 'urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2',
            'cbc': 'urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2',
        }

        def amounts(path):
            return [float(node.text) for node in root.findall(path, namespaces)]

        self.assertEqual(amounts('.//cac:InvoiceLine/cac:Price/cbc:PriceAmount'), [33.33])
        self.assertEqual(amounts('.//cac:InvoiceLine/cbc:LineExtensionAmount'), [99.99])
        self.assertEqual(amounts('./cac:LegalMonetaryTotal/cbc:TaxExclusiveAmount'), [99.99])
        self.assertEqual(amounts('./cac:LegalMonetaryTotal/cbc:TaxInclusiveAmount'), [114.99])


@tagged('post_install', '-at_install', 'liwan')
class TestInvoicingOfABranch(SubscriptionsFinanceCase):
    """The invoice of a subscription of a branch is made in the branch's own sales journal: that of its parent never stands in."""

    branch_user = test_cheques.TestWhoCollectsACheque.branch_user
    branch_billed = test_cheques.TestWhoCollectsACheque.branch_billed

    def sales_journals(self, company):
        return self.env['account.journal'].search([('company_id', '=', company.id), ('type', '=', 'sale')])

    def test_a_branch_is_invoiced_in_its_own_sales_journal(self):
        branch, _subscription, invoice = self.branch_billed()
        self.assertTrue(self.sales_journals(self.company))
        self.assertIn(invoice.journal_id, self.sales_journals(branch))

    def test_a_branch_without_a_sales_journal_is_not_invoiced_until_it_has_one(self):
        branch, subscription, invoice = self.branch_billed()
        invoice.button_cancel()  # the next run makes the invoice of the period again
        own = self.sales_journals(branch)
        own.active = False
        self.assertTrue(self.sales_journals(self.company))
        with self.assertLogs(INVOICING_LOGGER, 'WARNING') as logged:
            self.run_billing()
        self.assertIn('no sales journal', logged.output[0])
        self.assertFalse(self.invoices_of(subscription))
        self.assertFalse(subscription.charge_ids.invoice_id)
        own.active = True
        self.run_billing()
        again = self.invoices_of(subscription)
        self.assertEqual((len(again), again.state), (1, 'posted'))
        self.assertIn(again.journal_id, own)
