# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The invoice issued for an online payment reaches its customer once, and counts as sent only with its queued mail."""
from datetime import timedelta
from unittest.mock import patch

from odoo import SUPERUSER_ID, Command, api, fields
from odoo.exceptions import UserError
from odoo.tests import RecordCapturer, tagged
from odoo.tools import mute_logger

from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_notify.models.mail_domain import LiwanMailRefused
from odoo.addons.liwan_notify.models.mail_mail import MAX_ENCODED_BYTES
from odoo.addons.liwan_notify.tests.common import make_demo
from odoo.addons.liwan_payments.models.access_service import ORDERS_READ
from odoo.addons.liwan_payments.tests.test_refunds import LiwanRefundCase
from odoo.addons.liwan_payments.tests.test_saved_cards import CommittedChargeCase
from odoo.addons.liwan_payments.tests.test_statement import StatementBooksCase
from odoo.addons.liwan_payments_notify.models import invoice_mail
from odoo.addons.liwan_payments_notify.models.invoice_mail import (
    INVOICE_REPORT,
    MAIL_KIND,
)
from odoo.addons.liwan_payments_notify.models.unmailed_notice import KIND
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT
from odoo.addons.sale.models.payment_transaction import (
    PaymentTransaction as StockTransaction,
)

SENDER = 'no-reply@liwanos.example'
PDF = b'%PDF-1.4 invoice'


