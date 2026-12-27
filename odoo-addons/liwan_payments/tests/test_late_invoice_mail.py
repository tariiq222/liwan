# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The hourly run offers the issued invoices of online payments to the mail for thirty days, whoever sends the mail."""
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import LiwanOrderCase
from .invoice_mail_common import MailRuns
from .receipt_common import LOGGER, RECEIPT_LOGGER, ReceiptMoves
from odoo.addons.liwan_payments.models import order_finish
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

AUTOMATIC_INVOICE = 'sale.automatic_invoice'
FINISH_LOGGER = 'odoo.addons.liwan_payments.models.order_finish'


@tagged('post_install', '-at_install', 'liwan')
class TestLateInvoiceMail(MailRuns, ReceiptMoves, LiwanOrderCase):

    def setUp(self):
        super().setUp()
        self.env['ir.config_parameter'].sudo().set_param(AUTOMATIC_INVOICE, 'True')
        self.ready = {'on': True}
        self.patch(type(self.env['account.move']), '_is_ready_to_be_sent', lambda move: self.ready['on'])

    def paid(self, count=1):
        """The recorded payments of ``count`` new online orders, each with its issued invoice."""
        receipts = self.env['payment.transaction'].union(*(self.captured(self.online_order(), 115.0) for _index in range(count)))
        self.assertEqual((len(receipts.invoice_ids), set(receipts.invoice_ids.mapped('state'))), (count, {'posted'}))
        self.assertFalse(any(receipts.mapped('liwan_invoice_tried_at')), 'none of these payments ever waited')
        return receipts

    def refuse_the_mail(self, refused):
        """Make the mail fail as a whole while it is offered one of the invoices ``refused``."""
        mail = type(refused)._liwan_mail_online_documents

        def failing(moves):
            if moves & refused:
                message = 'the mail failed'
                raise UserError(message)
            return mail(moves)
        self.patch(type(refused), '_liwan_mail_online_documents', failing)

    def test_an_invoice_that_becomes_ready_late_is_mailed_once_within_thirty_days_of_the_payment(self):
        for days, mails in ((3, 1), (29, 1), (31, 0)):
            with self.subTest(days=days):
                receipt = self.paid()
                self.ready['on'] = False
                self.run_jobs()
                self.let_days_pass(receipt, days)
                self.ready['on'] = True
                self.mailed.clear()
                self.run_jobs()
                self.run_jobs()
                self.assertEqual(self.mailed, receipt.invoice_ids.ids * mails)

    @mute_logger(LOGGER, RECEIPT_LOGGER)
    def test_the_thirty_days_count_from_the_last_try_of_a_receipt_that_waited(self):
        for days, mails in ((29, 1), (31, 0)):
            with self.subTest(days=days):
                refusal = self.refuse_invoices()
                receipt = self.captured(self.online_order(), 115.0)
                self.age(receipt, days=60)
                refusal['on'] = self.ready['on'] = False
                self.finish_due()
                self.let_days_pass(receipt, days)
                self.ready['on'] = True
                self.mailed.clear()
                self.run_jobs()
                self.assertEqual(self.mailed, receipt.invoice_ids.ids * mails)

    @mute_logger(LOGGER, RECEIPT_LOGGER)
    def test_an_old_payment_finished_now_mails_no_old_invoice(self):
        """As the receipts migration 19.0.1.12.0 hands to the cron: the try is new, the payment and the invoice are not."""
        order = self.online_order(prepayment_percent=0.3)
        self.captured(order, 34.5)
        order._force_lines_to_invoice_policy_order()
        final = order._create_invoices(final=True)
        final.transaction_ids = False
        final.action_post()
        receipt = self.captured(order, 80.5)
        receipt.invoice_ids = False
        self.let_days_pass(order.transaction_ids, 90)
        self.env.cr.execute("UPDATE account_move SET invoice_date = invoice_date - 90 WHERE id = %s", [final.id])
        self.env.invalidate_all()
        order._liwan_due_receipts()._liwan_wait('pending')
        self.mailed.clear()
        self.run_jobs()
        self.assertEqual((receipt.invoice_ids, receipt.liwan_invoice_cause), (final, False))
        self.assertGreater(receipt.liwan_invoice_tried_at, fields.Datetime.now() - timedelta(minutes=5))
        self.assertFalse(self.mailed)

    def test_an_old_invoice_never_hides_a_newer_one_of_the_same_payment(self):
        receipt = self.paid()
        self.let_days_pass(receipt, 90)
        newer = self.customer_invoice(post=False)
        newer.invoice_date = fields.Date.today()
        newer.action_post()
        receipt.invoice_ids |= newer
        receipt.liwan_invoice_tried_at = fields.Datetime.now() - timedelta(minutes=5)
        self.run_jobs()
        self.assertEqual(self.mailed, newer.ids)

    def test_nothing_is_offered_while_the_tenant_invoices_by_hand_or_is_not_active(self):
        receipt = self.paid()
        profile = self.env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True})
        parameters = self.env['ir.config_parameter'].sudo()
        for hold, release in (
            (lambda: parameters.set_param(AUTOMATIC_INVOICE, 'False'), lambda: parameters.set_param(AUTOMATIC_INVOICE, 'True')),
            (
                lambda: profile.write({'status': 'suspended', 'suspension_reason': 'non_payment'}),
                lambda: profile.write({'status': 'active', 'suspension_reason': False}),
            ),
        ):
            hold()
            self.assertEqual(self.run_jobs(), (1, 0))
            release()
        self.run_jobs()
        self.assertEqual(self.mailed, receipt.invoice_ids.ids)

    @mute_logger(FINISH_LOGGER)
    def test_a_receipt_whose_mail_fails_does_not_stop_the_others_of_its_batch(self):
        receipts = self.paid(4)
        self.refuse_the_mail(receipts[1].invoice_ids)
        self.run_jobs()
        self.assertCountEqual(self.mailed, (receipts - receipts[1]).invoice_ids.ids)
        self.assertFalse(receipts[1].invoice_ids.is_move_sent)

    def test_what_a_call_leaves_of_its_batch_is_offered_again(self):
        """A mail that takes fewer invoices a call than it is offered, for its number or its time."""
        receipts = self.paid(5)
        Move = type(self.env['account.move'])
        mail = Move._liwan_mail_online_documents
        self.patch(Move, '_liwan_mail_online_documents', lambda moves: mail(moves.filtered(lambda move: not move.is_move_sent)[:2]))
        self.assertEqual(self.run_jobs(), (1, 3))
        self.assertCountEqual(self.mailed, receipts.invoice_ids.ids)

    @mute_logger(LOGGER, RECEIPT_LOGGER, FINISH_LOGGER)
    def test_a_backlog_that_only_fails_lets_the_run_end_when_its_time_is_over(self):
        receipts = self.paid(6)
        self.ready['on'] = False
        with patch.object(order_finish, 'MAIL_BATCH', 1):
            self.assertEqual(self.run_jobs(offers=2), (1, 2))
            self.ready['on'] = True
            jobs, offered = self.run_jobs(offers=2)
        self.assertEqual((jobs, offered), (3, 6))
        self.assertCountEqual(self.mailed, receipts.invoice_ids.ids)

    @mute_logger(LOGGER, RECEIPT_LOGGER)
    def test_the_receipts_take_the_time_of_a_run_before_the_mail_which_then_follows_at_once(self):
        paid = self.paid()
        refusal = self.refuse_invoices()
        waiting = self.captured(self.online_order(), 115.0)
        waiting.liwan_invoice_tried_at = fields.Datetime.now() - timedelta(hours=1)
        refusal['on'] = False
        left = {'time': 1, 'remaining': 0}

        def commit(_cron, processed=0, *, remaining=None, **_):
            left['time'] -= processed
            left['remaining'] = max(left['remaining'] - processed, 0) if remaining is None else remaining
            return max(left['time'], 0)
        with patch.object(type(self.env['ir.cron']), '_commit_progress', commit):
            self.env['liwan.payments.service']._liwan_cron_finish_due_invoices()
            self.assertEqual((len(waiting.invoice_ids), self.mailed), (1, []))
            self.assertTrue(left['remaining'], 'Odoo calls again at once')
        self.run_jobs()
        self.assertCountEqual(self.mailed, (paid | waiting).invoice_ids.ids)
