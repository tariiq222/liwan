# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A captured online receipt, and a refund of it, is always recorded: its sales journal not linked to ZATCA, its sales period
locked, or the invoice it paid withdrawn before. What the payment flow makes of it is posted without a person."""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import MANAGER_LOGIN, MANAGER_PASSWORD, zatca_test_documents
from .paid_event_common import PaidEventMixin
from .write_common import PASSWORD
from .zatca_common import LiwanZatcaCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_finance.models.payment_transaction import generated_document
from odoo.addons.liwan_finance.models.payments_tax_gate import (
    TAX_INVOICING_NEEDS_FINANCE,
    ZATCA_NOT_LINKED,
)
from odoo.addons.liwan_finance.models.posting_gate import (
    PostingRefused,
    zatca_blocks_posting,
)
from odoo.addons.liwan_payments.models.buy_link import token_digest
from odoo.addons.liwan_payments.models.order_service import (
    InvoicingRefused,
    NotInvoiceable,
    RefundRefused,
)
from odoo.addons.liwan_payments.tests.common import PAYMOB_CREDENTIALS
from odoo.addons.liwan_payments.tests.receipt_common import (
    LOGGER,
    RECEIPT_LOGGER,
    ReceiptMoves,
)


class FinanceReceiptCase(ReceiptMoves, PaidEventMixin, LiwanZatcaCase):
    """Online orders of a VAT-registered Saudi company whose sales journal carries the ZATCA format, not linked yet."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ir.config_parameter'].set_param('sale.automatic_invoice', 'True')
        cls.provider = cls.env['payment.provider'].search([('code', '=', 'paymob'), ('company_id', '=', cls.company.id)])
        cls.provider.write({**PAYMOB_CREDENTIALS, 'paymob_account_country_id': cls.env.ref('base.sa').id, 'state': 'test'})
        cls.usd = cls.env.ref('base.USD')
        cls.usd.active = True
        cls.visit = cls.env['product.product'].create({
            'name': 'Visit', 'default_code': 'VISIT', 'type': 'service', 'list_price': 100.0,
            'taxes_id': [Command.set(cls.sale_vat.ids)],
        })

    def online_order(self, percent=1.0, company=None):
        """An online order of 100 + 15% VAT = 115."""
        company = company or self.company
        service = self.env['liwan.payments.service']
        order = service._liwan_new_order(company, self.b2c_buyer, percent)
        service._liwan_add_line(order, self.visit)
        order = self.env['sale.order'].with_company(company).browse(order.id)
        self.assertEqual(order.amount_total, 115.0)
        return order

    def earlier_order(self, percent=1.0, company=None):
        """An online order opened before its sales journal owed ZATCA anything: a new one is refused now (``TestTaxInvoicingGate``)."""
        journal = self._journal(company or self.company, 'sale')
        formats = journal.edi_format_ids
        journal.edi_format_ids = False
        order = self.online_order(percent, company)
        journal.edi_format_ids = formats
        return order

    def usd_journal(self, company):
        """A second sales journal of ``company``, in US dollars, which ZATCA is owed documents of; it is not linked."""
        journal = self.env['account.journal'].create({
            'name': 'Dollar sales', 'code': 'USDS', 'type': 'sale', 'company_id': company.id, 'currency_id': self.usd.id,
        })
        journal.edi_format_ids = self.env.ref('l10n_sa_edi.edi_sa_zatca')
        return journal

    def pay_in_dollars(self, company):
        """Give the buyer a price list in US dollars in ``company``."""
        buyer = self.b2c_buyer.with_company(company)
        buyer.property_product_pricelist = self.env['product.pricelist'].create({
            'name': 'Dollars', 'currency_id': self.usd.id, 'company_id': company.id,
        })

    def assert_gate(self, company, refused, journal):
        """The gate refuses a new order of the buyer or not, exactly as the posting of the invoice stock makes of one in ``journal``."""
        service = self.env['liwan.payments.service']
        if refused:
            with self.assertRaises(InvoicingRefused):
                service._liwan_new_order(company, self.b2c_buyer)
        with patch.object(self.registry['liwan.payments.service'], '_liwan_require_order_invoicing', lambda *_args: None):
            order = service._liwan_new_order(company, self.b2c_buyer)
        service._liwan_add_line(order, self.visit)
        order = self.env['sale.order'].with_company(company).browse(order.id)
        order.action_confirm()
        order._force_lines_to_invoice_policy_order()
        invoice = order._create_invoices(final=True)
        self.assertEqual((invoice.journal_id, zatca_blocks_posting(invoice)), (journal, refused))
        if not refused:
            self.assertTrue(service._liwan_new_order(company, self.b2c_buyer))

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

    def credit_notes(self, invoice):
        return self.env['account.move'].search([('reversed_entry_id', '=', invoice.id)])

    def record_refund(self, order, amount, reference):
        """Staff who hold no finance right record a refund the gateway made."""
        refunder = self.env['res.users'].search([('login', '=', 'receipt_refunder')])
        refunder = refunder or self.user_with('receipt_refunder', ['payments.orders.read', 'payments.refund'])
        return self.env['liwan.payments.service'].with_user(refunder)._liwan_record_refund(order, amount, reference).sudo()

    def review_every_invoice(self, **policy):
        """Every customer invoice and credit note needs an approval, and whoever made one may not post it."""
        self.user_with('receipt_reviewer', ['finance.approvals.review', 'finance.invoices.read'])
        settings = self.env['liwan.finance.settings'].with_user(self.manager).with_company(self.company)._liwan_current()
        settings._liwan_apply(settings.revision, modules={'approvals': True})
        settings.env['liwan.operation.process']._liwan_default_process('customer_invoice', settings.revision)
        settings._liwan_apply(settings.revision, policy={
            'customer_invoice': {'approval': 'always', 'segregation': 'create_approve_post', **policy},
        })


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceReceipts(FinanceReceiptCase):

    def assert_invoiced_once_linked(self, percent, amount):
        order = self.earlier_order(percent)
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
                order = self.earlier_order()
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
        order = self.earlier_order(0.3)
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
        order = self.earlier_order()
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
        order = self.earlier_order()
        tx = self.pay(order, 115.0)
        self.assert_waiting(order, tx, 115.0)
        order._force_lines_to_invoice_policy_order()
        draft = order._create_invoices(final=True)
        tx.invoice_ids |= draft
        service = self.env['liwan.payments.service']
        service._liwan_request_cancel(order)
        self.assertEqual((order.state, draft.state, tx.invoice_ids, order.liwan_refund_due_amount), ('cancel', 'cancel', draft, 115.0))
        refund = self.record_refund(order, 115.0, 'FIN-R-1')
        self.assertEqual((refund.payment_id.amount, refund.payment_id.payment_type, order.liwan_refund_due_amount), (115.0, 'outbound', 0.0))

    def recorded_receipt(self):
        """A posted invoice without an order, and the receipt that paid it."""
        self.sale_journal.edi_format_ids = False
        invoice = self.make_move()
        tx = self.receipt(invoice.amount_total, invoice_ids=[Command.set(invoice.ids)], partner_id=invoice.partner_id.id)
        tx._post_process()
        return invoice, tx

    def test_a_refund_is_recorded_beside_a_withdrawn_invoice_of_its_payment(self):
        for state in ('draft', 'cancel'):
            with self.subTest(state=state):
                invoice, tx = self.recorded_receipt()
                invoice.button_draft()
                if state == 'cancel':
                    invoice.button_cancel()
                refund = self.gateway_refund(tx, tx.amount)
                self.assertEqual((refund.is_post_processed, refund.payment_id.amount, refund.payment_id.payment_type), (True, tx.amount, 'outbound'))
                self.assertEqual((invoice.state, tx.invoice_ids, refund.invoice_ids.ids), (state, invoice, []))

    def test_a_refund_goes_back_to_the_customer_of_its_payment_whoever_the_draft_names_now(self):
        invoice, tx = self.recorded_receipt()
        customer = invoice.partner_id
        invoice.button_draft()
        invoice.partner_id = self.b2b_buyer
        self.assertEqual(self.gateway_refund(tx, tx.amount).payment_id.partner_id, customer)

    def test_a_refund_never_posts_the_credit_note_of_a_person_and_is_matched_with_it_once_they_do(self):
        invoice, tx = self.recorded_receipt()
        note = invoice._reverse_moves([{'invoice_date': fields.Date.today()}])
        refund = self.gateway_refund(tx, tx.amount, recorded=False)
        refund.invoice_ids = note
        refund._post_process()
        self.assertEqual((note.state, refund.invoice_ids, refund.payment_id.amount), ('draft', note, tx.amount))
        note.action_post()
        self.assertEqual((note.amount_residual, note._get_reconciled_payments()), (0.0, refund.payment_id))

    def test_a_refund_that_names_a_document_of_another_company_is_refused(self):
        for state in ('posted', 'draft', 'cancel'):
            with self.subTest(state=state):
                _invoice, tx = self.recorded_receipt()
                refund = self.gateway_refund(tx, tx.amount, recorded=False)
                refund.invoice_ids = self.foreign_document(state)
                with self.assertRaises(PostingRefused) as caught, self.env.cr.savepoint():
                    refund._post_process()
                self.assertEqual(caught.exception.code, 'not_posted')
                self.assertFalse(refund.payment_id)

    def foreign_document(self, state):
        """An invoice of another company in ``state``."""
        foreign = self.make_move(company=self.other_company, post=state == 'posted')
        if state == 'cancel':
            foreign.button_cancel()
        return foreign

    def test_a_refund_is_recorded_whatever_document_of_another_company_its_payment_is_linked_to(self):
        for state in ('posted', 'draft', 'cancel'):
            with self.subTest(state=state):
                invoice, tx = self.recorded_receipt()
                foreign = self.foreign_document(state)
                before = (foreign.state, foreign.amount_residual, foreign.payment_state, foreign.company_id)
                tx.invoice_ids |= foreign
                refund = self.gateway_refund(tx, tx.amount)
                self.assert_recorded(refund, tx.amount)
                self.assertEqual((refund.payment_id.payment_type, refund.invoice_ids.ids), ('outbound', []))
                self.assertEqual((foreign.state, foreign.amount_residual, foreign.payment_state, foreign.company_id), before)
                self.assertEqual((tx.invoice_ids, self.left_open(refund)), (invoice | foreign, -tx.amount))
                self.assertFalse(foreign.line_ids.matched_debit_ids | foreign.line_ids.matched_credit_ids)