class InvoiceMailCase(LiwanRefundCase):
    """The online-order fixture with a sender and a stand-in for the PDF engine."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ir.config_parameter'].set_param('mail.default.from', SENDER)
        cls.Transaction = cls.env['payment.transaction']

    def setUp(self):
        super().setUp()
        self.unrenderable = self.env['account.move']  # the invoices whose render fails
        self.rendered = []  # (report, invoice id, company) of every render
        self.pdf = PDF

        def render(reports, report_ref, res_ids=None, data=None):
            self.rendered.append((report_ref, *res_ids, reports.env.company))
            if self.unrenderable & self.env['account.move'].browse(res_ids):
                message = f'wkhtmltopdf failed for {self.customer.name}'
                raise UserError(message)
            return self.pdf, 'pdf'
        self.patch(type(self.env['ir.actions.report']), '_render_qweb_pdf', render)

    # --- helpers ---------------------------------------------------------------------------------------

    def run_cron(self):
        self.Transaction._cron_send_invoice()

    def paid_invoice(self, amount=115.0, **order_values):
        """The invoice stock issued for a new online order once it was paid."""
        order = self.online_order(**order_values)
        self.pay(order, amount)
        invoice = order.invoice_ids
        self.assertEqual((len(invoice), invoice.state, invoice.is_move_sent), (1, 'posted', False))
        return invoice

    def mails(self, invoices):
        return self.env['mail.mail'].search([
            ('model', '=', 'account.move'), ('res_id', 'in', invoices.ids), ('liwan_kind', '=', MAIL_KIND),
        ])

    def bells(self, invoice, kind=KIND):
        return self.env['mail.message'].search([
            ('model', '=', 'account.move'), ('res_id', '=', invoice.id), ('liwan_notification_kind', '=', kind),
        ])

    def bell_titles(self, user, companies=None, kind=KIND):
        """The titles of the rows of ``kind`` ``user`` sees while working in ``companies`` (its own by default)."""
        service = self.env['liwan.notify.service'].with_user(user).with_context(
            allowed_company_ids=(companies or user.company_id).ids,
        )
        return [item['title'] for item in service._liwan_list(50)['items'] if item['kind'] == kind]

    def assert_mailed(self, invoice, address='payer@example.test'):
        invoice.invalidate_recordset(['is_move_sent'])
        mail = self.mails(invoice)
        self.assertEqual((len(mail), mail.email_to, invoice.is_move_sent), (1, address, True))
        return mail

    def assert_not_mailed(self, invoices):
        invoices.invalidate_recordset(['is_move_sent'])
        self.assertFalse(self.mails(invoices))
        self.assertFalse(any(invoices.mapped('is_move_sent')))

    def replace_send(self, behaviour):
        return patch.object(type(self.env['liwan.mail.send']), '_liwan_send', autospec=True, side_effect=behaviour)

    @staticmethod
    def refuse(*_args, **_kwargs):
        message = 'paused'
        raise LiwanMailRefused(message, 'mail_paused')

    def woken(self):
        """Captures the wake-ups of the stock cron."""
        cron = self.env.ref('sale.send_invoice_cron')
        return RecordCapturer(self.env['ir.cron.trigger'], [('cron_id', '=', cron.id)])

    def woken_to_finish(self):
        """Captures the wake-ups of the finishing cron, which mails the credit notes of refunds."""
        cron = self.env.ref('liwan_payments.ir_cron_finish_due_invoices')
        return RecordCapturer(self.env['ir.cron.trigger'], [('cron_id', '=', cron.id)])


@tagged('post_install', '-at_install', 'liwan')
class TestInvoiceMail(InvoiceMailCase):

    # --- the mail --------------------------------------------------------------------------------------

    def test_a_paid_order_mails_its_invoice_once(self):
        order = self.online_order()
        tx = self.pay(order, 115.0)
        self.run_cron()
        invoice = order.invoice_ids
        mail = self.assert_mailed(invoice)
        self.assertEqual((mail.liwan_kind, mail.email_from, mail.state), ('payments.invoice', SENDER, 'outgoing'))
        self.assertEqual((len(mail.attachment_ids), mail.attachment_ids.raw), (1, PDF))
        self.assertTrue(mail.attachment_ids.name.endswith('.pdf'))
        self.assertIn(invoice.name, mail.subject)
        body = str(mail.body_html)
        self.assertLess(body.index('dir="rtl"'), body.index('dir="ltr"'))
        self.assertEqual(body.count(invoice.name), 2)
        self.assertNotIn('/pay/invoice/', body)
        # The gateway sends its notification again and the cron runs again.
        tx._process('paymob', self.paymob_notification(tx, 11500))
        tx._post_process()
        self.run_cron()
        self.assertEqual(self.assert_mailed(invoice), mail)
        self.assertEqual(self.rendered, [(INVOICE_REPORT, invoice.id, invoice.company_id)])

    def name_files_as_zatca(self):
        """Both stock names of a Saudi invoice as l10n_sa_edi, which this bridge does not depend on, builds them."""
        move = type(self.env['account.move'])
        self.patch(move, '_get_report_base_filename', lambda invoice: f'{invoice.company_id.vat}_20261225T235747_INV')
        self.patch(move, '_get_invoice_report_filename', lambda invoice, extension='pdf', report=None: (
            f'{invoice.company_id.vat}_20261225T235747_INV.{extension}'
        ))

    def test_a_company_without_a_vat_number_mails_a_readable_file_name(self):
        self.name_files_as_zatca()
        invoice = self.paid_invoice()
        invoice.company_id.vat = False
        self.run_cron()
        name = self.assert_mailed(invoice).attachment_ids.name
        self.assertIn(invoice.name.replace('/', '_'), name)
        self.assertTrue(name.endswith('.pdf'))
        for unwanted in ('False', '/', '\\'):
            self.assertNotIn(unwanted, name)

    def test_a_company_with_a_vat_number_keeps_the_zatca_file_name(self):
        self.name_files_as_zatca()
        invoice = self.paid_invoice()
        invoice.company_id.vat = '300000000000003'
        self.run_cron()
        self.assertEqual(self.assert_mailed(invoice).attachment_ids.name, '300000000000003_20261225T235747_INV.pdf')

    def test_the_mail_needs_no_finance_feature(self):
        if 'liwan.finance.settings' in self.env:  # the bridge alone has no Finance at all
            set_probe_feature(self, key='finance.enabled', enabled=False)
        invoice = self.paid_invoice()
        self.run_cron()
        self.assert_mailed(invoice)

    def test_a_deposit_and_a_final_invoice_each_get_their_mail(self):
        order = self.online_order(prepayment_percent=0.3)
        self.pay(order, 34.5)
        self.run_cron()
        deposit = order.invoice_ids
        first = self.assert_mailed(deposit)
        self.pay(order, 80.5)
        self.run_cron()
        final = order.invoice_ids - deposit
        self.assertEqual(len(final), 1)
        self.assertNotEqual(self.assert_mailed(final), first)
        self.assertEqual(self.assert_mailed(deposit), first)

    def test_no_mail_without_a_kind_is_built_for_the_invoice(self):
        invoice = self.paid_invoice()
        self.run_cron()
        mails = self.env['mail.mail'].search([('model', '=', 'account.move'), ('res_id', '=', invoice.id)])
        self.assertEqual(mails.mapped('liwan_kind'), [MAIL_KIND])

    def test_the_stock_cron_runs_the_mail_as_the_superuser(self):
        cron = self.env.ref('sale.send_invoice_cron')
        self.assertEqual((cron.user_id, cron.active), (self.env.ref('base.user_root'), True))
        invoice = self.paid_invoice()
        environments = []
        original = type(invoice)._liwan_queue_mail

        def spy(move, mail):
            environments.append((move.env.user, move.env.su, move.env.company))
            return original(move, mail)
        self.patch(type(invoice), '_liwan_queue_mail', spy)
        cron.with_user(cron.user_id).ir_actions_server_id.run()
        self.assertEqual(environments, [(self.env.ref('base.user_root'), True, invoice.company_id)])
        self.assertEqual(self.assert_mailed(invoice).author_id, self.env.ref('base.partner_root'))

    def test_a_large_pdf_goes_as_the_pay_page_of_the_paid_invoice(self):
        self.pdf = PDF + b'x' * MAX_ENCODED_BYTES
        invoice = self.paid_invoice()
        self.run_cron()
        mail = self.assert_mailed(invoice)
        self.assertFalse(mail.attachment_ids)
        path = f'/pay/invoice/{invoice.id}?access_token={invoice.access_token}'
        self.assertIn(f'{invoice.get_base_url()}{path}', str(mail.body_html))
        answer = self.api('GET', self.summary_url(invoice))
        self.assertEqual(answer.status_code, 200)
        self.assertEqual((answer.json()['status'], answer.json()['options']), ('paid', []))
        started = self.api('POST', self.start_url(invoice), json={
            'access_token': invoice.access_token, 'provider_id': self.paymob.id, 'payment_method_id': self.card.id,
        })
        self.assertEqual((started.status_code, started.json()['code']), (409, 'not_payable'))

    def test_an_invoice_staff_issued_earlier_is_mailed_once_when_its_order_is_paid_online(self):
        order = self.online_order()
        order.action_confirm()
        invoice = order._create_invoices()
        invoice.action_post()
        # As the settlement of liwan_sales leaves it: the receipt of the order carries the invoice it settles.
        tx = self.paymob_transaction(115.0, sale_order_ids=[Command.set(order.ids)], invoice_ids=[Command.set(invoice.ids)])
        self.run_cron()
        self.assert_not_mailed(invoice)
        tx._process('paymob', self.paymob_notification(tx, 11500))
        tx._post_process()
        self.assertEqual(tx.invoice_ids, invoice)
        self.run_cron()
        self.run_cron()
        self.assert_mailed(invoice)

    def test_only_a_transaction_of_a_confirmed_order_is_mailed(self):
        self.invoice.partner_id.email = 'payer@example.test'
        for orders in (self.env['sale.order'], self.online_order()):
            tx = self.paymob_transaction(115.0, invoice_ids=[Command.set(self.invoice.ids)], sale_order_ids=[Command.set(orders.ids)])
            tx._send_invoice()
            self.assert_not_mailed(self.invoice)
        self.assertFalse(self.rendered)
        orders.action_confirm()
        tx._send_invoice()
        self.assert_mailed(self.invoice)

    # --- the tenant ------------------------------------------------------------------------------------

    def test_a_tenant_that_is_not_active_mails_and_rings_nothing_until_it_is(self):
        invoice = self.paid_invoice()
        profile = self.env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True})
        active = {'status': 'active', 'suspension_reason': False, 'valid_until': False}
        held = (
            {'status': 'suspended', 'suspension_reason': 'non_payment'},
            {'status': 'suspended', 'suspension_reason': 'vendor'},
            {'valid_until': fields.Date.today() - timedelta(days=2)},
        )
        for email in (False, 'payer@example.test'):
            self.customer.email = email
            for state in held:
                with self.subTest(email=email, **state):
                    profile.write(state)
                    self.run_cron()
                    self.assert_not_mailed(invoice)
                    self.assertFalse(self.bells(invoice))
                    self.assertFalse(self.rendered)
                profile.write(active)
        self.run_cron()
        self.assert_mailed(invoice)

    # --- the sender ------------------------------------------------------------------------------------

    def test_nothing_is_rendered_or_marked_without_a_sender(self):
        invoices = self.paid_invoice() | self.paid_invoice()
        send = type(self.env['liwan.mail.send'])
        for sender in (lambda _service: None, self.refuse):
            with patch.object(send, '_liwan_sender', autospec=True, side_effect=sender) as asked:
                self.run_cron()
            self.assert_not_mailed(invoices)
            self.assertEqual(asked.call_count, 1, 'the sender is asked once per company')
        self.assertFalse(self.rendered)
        self.run_cron()
        for invoice in invoices:
            self.assert_mailed(invoice)

    def test_a_demo_mails_nothing(self):
        invoice = self.paid_invoice()
        make_demo(self.env)
        self.run_cron()
        self.assert_not_mailed(invoice)
        self.assertFalse(self.rendered)

    def test_an_invoice_is_never_marked_without_its_queued_row(self):
        def fail(*_args, **_kwargs):
            message = 'the queue failed'
            raise ValueError(message)

        def undone(service, *args, **kwargs):
            queue(service, *args, **kwargs)
            fail()
        invoice = self.paid_invoice()
        queue = type(self.env['liwan.mail.send'])._liwan_send
        for behaviour in (lambda service, *_args, **_kwargs: service.env['mail.mail'], self.refuse, fail, undone):
            with self.replace_send(behaviour) as send:
                self.run_cron()
            self.assertEqual(send.call_count, 1)
            self.assert_not_mailed(invoice)
        self.run_cron()
        self.assert_mailed(invoice)

    # --- the address -----------------------------------------------------------------------------------

    def test_a_customer_without_an_address_rings_the_order_readers_once_and_is_mailed_later(self):
        self.customer.email = 'not an address'
        invoice = self.paid_invoice()
        self.run_cron()
        self.run_cron()
        self.assert_not_mailed(invoice)
        self.assertFalse(self.rendered)
        readers = self.env['liwan.access.service']._liwan_users_with_capability(invoice.company_id, ORDERS_READ)
        self.assertIn(self.admin, readers)
        self.assertNotIn(self.employee, readers)
        bells = self.bells(invoice)
        self.assertEqual((len(bells), bells.partner_ids), (len(readers), readers.partner_id))
        [title] = self.bell_titles(self.admin)
        self.assertIn(invoice.name, title)
        self.assertIn(invoice.company_id.name, title)
        self.assertNotIn(self.customer.name, title)
        self.assertEqual(self.bell_titles(self.employee), [])
        self.customer.email = 'found@example.test'
        self.run_cron()
        self.run_cron()
        self.assert_mailed(invoice, 'found@example.test')
        self.assertEqual(self.bells(invoice), bells)

    def test_a_reader_who_lost_the_capability_no_longer_sees_the_row(self):
        self.customer.email = False
        self.paid_invoice()
        self.run_cron()
        self.assertEqual(len(self.bell_titles(self.refunder)), 1)
        self.env['liwan.access.service']._liwan_replace_assignments(self.refunder, [])
        self.assertEqual(self.bell_titles(self.refunder), [])

    def test_a_contact_without_an_address_that_changed_company_is_mailed_at_its_booked_customer(self):
        booked, present = self.env['res.partner'].create([
            {'name': 'Booked customer', 'is_company': True, 'email': 'booked@example.test'},
            {'name': 'Present company', 'is_company': True, 'email': 'present@example.test'},
        ])
        booked.property_product_pricelist = self.customer.property_product_pricelist
        contact = self.env['res.partner'].create({'name': 'Contact', 'parent_id': booked.id})
        self.patch(type(self), 'customer', contact)  # whom the fixture sells to and charges
        invoice = self.paid_invoice()
        self.assertEqual((invoice.partner_id, invoice.commercial_partner_id), (contact, booked))
        contact.parent_id = present
        self.run_cron()
        self.assert_mailed(invoice, 'booked@example.test')

    # --- a reset to draft ------------------------------------------------------------------------------

    def test_a_reset_to_draft_cancels_the_waiting_mail_and_the_next_posting_is_mailed(self):
        invoice = self.paid_invoice()
        self.run_cron()
        waiting = self.assert_mailed(invoice)
        invoice.button_draft()
        self.assertEqual((waiting.state, invoice.is_move_sent), ('cancel', False))
        invoice.action_post()
        self.run_cron()
        self.assertTrue(invoice.is_move_sent)
        self.assertEqual((self.mails(invoice) - waiting).mapped('state'), ['outgoing'])

    def test_a_reset_to_draft_after_the_mail_left_keeps_the_invoice_sent(self):
        invoice = self.paid_invoice()
        self.run_cron()
        left = self.assert_mailed(invoice)
        left.state = 'sent'
        invoice.button_draft()
        invoice.action_post()
        self.run_cron()
        self.assertEqual((self.assert_mailed(invoice), left.state), (left, 'sent'))

    # --- failures --------------------------------------------------------------------------------------

    def test_an_invoice_that_cannot_be_rendered_holds_no_other_back(self):
        failing, other = self.paid_invoice(), self.paid_invoice()
        self.unrenderable = failing
        self.run_cron()
        self.assert_not_mailed(failing)
        self.assert_mailed(other)
        self.unrenderable = self.env['account.move']
        self.run_cron()
        self.assert_mailed(failing)
        self.assert_mailed(other)

    def test_every_pdf_is_rendered_before_the_slot_lock_is_taken(self):
        for _index in range(3):
            self.paid_invoice()
        send = type(self.env['liwan.mail.send'])
        lock = send._liwan_lock_slots
        renders_at_lock = []

        def take(service):
            renders_at_lock.append(len(self.rendered))
            return lock(service)
        with patch.object(send, '_liwan_lock_slots', take):
            self.run_cron()
        self.assertEqual(renders_at_lock, [3, 3, 3])

    def test_one_run_takes_a_bounded_batch_and_wakes_the_cron_for_the_rest(self):
        invoices = self.env['account.move'].union(*(self.paid_invoice() for _index in range(5)))
        with patch.object(invoice_mail, 'MAX_INVOICES_PER_RUN', 2):
            for mailed, wakes in ((2, True), (4, True), (5, False)):
                with self.woken() as woken:
                    self.run_cron()
                self.assertEqual((len(self.mails(invoices)), len(self.rendered), bool(woken.records)), (mailed, mailed, wakes))

    def test_a_batch_that_queues_nothing_never_wakes_the_cron_and_does_not_keep_the_others_out(self):
        self.unrenderable = self.paid_invoice() | self.paid_invoice()
        others = self.env['account.move'].union(*(self.paid_invoice() for _index in range(3)))
        with patch.object(invoice_mail, 'MAX_INVOICES_PER_RUN', 2):
            # The worst draw: the ones that always fail.
            with patch.object(invoice_mail.random, 'sample', lambda _ids, size: self.unrenderable.ids[:size]), self.woken() as woken:
                self.run_cron()
            self.assertFalse(woken.records)
            self.assertEqual((len(self.rendered), self.mails(others)), (2, self.env['mail.mail']))
            # A run that woke the cron queued at least one, so the immediate reruns end; later runs draw again.
            for _day in range(100):
                before = len(self.mails(others))
                with self.woken() as woken:
                    self.run_cron()
                self.assertFalse(woken.records and len(self.mails(others)) == before)
                if len(self.mails(others)) == len(others):
                    break
        for invoice in others:
            self.assert_mailed(invoice)
        self.assert_not_mailed(self.unrenderable)

    def test_invoices_without_an_address_take_no_place_in_the_batch_and_wake_nothing(self):
        silent = self.paid_invoice() | self.paid_invoice()
        other = self.paid_invoice()
        address = type(other)._liwan_mail_address
        with patch.object(type(other), '_liwan_mail_address', lambda move: None if move in silent else address(move)), \
                patch.object(invoice_mail, 'MAX_INVOICES_PER_RUN', 1), self.woken() as woken:
            self.run_cron()
        self.assert_mailed(other)
        self.assert_not_mailed(silent)
        self.assertFalse(woken.records)

    def test_an_invoice_another_run_holds_is_left_to_the_next(self):
        invoice = self.paid_invoice()
        with patch.object(type(invoice), 'try_lock_for_update', lambda moves, **_: moves.browse()):
            self.run_cron()
        self.assert_not_mailed(invoice)
        self.assertFalse(self.rendered)
        self.run_cron()
        self.assert_mailed(invoice)

    def test_the_sent_flag_is_read_again_under_the_lock(self):
        invoice = self.paid_invoice()
        lock = type(invoice).try_lock_for_update

        def sent_meanwhile(moves, **kwargs):
            locked = lock(moves, **kwargs)
            self.env.cr.execute('UPDATE account_move SET is_move_sent = TRUE WHERE id IN %s', [tuple(moves.ids)])
            return locked
        with patch.object(type(invoice), 'try_lock_for_update', sent_meanwhile):
            self.run_cron()
        self.assertFalse(self.rendered)
        self.assertFalse(self.mails(invoice))

    def test_the_mail_works_inside_a_caller_savepoint(self):
        """The hourly run of online payments calls the seam inside a savepoint of its own; undoing it undoes both halves."""
        invoice = self.paid_invoice()
        with self.assertRaises(ValueError), self.env.cr.savepoint():
            invoice.transaction_ids._send_invoice()
            self.assert_mailed(invoice)
            message = 'the caller failed'
            raise ValueError(message)
        self.assert_not_mailed(invoice)
        with self.env.cr.savepoint():
            invoice.transaction_ids._send_invoice()
        self.assert_mailed(invoice)

    def test_no_log_line_names_the_customer_or_the_invoice_content(self):
        self.customer.write({'name': 'Secret Customer', 'email': False})
        failing, mailed = self.paid_invoice(), self.paid_invoice()
        self.unrenderable = failing
        with self.assertLogs('odoo', 'INFO') as logs:
            self.run_cron()
            self.customer.email = 'secret.customer@example.test'
            self.run_cron()
            with self.replace_send(self.refuse):
                self.run_cron()
        self.assert_mailed(mailed, 'secret.customer@example.test')
        output = '\n'.join(logs.output)
        self.assertIn(f'payment invoice {failing.id} not mailed (UserError)', output)
        for secret in ('Secret', 'secret.customer', self.service.name, failing.access_token, mailed.access_token, '115.0'):
            self.assertNotIn(secret, output)

    # --- canaries of the workaround over stock Odoo ------------------------------------------------------

    def test_canary_the_stock_cron_still_sends_through_the_override(self):
        invoice = self.paid_invoice()
        with patch.object(type(self.Transaction), '_send_invoice', autospec=True) as send:
            self.run_cron()
        self.assertEqual([call.args[0] for call in send.call_args_list], [invoice.transaction_ids])

    def test_canary_stock_still_marks_an_invoice_sent_before_it_builds_its_own_mail(self):
        invoice = self.paid_invoice()
        marked = []

        def build(_send, invoices, **_kwargs):
            marked.append((invoices, invoices.is_move_sent))
        with patch.object(type(self.env['account.move.send']), '_generate_and_send_invoices', build):
            StockTransaction._send_invoice(invoice.transaction_ids)
        self.assertEqual(marked, [(invoice, True)])


@tagged('post_install', '-at_install', 'liwan')
class TestInvoiceMailCompanies(InvoiceMailCase, StatementBooksCase):
    """A branch and a second root company, each with its own books, beside the fixture's company."""

    def paid_in(self, company):
        """An issued invoice of ``company`` and the transaction that paid its confirmed order."""
        invoice = self.invoice_in(company, self.customer)
        order = self.env['sale.order'].with_company(company).create({
            'company_id': company.id, 'partner_id': self.customer.id, 'state': 'sale',
        })
        links = {'invoice_ids': [Command.set(invoice.ids)], 'sale_order_ids': [Command.set(order.ids)]}
        return invoice, self.paymob_transaction(115.0, **links)

    def paid_everywhere(self):
        """``(invoices by company, their transactions)`` of the three companies."""
        first = self.paid_invoice()
        invoices, transactions = {first.company_id: first}, first.transaction_ids
        for company in (self.branch, self.second_root):
            invoices[company], transaction = self.paid_in(company)
            transactions |= transaction
        return invoices, transactions

    def test_each_company_renders_and_sends_its_own_invoices_under_its_own_name(self):
        invoices, transactions = self.paid_everywhere()
        self.assertEqual((self.second_root.root_id, self.branch.root_id), (self.second_root, self.root))
        transactions._send_invoice()
        self.assertCountEqual(self.rendered, [(INVOICE_REPORT, invoice.id, company) for company, invoice in invoices.items()])
        for company, invoice in invoices.items():
            body = str(self.assert_mailed(invoice).body_html)
            self.assertEqual(body.count(company.name), 2)
            for other in invoices.keys() - {company}:
                self.assertNotIn(other.name, body)

    def test_a_refused_company_does_not_stop_the_others(self):
        invoices, transactions = self.paid_everywhere()
        for refused in invoices:
            with self.subTest(refused=refused.name), self.env.cr.savepoint() as savepoint:
                def sender(service, refused=refused):
                    return self.refuse() if service.env.company == refused else SENDER
                with patch.object(type(self.env['liwan.mail.send']), '_liwan_sender', sender):
                    transactions._send_invoice()
                for company, invoice in invoices.items():
                    if company == refused:
                        self.assert_not_mailed(invoice)
                    else:
                        self.assert_mailed(invoice)
                savepoint.rollback()

    def test_the_batch_is_bounded_across_companies(self):
        _invoices, transactions = self.paid_everywhere()
        with patch.object(invoice_mail, 'MAX_INVOICES_PER_RUN', 1), self.woken() as woken:
            transactions._send_invoice()
        self.assertEqual((len(self.rendered), len(self.mails(transactions.invoice_ids)), len(woken.records)), (1, 1, 1))

    def test_the_bell_names_the_company_and_shows_only_where_the_reader_holds_the_capability(self):
        self.customer.email = False
        invoices, transactions = self.paid_everywhere()
        both = self.root | self.second_root
        reader = self.payments_user('mail_two_roots', ('payments.orders.read',), self.root, both)
        role = self.env['liwan.access.assignment'].search([('user_id', '=', reader.id)]).role_id
        second = self.env['liwan.access.assignment'].create({
            'user_id': reader.id, 'role_id': role.id, 'company_id': self.second_root.id,
        })
        transactions._send_invoice()
        # A capability is judged from the company the reader works in, the first one here; another root is never under it.
        for company in both:
            [title] = self.bell_titles(reader, company | both)
            self.assertIn(f'«{invoices[company].name}» من «{company.name}»', title)
        second.unlink()
        self.assertEqual(self.bell_titles(reader, self.second_root | both), [])
        self.assertEqual(len(self.bell_titles(reader, self.root | both)), 1)


