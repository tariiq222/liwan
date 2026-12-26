# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A captured online receipt is always recorded: its sales journal not linked to ZATCA, its sales period locked, or the
invoice it paid withdrawn before the capture."""
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import zatca_test_documents
from .paid_event_common import PaidEventMixin
from .zatca_common import LiwanZatcaCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_payments.tests.common import PAYMOB_CREDENTIALS
from odoo.addons.liwan_payments.tests.receipt_common import LOGGER, ReceiptMoves


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceReceipts(ReceiptMoves, PaidEventMixin, LiwanZatcaCase):
    """Online orders of a VAT-registered Saudi company whose sales journal carries the ZATCA format, not linked yet."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ir.config_parameter'].set_param('sale.automatic_invoice', 'True')
        cls.provider = cls.env['payment.provider'].search([('code', '=', 'paymob'), ('company_id', '=', cls.company.id)])
        cls.provider.write({**PAYMOB_CREDENTIALS, 'paymob_account_country_id': cls.env.ref('base.sa').id, 'state': 'test'})
        cls.visit = cls.env['product.product'].create({
            'name': 'Visit', 'default_code': 'VISIT', 'type': 'service', 'list_price': 100.0,
            'taxes_id': [Command.set(cls.sale_vat.ids)],
        })

    def online_order(self, percent=1.0):
        """An online order of 100 + 15% VAT = 115."""
        service = self.env['liwan.payments.service']
        order = service._liwan_new_order(self.company, self.b2c_buyer, percent)
        service._liwan_add_line(order, self.visit)
        order = self.env['sale.order'].with_company(self.company).browse(order.id)
        self.assertEqual(order.amount_total, 115.0)
        return order

    def receipt(self, amount, **link):
        """A captured gateway receipt of ``amount``, not recorded yet."""
        Transaction = self.env['payment.transaction'].with_company(self.company)
        tx = Transaction.create({
            'provider_id': self.provider.id, 'payment_method_id': self.env.ref('payment.payment_method_card').id,
            'currency_id': self.company.currency_id.id, 'partner_id': self.b2c_buyer.id,
            'reference': f'RECEIPT-{Transaction.search_count([])}', 'operation': 'online_redirect', 'amount': amount, **link,
        })
        tx._set_done()
        return tx

    def pay(self, order, amount):
        tx = self.receipt(amount, sale_order_ids=[Command.set(order.ids)])
        tx._liwan_post_process_now()
        return tx

    def visitor_pays(self, order, amount):
        """As ``pay``, in the environment of the gateway's notification: a visitor, elevated by the provider's controller."""
        tx = self.receipt(amount, sale_order_ids=[Command.set(order.ids)])
        tx.with_user(self.env.ref('base.public_user')).sudo()._liwan_post_process_now()
        self.env.invalidate_all()
        return tx

    def assert_waiting(self, order, tx, amount, cause='not_linked'):
        self.assert_recorded(tx, amount)
        self.assertEqual((order.state, tx.liwan_invoice_cause, self.left_open(tx)), ('sale', cause, amount))
        self.assertFalse(tx.invoice_ids | order.invoice_ids)
        self.assertEqual((order._liwan_invoice_state(), self.mailed), ('preparing', []))

    def assert_one_matched_invoice(self, order, tx, amount):
        invoice = order.invoice_ids
        self.assertEqual((len(invoice), invoice.state, invoice.amount_total, invoice.amount_residual), (1, 'posted', amount, 0.0))
        self.assertEqual((tx.invoice_ids, invoice._get_reconciled_payments()), (invoice, tx.payment_id))
        self.assertEqual((tx.liwan_invoice_cause, self.left_open(tx), order._liwan_invoice_state()), (False, 0.0, 'issued'))
        self.assertEqual(len(self.announcements(invoice)), 1)
        return invoice

    def assert_invoiced_once_linked(self, percent, amount):
        order = self.online_order(percent)
        tx = self.pay(order, amount)
        self.assert_waiting(order, tx, amount)
        self.finish_due()
        self.assert_waiting(order, tx, amount)
        self.onboarded_journal()
        self.finish_due()
        invoice = self.assert_one_matched_invoice(order, tx, amount)
        self.assertEqual(invoice.edi_document_ids.mapped('state'), ['to_send'])
        self.finish_due()
        tx._liwan_post_process_now()
        tx._process('paymob', {})
        self.assertEqual(self.assert_one_matched_invoice(order, tx, amount), invoice)

    @mute_logger(LOGGER)
    def test_a_deposit_of_a_company_not_linked_to_zatca_is_invoiced_once_it_is(self):
        self.assert_invoiced_once_linked(0.3, 34.5)

    @mute_logger(LOGGER)
    def test_a_full_payment_of_a_company_not_linked_to_zatca_is_invoiced_once_it_is(self):
        self.assert_invoiced_once_linked(1.0, 115.0)

    @mute_logger(LOGGER)
    def test_a_receipt_under_a_disallowed_sandbox_link_is_invoiced_once_test_documents_are_allowed(self):
        self.onboarded_journal()
        calls = list(self.zatca.calls)
        with self.zatca.patched():
            with zatca_test_documents(''):
                self.assertEqual(self.company.l10n_sa_api_mode, 'sandbox')
                self.assertTrue(self.sale_journal._l10n_sa_ready_to_submit_einvoices())
                self.assertIs(self.sale_journal._liwan_zatca_linked(), False)
                self.assertIs(self.sale_journal._liwan_zatca_test_link(), True)
                order = self.online_order()
                tx = self.visitor_pays(order, 115.0)
                self.assert_waiting(order, tx, 115.0)
                payment = tx.payment_id
                self.assertEqual(payment.move_id.state, 'posted')
                self.finish_due()
                self.assert_waiting(order, tx, 115.0)
                self.assertEqual(self.zatca.calls, calls)

            # The class fixture allows test documents again, without changing the journal or its certificate.
            self.assertIs(self.sale_journal._liwan_zatca_linked(), True)
            self.finish_due()
            invoice = self.assert_one_matched_invoice(order, tx, 115.0)
            self.assertEqual(invoice.edi_document_ids.mapped('state'), ['to_send'])
            self.finish_due()
            tx._liwan_post_process_now()
            tx._process('paymob', {})
            self.assertEqual(self.assert_one_matched_invoice(order, tx, 115.0), invoice)
            self.assert_recorded(tx, 115.0)
            self.assertEqual(tx.payment_id, payment)
            self.assertEqual((invoice.edi_document_ids.mapped('state'), self.mailed), (['to_send'], []))
            self.assertEqual(self.zatca.calls, calls)

    @mute_logger(LOGGER)
    def test_a_receipt_in_a_locked_sales_period_waits_until_it_opens(self):
        self.onboarded_journal()
        self.company.sudo().sale_lock_date = fields.Date.today()
        order = self.online_order(0.3)
        tx = self.pay(order, 34.5)
        self.assert_waiting(order, tx, 34.5, cause='other')
        self.company.sudo().sale_lock_date = False
        self.finish_due()
        self.assert_one_matched_invoice(order, tx, 34.5)

    @mute_logger(LOGGER)
    def test_two_waiting_receipts_are_each_matched_with_their_own_invoice(self):
        order = self.online_order(0.3)
        first, second = self.pay(order, 34.5), self.pay(order, 40.0)
        self.onboarded_journal()
        self.finish_due()
        for tx, amount in ((first, 34.5), (second, 40.0)):
            invoice = tx.invoice_ids
            self.assertEqual((invoice.state, invoice.amount_total, invoice.amount_residual), ('posted', amount, 0.0))
            self.assertEqual((invoice._get_reconciled_payments(), self.left_open(tx)), (tx.payment_id, 0.0))
        self.assertEqual(len(order.invoice_ids), 2)

    # ---- a tenant with online payments and without Finance ----

    def test_without_finance_the_notification_itself_records_confirms_and_invoices(self):
        """A document of the gateway settlement needs no Finance feature: the cron never did either."""
        self.sale_journal.edi_format_ids = False
        set_probe_feature(self, 'finance.enabled', False)
        for percent, amount in ((1.0, 115.0), (0.3, 34.5)):
            with self.subTest(amount=amount):
                order = self.online_order(percent)
                tx = self.visitor_pays(order, amount)
                self.assert_recorded(tx, amount)
                self.assertEqual(order.state, 'sale')
                self.assert_one_matched_invoice(order, tx, amount)

    def test_a_final_invoice_of_two_receipts_is_posted_on_the_notification_of_the_second(self):
        self.sale_journal.edi_format_ids = False
        set_probe_feature(self, 'finance.enabled', False)
        order = self.online_order()
        first, second = self.visitor_pays(order, 50.0), self.visitor_pays(order, 65.0)
        invoice = order.invoice_ids
        self.assertEqual((invoice.state, invoice.amount_total, invoice.amount_residual), ('posted', 115.0, 0.0))
        self.assertEqual((self.left_open(first), self.left_open(second)), (0.0, 0.0))

    @mute_logger(LOGGER)
    def test_without_finance_a_company_not_linked_keeps_the_payment_and_the_order(self):
        set_probe_feature(self, 'finance.enabled', False)
        order = self.online_order()
        tx = self.visitor_pays(order, 115.0)
        self.assert_waiting(order, tx, 115.0)
        self.past_deadline(order)
        self.env.flush_all()
        self.env.cr.execute("UPDATE payment_transaction SET last_state_change = last_state_change - interval '30 days' WHERE id = %s", [tx.id])
        self.env.invalidate_all()
        self.finish_due()
        self.env['sale.order']._liwan_cron_expire_unpaid()
        self.assert_waiting(order, tx, 115.0)

    def test_without_finance_every_other_posting_is_still_refused(self):
        self.sale_journal.edi_format_ids = False
        poster = self.user_with('receipt_poster', ['finance.invoices.read', 'finance.invoices.manage', 'finance.invoices.post'])
        draft = self.make_move(lines=[self.line(self.crm)], post=False)
        set_probe_feature(self, 'finance.enabled', False)
        for env in (self.env(user=poster), self.env(user=self.env.ref('base.public_user'), su=True)):
            with self.subTest(user=env.user.login), self.assertRaises(LiwanAccessRule) as caught, self.env.cr.savepoint():
                draft.with_env(env).with_company(self.company).action_post()
            self.assertEqual((caught.exception.code, caught.exception.details['feature']), ('feature_not_included', 'finance.enabled'))
        self.assertEqual(draft.state, 'draft')

    def test_a_payment_of_a_withdrawn_invoice_is_booked_on_the_customer_of_that_invoice(self):
        """The contact paid the invoice's link, staff withdrew the invoice, and the contact joined another company meanwhile."""
        self.sale_journal.edi_format_ids = False
        old, new = self.env['res.partner'].create([{'name': name, 'is_company': True} for name in ('Former', 'Next')])
        for state in ('cancel', 'draft'):
            with self.subTest(state=state):
                contact = self.env['res.partner'].create({'name': 'Payer', 'parent_id': old.id})
                invoice = self.make_move(partner=contact)
                tx = self.receipt(invoice.amount_total, invoice_ids=[Command.set(invoice.ids)], partner_id=contact.id)
                invoice.button_draft()
                if state == 'cancel':
                    invoice.button_cancel()
                with patch.object(self.registry['res.partner'], '_liwan_contacts_left', lambda _model, _former: None):
                    contact.parent_id = new
                tx._post_process()
                self.assert_recorded(tx, invoice.amount_total)
                self.assertEqual((tx.payment_id.partner_id, self.left_open(tx)), (old, invoice.amount_total))
                self.assertEqual((invoice.state, tx.invoice_ids, tx.liwan_invoice_cause), (state, invoice, False))

    def test_a_draft_that_staff_post_again_finds_the_payment_that_was_captured_meanwhile(self):
        self.sale_journal.edi_format_ids = False
        invoice = self.make_move()
        tx = self.receipt(invoice.amount_total, invoice_ids=[Command.set(invoice.ids)], partner_id=invoice.partner_id.id)
        invoice.button_draft()
        tx._post_process()
        self.assertEqual((invoice.state, self.left_open(tx)), ('draft', invoice.amount_total))
        invoice.action_post()
        self.assertEqual((invoice.amount_residual, self.left_open(tx)), (0.0, 0.0))

    @mute_logger(LOGGER)
    def test_the_refund_of_a_receipt_whose_staff_draft_was_cancelled_with_the_order_is_recorded(self):
        order = self.online_order()
        tx = self.pay(order, 115.0)
        self.assert_waiting(order, tx, 115.0)
        order._force_lines_to_invoice_policy_order()
        draft = order._create_invoices(final=True)
        tx.invoice_ids |= draft
        service = self.env['liwan.payments.service']
        service._liwan_request_cancel(order)
        self.assertEqual((order.state, draft.state, tx.invoice_ids, order.liwan_refund_due_amount), ('cancel', 'cancel', draft, 115.0))
        refunder = self.user_with('receipt_refunder', ['payments.orders.read', 'payments.refund'])
        refund = service.with_user(refunder)._liwan_record_refund(order, 115.0, 'FIN-R-1').sudo()
        self.assertEqual((refund.payment_id.amount, refund.payment_id.payment_type, order.liwan_refund_due_amount), (115.0, 'outbound', 0.0))

    def test_a_refund_is_refused_while_an_invoice_of_its_payment_is_a_draft(self):
        self.sale_journal.edi_format_ids = False
        invoice = self.make_move()
        tx = self.receipt(invoice.amount_total, invoice_ids=[Command.set(invoice.ids)])
        tx._post_process()
        invoice.button_draft()
        refund = tx._create_child_transaction(tx.amount, is_refund=True)
        refund._set_done()
        with self.assertRaises(UserError), self.env.cr.savepoint():
            refund._post_process()
        self.assertFalse(refund.payment_id)

    def test_a_refund_still_waits_for_its_credit_note(self):
        self.sale_journal.edi_format_ids = False
        invoice = self.make_move()
        tx = self.receipt(invoice.amount_total, invoice_ids=[Command.set(invoice.ids)])
        tx._post_process()
        note = invoice._reverse_moves([{'invoice_date': fields.Date.today()}])
        refund = tx._create_child_transaction(tx.amount, is_refund=True, invoice_ids=[Command.set(note.ids)])
        refund._set_done()
        with self.assertRaises(UserError), self.env.cr.savepoint():
            refund._post_process()
        self.assertEqual((note.state, refund.payment_id.id), ('draft', False))