@tagged('post_install', '-at_install', 'liwan')
class TestTaxInvoicingGate(FinanceReceiptCase):
    """A new online order is refused exactly when the invoice of its payment would be refused as ``not_linked``."""

    def setUp(self):
        super().setUp()
        set_probe_feature(self, 'payments.buy_links')
        self.provider.write({'state': 'enabled', 'is_published': True})
        self.orders_before = self.env['sale.order'].search_count([])

    def assert_no_new_order(self):
        self.assertEqual(self.env['sale.order'].search_count([]), self.orders_before)

    def assert_refused(self, reason, company=None):
        with self.assertRaises(InvoicingRefused) as caught:
            self.online_order(company=company)
        error = caught.exception
        self.assertEqual((error.status, error.code, error.details), (422, 'invalid', {'reason': reason}))
        self.assert_no_new_order()

    def buy_link(self, token):
        """A link to buy the visit; its product and its verified buyer are what the owning bridges answer."""
        self.patch(self.registry['liwan.payments.service'], '_liwan_buy_product_eligible', lambda _service, _company, product: product == self.visit)
        self.patch(self.registry['liwan.payments.buy.link'], '_liwan_buyer_eligible', lambda _link, partner: partner == self.b2c_buyer)
        self.patch(self.registry['liwan.payments.buy.link'], '_liwan_public_product', lambda _link, _product: True)
        self.patch(
            self.registry['liwan.payments.buy.verification'], '_liwan_proof',
            lambda _service, _link, _token: SimpleNamespace(partner_id=self.b2c_buyer),
        )
        return self.env['liwan.payments.buy.link'].with_company(self.company).create({
            'company_id': self.company.id, 'product_id': self.visit.id, 'product_code': self.visit.default_code,
            'min_quantity': 1, 'max_quantity': 3, 'expires_at': fields.Datetime.now() + timedelta(days=1),
            'token_digest': token_digest(token),
        })

    def test_the_refusal_names_the_missing_link_or_the_missing_application(self):
        self.assert_refused(ZATCA_NOT_LINKED)
        set_probe_feature(self, 'finance.enabled', False)
        self.assert_refused(TAX_INVOICING_NEEDS_FINANCE)

    def test_a_linked_company_and_an_unregistered_one_sell_online(self):
        self.onboarded_journal()
        self.online_order()
        self.assertEqual(self.sale_journal.edi_format_ids.mapped('code'), ['sa_zatca'])
        self.sale_journal.sudo().l10n_sa_production_csid_json = False
        self.orders_before += 1
        self.assert_refused(ZATCA_NOT_LINKED)
        self.company.liwan_vat_registered = False
        service = self.env['liwan.payments.service']
        for finance in (True, False):
            set_probe_feature(self, 'finance.enabled', finance)
            self.assertTrue(service._liwan_new_order(self.company, self.b2c_buyer))

    def test_a_link_to_a_test_environment_that_does_not_count_is_refused(self):
        self.onboarded_journal()
        with zatca_test_documents(''):
            self.assert_refused(ZATCA_NOT_LINKED)
        self.online_order()

    def test_a_company_without_a_sales_journal_is_left_to_the_refusal_of_its_pay_link(self):
        self.env['account.journal'].search([('company_id', '=', self.company.id), ('type', '=', 'sale')]).active = False
        order = self.online_order()
        with self.assertRaises(NotInvoiceable):
            self.env['liwan.payments.service']._liwan_payment_path(order)

    @mute_logger(LOGGER)
    def test_an_order_opened_before_keeps_its_pay_link_and_its_payment(self):
        order = self.earlier_order()
        self.assertIn(f'/pay/order/{order.id}', self.env['liwan.payments.service']._liwan_payment_path(order))
        self.assert_waiting(order, self.visitor_pays(order, 115.0), 115.0)

    @mute_logger(LOGGER)
    def test_an_order_older_than_the_vat_registration_is_still_paid(self):
        token = 'r' * 43
        self.company.liwan_vat_registered = False
        self.assertFalse(self.sale_journal.edi_format_ids)
        link = self.buy_link(token)
        path = link._liwan_order('buyer', link._liwan_quote('buyer', 1)['quote_token'], 1)['path']
        order = self.env['liwan.payments.buy.quote'].search([('link_id', '=', link.id)]).order_id
        self.orders_before += 1
        self.company.liwan_vat_registered = True
        self.assertEqual(self.sale_journal.edi_format_ids.mapped('code'), ['sa_zatca'])
        self.assert_refused(ZATCA_NOT_LINKED)
        self.assertEqual(self.env['liwan.payments.service']._liwan_payment_path(order), path)
        again = link._liwan_quote('buyer', 1)
        self.assertEqual(link._liwan_order('buyer', again['quote_token'], 1)['path'], path)
        self.assert_waiting(order, self.visitor_pays(order, order.amount_total), order.amount_total)

    def test_staff_who_issue_a_buy_link_read_what_is_missing(self):
        self.patch(self.registry['liwan.payments.service'], '_liwan_buy_product', lambda _service, _template_id: self.visit)
        self.buy_link('s' * 43)
        self.user_with('buy_link_seller', ['payments.links.manage', 'payments.settings.manage'])
        self.authenticate('buy_link_seller', PASSWORD)
        Link = self.env['liwan.payments.buy.link']
        before = Link.search_count([])
        body = {
            'product_id': self.visit.product_tmpl_id.id, 'customer_id': None, 'min_quantity': 1, 'max_quantity': 3,
            'expires_at': (fields.Datetime.now() + timedelta(days=1)).isoformat() + 'Z',
        }
        for finance, reason in ((True, ZATCA_NOT_LINKED), (False, TAX_INVOICING_NEEDS_FINANCE)):
            with self.subTest(finance=finance):
                set_probe_feature(self, 'finance.enabled', finance)
                answer = self.api('POST', '/api/v1/payments/buy-links', json=body)
                self.assertEqual(
                    (answer.status_code, answer.json().get('code'), answer.json().get('details')), (422, 'invalid', {'reason': reason}), answer.text,
                )
        self.assertEqual(Link.search_count([]), before)
        set_probe_feature(self, 'finance.enabled', True)
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        self.onboarded_journal()
        self.authenticate('buy_link_seller', PASSWORD)
        issued = self.api('POST', '/api/v1/payments/buy-links', json=body)
        self.assertEqual(issued.status_code, 200, issued.text)
        self.assertEqual(Link.search_count([]), before + 1)

    def test_the_journal_of_the_currency_of_the_buyer_decides(self):
        """The first sales journal answers for the riyal buyer alone."""
        self.onboarded_journal()
        dollars = self.usd_journal(self.company)
        self.assert_gate(self.company, False, self.sale_journal)
        self.pay_in_dollars(self.company)
        self.assert_gate(self.company, True, dollars)
        dollars.sudo().l10n_sa_production_csid_json = self.sale_journal.sudo().l10n_sa_production_csid_json
        self.sale_journal.sudo().l10n_sa_production_csid_json = False
        self.assert_gate(self.company, False, dollars)

    def test_a_link_for_any_buyer_opens_while_one_currency_is_linked_and_asks_again_of_the_buyer(self):
        token, prefix = 'h' * 43, '/api/v1/public/payments/buy-links/'
        self.buy_link(token)
        dollars = self.usd_journal(self.company)
        self.assertEqual(self.api('POST', prefix + 'preview', json={'access_token': token}).status_code, 422)
        self.onboarded_journal()
        dollars.sudo().l10n_sa_production_csid_json = self.sale_journal.sudo().l10n_sa_production_csid_json
        self.sale_journal.sudo().l10n_sa_production_csid_json = False
        self.assertEqual(self.api('POST', prefix + 'preview', json={'access_token': token}).status_code, 200)
        purchase = {'access_token': token, 'buyer_token': 'buyer', 'quantity': 1}
        riyals = self.api('POST', prefix + 'quote', json=purchase)
        self.assertEqual((riyals.status_code, riyals.json()), (422, {
            'code': 'invalid', 'message': 'This product is not available for purchase.', 'details': {'reason': 'buy_link_unavailable'},
        }))
        self.pay_in_dollars(self.company)
        quote = self.api('POST', prefix + 'quote', json=purchase)
        self.assertEqual((quote.status_code, quote.json().get('currency')), (200, 'USD'), quote.text)

    def test_a_public_buy_link_is_unavailable_until_the_journal_is_linked(self):
        token, prefix = 'g' * 43, '/api/v1/public/payments/buy-links/'
        link = self.buy_link(token)
        purchase = {'access_token': token, 'buyer_token': 'buyer', 'quantity': 1}
        for finance in (True, False):
            set_probe_feature(self, 'finance.enabled', finance)
            for action, body in (
                ('preview', {'access_token': token}), ('quote', purchase), ('order', {**purchase, 'quote_token': 'q' * 43}),
            ):
                with self.subTest(finance=finance, action=action):
                    answer = self.api('POST', prefix + action, json=body)
                    self.assertEqual((answer.status_code, answer.json()), (422, {
                        'code': 'invalid', 'message': 'This product is not available for purchase.', 'details': {'reason': 'buy_link_unavailable'},
                    }))
        self.assert_no_new_order()
        set_probe_feature(self, 'finance.enabled', True)
        self.onboarded_journal()
        quote = link._liwan_quote('buyer', 1)
        self.assertIn('/pay/order/', link._liwan_order('buyer', quote['quote_token'], 1)['path'])