@tagged('post_install', '-at_install', 'liwan')
class TestInvoiceMailOnRealCursors(CommittedChargeCase):
    """Two runs at once on cursors of their own: the row lock and the snapshot let one of them mail the invoice."""

    def paid_world(self):
        """The committed world with an address, and its invoice paid by the transaction of a confirmed order."""
        world = self.committed_world()
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, world.context)
            env['res.partner'].browse(world.partner_id).email = 'committed@example.test'
            product = env['product.product'].create({
                'name': world.label, 'type': 'service', 'list_price': 115.0, 'taxes_id': [Command.clear()],
            })
            service = env['liwan.payments.service']
            order = service._liwan_new_order(env.company, env['res.partner'].browse(world.partner_id))
            service._liwan_add_line(order, product)
            order = env['sale.order'].browse(order.id)
            order.action_confirm()
            tx = env['payment.transaction'].create({
                'provider_id': world.provider_id, 'payment_method_id': env.ref('payment.payment_method_card').id,
                'reference': world.label, 'amount': 115.0, 'currency_id': env.ref('base.SAR').id, 'partner_id': world.partner_id,
                'invoice_ids': [Command.set([world.move_id])], 'sale_order_ids': [Command.set(order.ids)],
            })
            world.order_id, world.product_id, world.tx_id = order.id, product.id, tx.id
        return world

    def discard(self, world):
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, world.context)
            mails = env['mail.mail'].search([('model', '=', 'account.move'), ('res_id', '=', world.move_id)])
            mails.attachment_ids.unlink()
            mails.unlink()
            env['payment.transaction'].browse(world.tx_id).unlink()
            order = env['sale.order'].browse(world.order_id)
            order._action_cancel()
            order.unlink()
            env['product.product'].browse(world.product_id).product_tmpl_id.unlink()
        super().discard(world)

    def send(self, cursor, world):
        api.Environment(cursor, SUPERUSER_ID, world.context)['payment.transaction'].browse(world.tx_id)._send_invoice()

    def outcome(self, cursor, world):
        """``(mails, sent)`` as ``cursor`` sees them."""
        env = api.Environment(cursor, SUPERUSER_ID, world.context)
        mails = env['mail.mail'].search_count([
            ('model', '=', 'account.move'), ('res_id', '=', world.move_id), ('liwan_kind', '=', MAIL_KIND),
        ])
        return mails, env['account.move'].browse(world.move_id).is_move_sent

    @mute_logger('odoo.sql_db')
    def test_two_runs_at_once_mail_the_invoice_once(self):
        # Nothing may leave this machine: the row stays queued after the real commit.
        self.patch(type(self.env['mail.mail']), 'send_after_commit', lambda _mails: None)
        self.patch(type(self.env['liwan.mail.send']), '_liwan_sender', lambda _service: SENDER)
        self.patch(type(self.env['ir.actions.report']), '_render_qweb_pdf', lambda *_args, **_kwargs: (PDF, 'pdf'))
        world = self.paid_world()
        try:
            with self.registry.cursor() as first, self.registry.cursor() as second:
                self.assertEqual(self.outcome(second, world), (0, False))  # the snapshot of the second run
                self.send(first, world)
                self.send(second, world)
                self.assertEqual(self.outcome(second, world), (0, False), 'the invoice is locked by the first run')
                first.commit()
                self.send(second, world)
                self.assertEqual(self.outcome(second, world), (0, False), 'its row changed after the snapshot')
                second.rollback()
                self.send(second, world)
                second.commit()
                self.assertEqual(self.outcome(second, world), (1, True))
        finally:
            self.discard(world)

    @mute_logger('odoo.sql_db')
    def test_two_resends_at_once_mail_the_invoice_once_more(self):
        self.patch(type(self.env['mail.mail']), 'send_after_commit', lambda _mails: None)
        self.patch(type(self.env['liwan.mail.send']), '_liwan_sender', lambda _service: SENDER)
        self.patch(type(self.env['ir.actions.report']), '_render_qweb_pdf', lambda *_args, **_kwargs: (PDF, 'pdf'))

        def resend(cursor, world):
            move = api.Environment(cursor, SUPERUSER_ID, world.context)['account.move'].browse(world.move_id)
            return move._liwan_mail_to_customer(resend=True)[move.id].code
        world = self.paid_world()
        try:
            with self.registry.cursor() as first, self.registry.cursor() as second:
                self.assertEqual(resend(first, world), 'queued')
                api.Environment(first, SUPERUSER_ID, world.context)['mail.mail'].search([
                    ('model', '=', 'account.move'), ('res_id', '=', world.move_id),
                ]).state = 'sent'
                first.commit()
                self.assertEqual(self.outcome(second, world), (1, True))  # the snapshot of the second resend
                self.assertEqual(resend(first, world), 'queued')
                self.assertEqual(resend(second, world), 'busy', 'the invoice is locked by the first resend')
                first.commit()
                self.assertEqual(resend(second, world), 'busy', 'its row changed after the snapshot')
                second.rollback()
                self.assertEqual(resend(second, world), 'waiting')
                self.assertEqual(self.outcome(second, world), (2, True))
        finally:
            self.discard(world)
