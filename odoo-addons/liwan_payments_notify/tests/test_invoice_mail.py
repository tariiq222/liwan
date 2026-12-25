# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The invoice issued for an online payment reaches its customer once, and counts as sent only with its queued mail."""
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_notify.models.mail_domain import LiwanMailRefused
from odoo.addons.liwan_notify.models.mail_mail import MAX_ENCODED_BYTES
from odoo.addons.liwan_notify.tests.common import make_demo
from odoo.addons.liwan_payments.models.access_service import ORDERS_READ
from odoo.addons.liwan_payments.tests.common import branch_values
from odoo.addons.liwan_payments.tests.test_refunds import LiwanRefundCase
from odoo.addons.liwan_payments_notify.models.invoice_mail import (
    INVOICE_REPORT,
    MAIL_KIND,
)
from odoo.addons.liwan_payments_notify.models.missing_address import KIND
from odoo.addons.sale.models.payment_transaction import (
    PaymentTransaction as StockTransaction,
)

SENDER = 'no-reply@liwanos.example'
PDF = b'%PDF-1.4 invoice'


@tagged('post_install', '-at_install', 'liwan')
class TestInvoiceMail(LiwanRefundCase):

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

    def bells(self, invoice):
        return self.env['mail.message'].search([
            ('model', '=', 'account.move'), ('res_id', '=', invoice.id), ('liwan_notification_kind', '=', KIND),
        ])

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
        original = type(invoice)._liwan_mail_invoice

        def spy(move):
            environments.append((move.env.user, move.env.su, move.env.company))
            return original(move)
        self.patch(type(invoice), '_liwan_mail_invoice', spy)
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

    @staticmethod
    def refuse(*_args, **_kwargs):
        message = 'paused'
        raise LiwanMailRefused(message, 'mail_paused')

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
        items = [item for item in self.bell_items(self.admin) if item['kind'] == KIND]
        self.assertEqual(len(items), 1)
        self.assertIn(invoice.name, items[0]['title'])
        self.assertNotIn(self.customer.name, items[0]['title'])
        self.assertFalse([item for item in self.bell_items(self.employee) if item['kind'] == KIND])
        self.customer.email = 'found@example.test'
        self.run_cron()
        self.run_cron()
        self.assert_mailed(invoice, 'found@example.test')
        self.assertEqual(self.bells(invoice), bells)

    def bell_items(self, user):
        return self.env['liwan.notify.service'].with_user(user).with_company(user.company_id)._liwan_list(50)['items']

    def test_a_reader_who_lost_the_capability_no_longer_sees_the_row(self):
        self.customer.email = False
        self.paid_invoice()
        self.run_cron()
        self.assertTrue([item for item in self.bell_items(self.refunder) if item['kind'] == KIND])
        self.env['liwan.access.service']._liwan_replace_assignments(self.refunder, [])
        self.assertFalse([item for item in self.bell_items(self.refunder) if item['kind'] == KIND])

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

    # --- companies -------------------------------------------------------------------------------------

    def branch_transaction(self):
        """A second company with an issued invoice and the transaction that paid it."""
        branch = self.env['res.company'].create(branch_values('Invoice mail branch', self.env.company))
        # The account is a property per company: without liwan_finance a branch has no default of its own for it.
        self.customer.with_company(branch).property_account_receivable_id = self.customer.property_account_receivable_id
        invoice = self.env['account.move'].with_company(branch).create({
            'move_type': 'out_invoice', 'partner_id': self.customer.id, 'company_id': branch.id,
            'currency_id': self.env.ref('base.SAR').id, 'invoice_date': '2026-10-28',
            'invoice_line_ids': [Command.create({'name': 'Service', 'quantity': 1, 'price_unit': 50.0, 'tax_ids': []})],
        })
        invoice.action_post()
        return invoice, self.paymob_transaction(50.0, invoice_ids=[Command.set(invoice.ids)])

    def test_each_company_renders_and_sends_its_own_invoices(self):
        first = self.paid_invoice()
        second, transaction = self.branch_transaction()
        self.assertNotEqual(first.company_id, second.company_id)
        (transaction | first.transaction_ids)._send_invoice()
        self.assert_mailed(first)
        self.assert_mailed(second)
        self.assertCountEqual(self.rendered, [
            (INVOICE_REPORT, first.id, first.company_id), (INVOICE_REPORT, second.id, second.company_id),
        ])

    def test_a_refused_company_does_not_stop_the_other(self):
        first = self.paid_invoice()
        second, transaction = self.branch_transaction()
        for refused, mailed in ((first, second), (second, first)):
            with self.subTest(refused=refused.company_id.name), self.env.cr.savepoint() as savepoint:
                def sender(service, refused=refused.company_id):
                    return self.refuse() if service.env.company == refused else SENDER
                with patch.object(type(self.env['liwan.mail.send']), '_liwan_sender', sender):
                    (transaction | first.transaction_ids)._send_invoice()
                self.assert_not_mailed(refused)
                self.assert_mailed(mailed)
                savepoint.rollback()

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