@tagged('post_install', '-at_install', 'liwan')
class TestRefundCredits(FinanceReceiptCase):
    """The credit note of a refund the gateway made of a cancelled online order."""

    def paid_and_invoiced(self):
        order = self.online_order()
        tx = self.visitor_pays(order, 115.0)
        return order, self.assert_one_matched_invoice(order, tx, 115.0)

    def assert_credited_once(self, order, invoice, refund):
        note = self.credit_notes(invoice)
        self.assertEqual((len(note), note.state, note.amount_total, note.amount_residual), (1, 'posted', 115.0, 0.0))
        self.assertEqual((note.l10n_sa_reason, note._get_reconciled_payments()), ('BR-KSA-17-reason-1', refund.payment_id))
        self.assertIn(invoice.name, note.ref)
        self.assertEqual((refund.liwan_invoice_cause, self.left_open(refund), order._liwan_open_invoiced()), (False, 0.0, 0.0))

    def assert_retried_once_unblocked(self, cause, block, unblock):
        self.onboarded_journal()
        order, invoice = self.paid_and_invoiced()
        block()
        self.env['liwan.payments.service']._liwan_request_cancel(order)
        refund = self.record_refund(order, 115.0, 'FIN-R-1')
        self.assertEqual((refund.payment_id.payment_type, refund.payment_id.amount), ('outbound', 115.0))
        self.assertIn(refund.payment_id.state, ('in_process', 'paid'))
        self.assertEqual((refund.liwan_invoice_cause, order.liwan_refund_due_amount), (cause, 0.0))
        self.assertFalse(self.credit_notes(invoice), 'a refused credit note leaves no draft')
        with self.assertRaises(RefundRefused), self.env.cr.savepoint():
            self.record_refund(order, 115.0, 'FIN-R-2')
        self.finish_due()
        self.assertEqual((refund.liwan_invoice_cause, len(self.credit_notes(invoice))), (cause, 0))
        unblock()
        for _run in range(2):
            self.finish_due()
            self.assert_credited_once(order, invoice, refund)

    @mute_logger(LOGGER, RECEIPT_LOGGER)
    def test_a_refund_of_a_company_no_longer_linked_to_zatca_is_credited_once_it_is(self):
        journal = self.sale_journal.sudo()
        linked = {}

        def unlink():
            linked['csid'] = journal.l10n_sa_production_csid_json
            journal.l10n_sa_production_csid_json = False

        def link():
            journal.l10n_sa_production_csid_json = linked['csid']
        self.assert_retried_once_unblocked('not_linked', unlink, link)

    @mute_logger(LOGGER, RECEIPT_LOGGER)
    def test_a_refund_of_a_company_without_its_seller_data_is_credited_once_it_is_back(self):
        self.assert_retried_once_unblocked(
            'other', lambda: self.company.write({'city': False}), lambda: self.company.write({'city': 'Riyadh'}),
        )

    @mute_logger(LOGGER, RECEIPT_LOGGER)
    def test_a_refund_in_a_locked_sales_period_is_credited_once_it_opens(self):
        def lock(day):
            self.company.sudo().sale_lock_date = day
        self.assert_retried_once_unblocked('other', lambda: lock(fields.Date.today()), lambda: lock(False))

    def assert_refund_refused_by_lock(self, field):
        self.onboarded_journal()
        order, invoice = self.paid_and_invoiced()
        receipt = order.transaction_ids
        self.env['liwan.payments.service']._liwan_request_cancel(order)
        self.assertEqual((order.state, order.liwan_refund_due_amount), ('cancel', 115.0))
        self.assert_recorded(receipt, 115.0)
        self.assertFalse(receipt.child_transaction_ids)
        self.assertFalse(self.credit_notes(invoice))
        self.assertEqual((invoice.state, invoice.amount_total, invoice.amount_residual, self.left_open(receipt)), ('posted', 115.0, 0.0, 0.0))

        def ledger():
            company = [('company_id', '=', self.company.id)]
            lines = receipt.payment_id.move_id.line_ids
            return (
                self.env['account.payment'].search(company), self.env['account.move'].search(company),
                receipt.child_transaction_ids, self.credit_notes(invoice),
                receipt.payment_id, receipt.payment_id.state, receipt.payment_id.amount, receipt.payment_id.move_id.state,
                [(line.id, line.debit, line.credit, line.amount_residual, line.full_reconcile_id.id) for line in lines.sorted('id')],
                invoice.state, invoice.amount_total, invoice.amount_residual, invoice._get_reconciled_payments(),
                self.left_open(receipt), order.liwan_refund_due_amount,
            )

        before = ledger()
        today, old_lock = fields.Date.today(), self.company[field]
        self.force_lock(today, field)
        try:
            # The request rolls back when recording the outbound payment fails, including the done child it made first.
            with self.assertRaises(PostingRefused) as caught, self.env.cr.savepoint():
                self.record_refund(order, 115.0, 'FIN-R-LOCK')
            self.assertEqual((caught.exception.code, caught.exception.field), ('period_locked', 'date'))
            self.env.invalidate_all()
            self.assertEqual(ledger(), before, 'a refused recording must leave every payment, entry and refund due unchanged')
            self.assert_recorded(receipt, 115.0)
        finally:
            self.force_lock(old_lock or None, field)

        refund = self.record_refund(order, 115.0, 'FIN-R-LOCK')
        self.assert_recorded(refund, 115.0)
        self.assertEqual((refund.payment_id.payment_type, order.liwan_refund_due_amount), ('outbound', 0.0))
        self.assertEqual(receipt.child_transaction_ids, refund)
        self.assert_credited_once(order, invoice, refund)
        for _run in range(2):
            self.finish_due()
            self.assertEqual(receipt.child_transaction_ids, refund)
            self.assert_recorded(refund, 115.0)
            self.assert_credited_once(order, invoice, refund)

    def test_a_hard_lock_refuses_the_refund_without_recording_it_and_the_same_reference_can_be_retried(self):
        self.assert_refund_refused_by_lock('hard_lock_date')

    def test_a_fiscal_lock_refuses_the_refund_without_recording_it_and_the_same_reference_can_be_retried(self):
        self.assert_refund_refused_by_lock('fiscalyear_lock_date')

    def test_without_finance_a_refund_and_its_credit_note_are_booked(self):
        self.sale_journal.edi_format_ids = False
        set_probe_feature(self, 'finance.enabled', False)
        order, invoice = self.paid_and_invoiced()
        self.env['liwan.payments.service']._liwan_request_cancel(order)
        refund = self.record_refund(order, 115.0, 'FIN-R-1')
        self.assert_credited_once(order, invoice, refund)


@tagged('post_install', '-at_install', 'liwan')
class TestBranchReceipts(FinanceReceiptCase):
    """What the payment flow makes of an online order of a branch lands in the branch's own sales journal, or waits for one:
    the journal of its parent never stands in."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.branch = cls.env['res.company'].create({
            'name': 'Online Branch', 'parent_id': cls.company.id, 'country_id': cls.company.country_id.id,
            'currency_id': cls.company.currency_id.id,
        })
        cls.env.cr.flush()  # stock gives the branch its own journals here, and the ZATCA format with them
        cls.branch_provider = cls.env['payment.provider'].search([('code', '=', 'paymob'), ('company_id', '=', cls.branch.id)])
        cls.branch_provider.write({
            **PAYMOB_CREDENTIALS, 'paymob_account_country_id': cls.env.ref('base.sa').id, 'state': 'test',
        })
        for company in cls.company | cls.branch:
            cls._unlink_zatca(company)
        cls.branch_journal = cls._journal(cls.branch, 'sale')

    def branch_pays(self, order):
        tx = self.receipt(115.0, provider_id=self.branch_provider.id, sale_order_ids=[Command.set(order.ids)])
        tx.with_user(self.env.ref('base.public_user')).sudo()._liwan_post_process_now()
        self.env.invalidate_all()
        return tx

    def assert_paid_in(self, journal, order, tx):
        invoice = order.invoice_ids
        self.assertEqual((invoice.state, invoice.company_id, invoice.journal_id), ('posted', order.company_id, journal))
        self.assertEqual((invoice.amount_total, invoice.amount_residual, tx.liwan_invoice_cause), (115.0, 0.0, False))
        self.assertEqual(invoice._get_reconciled_payments(), tx.payment_id)
        return invoice

    def test_a_branch_and_its_root_number_their_online_sales_apart(self):
        branch_order, root_order = self.online_order(company=self.branch), self.online_order()
        branch_tx, root_tx = self.branch_pays(branch_order), self.visitor_pays(root_order, 115.0)
        branch_invoice = self.assert_paid_in(self.branch_journal, branch_order, branch_tx)
        root_invoice = self.assert_paid_in(self.sale_journal, root_order, root_tx)
        self.assertNotEqual(branch_invoice.name, root_invoice.name)
        self.assertNotEqual(branch_invoice.sequence_prefix, root_invoice.sequence_prefix)
        self.assertEqual(branch_tx.payment_id.journal_id.company_id, self.branch)

    @mute_logger(RECEIPT_LOGGER)
    def test_a_receipt_of_a_branch_without_its_own_journal_waits_for_one(self):
        order = self.online_order(company=self.branch)
        self.branch_journal.active = False
        tx = self.branch_pays(order)
        self.assert_waiting(order, tx, 115.0, cause='other')
        self.finish_due()
        self.assert_waiting(order, tx, 115.0, cause='other')
        self.branch_journal.active = True
        self.finish_due()
        self.assert_paid_in(self.branch_journal, order, tx)

    @mute_logger(RECEIPT_LOGGER)
    def test_a_receipt_of_a_branch_whose_journal_is_not_linked_waits_although_the_root_is(self):
        zatca = self.env.ref('l10n_sa_edi.edi_sa_zatca')
        (self.sale_journal | self.branch_journal).edi_format_ids = [Command.link(zatca.id)]
        self.onboarded_journal()
        order = self.earlier_order(company=self.branch)
        tx = self.branch_pays(order)
        self.assert_waiting(order, tx, 115.0)
        self.branch_journal.edi_format_ids = [Command.unlink(zatca.id)]
        self.finish_due()
        self.assert_paid_in(self.branch_journal, order, tx)

    def test_a_branch_is_asked_of_its_own_journals_whatever_its_root_is_linked_to(self):
        zatca = self.env.ref('l10n_sa_edi.edi_sa_zatca')
        (self.sale_journal | self.branch_journal).edi_format_ids = [Command.link(zatca.id)]
        self.onboarded_journal()
        self.assert_gate(self.company, False, self.sale_journal)
        self.assert_gate(self.branch, True, self.branch_journal)
        dollars = self.usd_journal(self.branch)
        dollars.sudo().l10n_sa_production_csid_json = self.sale_journal.sudo().l10n_sa_production_csid_json
        self.assert_gate(self.branch, True, self.branch_journal)
        self.pay_in_dollars(self.branch)
        self.assert_gate(self.branch, False, dollars)

    @mute_logger(RECEIPT_LOGGER)
    def test_a_refund_of_an_older_invoice_in_the_journal_of_the_root_is_credited_in_the_branch_one(self):
        order = self.online_order(company=self.branch)
        # As a branch invoice was recorded before it took its branch's own journal.
        with patch.object(type(self.env['account.move']), '_liwan_branch_journal', lambda *_args: self.sale_journal):
            tx = self.branch_pays(order)
        invoice = self.assert_paid_in(self.sale_journal, order, tx)
        self.env['liwan.payments.service']._liwan_request_cancel(order)
        self.branch_journal.active = False
        refunder = self.user_with('branch_refunder', ['payments.orders.read', 'payments.refund'], self.branch)
        refund = self.env['liwan.payments.service'].with_user(refunder)._liwan_record_refund(order, 115.0, 'BRANCH-R-1').sudo()
        self.assertEqual((refund.payment_id.payment_type, refund.payment_id.amount), ('outbound', 115.0))
        self.assertEqual((refund.payment_id.company_id, refund.payment_id.journal_id.company_id), (self.branch, self.branch))
        self.assertIn(refund.payment_id.state, ('in_process', 'paid'))
        self.assertEqual((refund.liwan_invoice_cause, order.liwan_refund_due_amount), ('other', 0.0))
        self.assertFalse(self.credit_notes(invoice))
        self.branch_journal.active = True
        self.finish_due()
        note = self.credit_notes(invoice)
        self.assertEqual((note.state, note.company_id, note.journal_id), ('posted', self.branch, self.branch_journal))
        self.assertEqual((note.amount_total, note.amount_residual, refund.liwan_invoice_cause), (115.0, 0.0, False))


@tagged('post_install', '-at_install', 'liwan')
class TestOrderAuthority(FinanceReceiptCase):
    """What the payment flow may post without a person's right and approval, and that nothing else may."""

    def setUp(self):
        super().setUp()
        self.sale_journal.edi_format_ids = False

    def confirmed_order(self):
        order = self.online_order()
        order.action_confirm()
        return order

    def draft_of(self, order):
        order._force_lines_to_invoice_policy_order()
        return order._create_invoices(final=True)

    def authority(self, orders, moves, asked=None):
        """What ``generated_document`` answers of ``asked`` while ``moves`` of ``orders`` are being posted."""
        asked = moves if asked is None else asked
        answers = []
        with patch.object(self.registry['account.move'], 'action_post', lambda _moves: answers.append(generated_document(asked))):
            self.env['liwan.payments.service']._liwan_post_order_documents(orders, moves)
        return answers

    def refusal_of(self, move):
        """The code that refuses ``move`` when someone posts it."""
        with self.assertRaises(UserError) as caught, self.env.cr.savepoint():
            move.action_post()
        self.assertEqual(move.state, 'draft')
        return caught.exception.code

    def assert_invoiced_without_a_person(self):
        """At the capture, and from the cron once the step that was refused is allowed again."""
        refused = self.refuse('liwan.payments.service', '_liwan_post_order_documents')
        for late in (False, True):
            with self.subTest(late=late):
                refused['on'] = late
                self.mailed.clear()
                order = self.online_order()
                tx = self.visitor_pays(order, 115.0)
                if late:
                    self.assert_waiting(order, tx, 115.0, cause='other')
                    refused['on'] = False
                    self.finish_due()
                invoice = self.assert_one_matched_invoice(order, tx, 115.0)
                self.assertFalse(invoice.liwan_approval_request_id)

    @mute_logger(LOGGER, RECEIPT_LOGGER)
    def test_a_capture_is_invoiced_although_every_invoice_is_reviewed(self):
        self.review_every_invoice()
        self.assert_invoiced_without_a_person()

    @mute_logger(LOGGER, RECEIPT_LOGGER)
    def test_a_capture_is_invoiced_although_a_reviewed_invoice_is_dated_when_it_posts(self):
        self.review_every_invoice(invoice_date_on_post='set_at_post')
        self.assert_invoiced_without_a_person()

    def test_a_staff_draft_posted_while_its_payment_is_recorded_gets_no_authority(self):
        self.review_every_invoice(segregation='off')
        order = self.confirmed_order()
        draft = self.draft_of(order)
        refusals = []
        Transaction = self.registry['payment.transaction']
        create_payment = Transaction._create_payment

        def recording(tx, **values):
            refusals.append(self.refusal_of(draft))
            return create_payment(tx, **values)
        self.patch(Transaction, '_create_payment', recording)
        tx = self.pay(order, 115.0)
        self.assert_recorded(tx, 115.0)
        self.assertEqual((refusals, draft.state, order.invoice_ids), (['approval_required'], 'draft', draft))

    def test_the_authority_is_for_the_documents_of_the_orders_alone(self):
        order, other = self.confirmed_order(), self.confirmed_order()
        draft, second = self.draft_of(order), self.draft_of(other)
        self.assertEqual(self.authority(order, draft), [True])
        self.assertEqual(self.authority(order | other, draft | second, second), [True])
        self.assertFalse(generated_document(draft), 'nothing is being posted any more')
        for label, orders, moves, asked in (
            ('a draft the flow did not make', order, second, draft),
            ('the invoice of another order', order, second, second),
            ('a caller who is not elevated', order, draft, draft.with_user(self.manager)),
            ('no order at all', order.browse(), draft, draft),
        ):
            with self.subTest(label):
                self.assertEqual(self.authority(orders, moves, asked), [False])
        with self.registry.cursor() as cursor:
            self.assertEqual(self.authority(order, draft, draft.with_env(self.env(cr=cursor))), [False])
        draft.invoice_line_ids = [Command.create({'name': 'Not sold', 'quantity': 1, 'price_unit': 5, 'tax_ids': [Command.set(self.sale_vat.ids)]})]
        self.assertEqual(self.authority(order, draft), [False], 'a line from outside the order')
        other.liwan_payment_deadline = False
        self.assertEqual(self.authority(other, second), [False], 'an order this service does not invoice')

    def test_a_deposit_line_is_a_line_of_its_order(self):
        order = self.confirmed_order()
        deposit = order.with_context(downpayment_fixed_amount=40.0)._generate_downpayment_invoices()
        self.assertEqual(self.authority(order, deposit), [True])
        deposit.action_post()
        final = self.draft_of(order)
        self.assertTrue(final.invoice_line_ids.filtered('is_downpayment'))
        self.assertEqual(self.authority(order, final), [True])

    def test_a_document_of_another_company_than_its_order_gets_no_authority(self):
        order = self.confirmed_order()
        foreign = self.make_move(company=self.other_company, post=False)
        foreign.invoice_line_ids.sale_line_ids = order.order_line
        self.assertEqual(self.authority(order, foreign), [False])

    def test_a_draft_with_an_approval_request_gets_no_authority(self):
        self.review_every_invoice(segregation='off')
        order = self.confirmed_order()
        draft = self.draft_of(order)
        requests = self.env['liwan.operation.request'].with_user(self.manager).with_company(self.company)
        requests._liwan_submit_finance(draft.with_env(requests.env), draft.liwan_control_revision)
        self.assertTrue(draft.liwan_approval_request_id)
        self.assertEqual(self.authority(order, draft), [False])

    def invoiced_order(self):
        order = self.confirmed_order()
        invoice = self.draft_of(order)
        invoice.action_post()
        return order, invoice

    def test_only_the_credit_note_the_flow_made_is_posted_without_approval(self):
        order, invoice = self.invoiced_order()
        self.review_every_invoice(segregation='off')
        note, manual = order._liwan_credit_notes(50.0), invoice._reverse_moves([{}])
        self.env['liwan.payments.service']._liwan_post_order_documents(order, note)
        self.assertEqual((note.state, note.liwan_approval_request_id.id), ('posted', False))
        self.assertEqual(self.refusal_of(manual), 'approval_required')

    def test_a_credit_note_that_reverses_no_posted_invoice_of_the_order_gets_no_authority(self):
        order, invoice = self.invoiced_order()
        self.assertEqual(self.authority(order, invoice._reverse_moves([{}])), [True])
        self.assertEqual(self.authority(order, self.make_move('out_refund', post=False)), [False])
        self.assertEqual(self.authority(self.confirmed_order(), invoice._reverse_moves([{}])), [False])
        withdrawn = invoice._reverse_moves([{}])
        invoice.button_draft()
        self.assertEqual(self.authority(order, withdrawn), [False])

    def test_the_authority_keeps_the_period_lock_and_ends_with_a_refusal(self):
        order, _invoice = self.invoiced_order()
        self.review_every_invoice(segregation='off')
        note = order._liwan_credit_notes(115.0)
        self.force_lock('2099-12-31')
        with self.assertRaises(PostingRefused) as caught, self.env.cr.savepoint():
            self.env['liwan.payments.service']._liwan_post_order_documents(order, note)
        self.assertEqual((caught.exception.code, note.state), ('period_locked', 'draft'))
        self.force_lock(None)
        self.assertEqual(self.refusal_of(note), 'approval_required')
