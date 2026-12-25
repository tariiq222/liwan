# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import UserError

LOGGER = 'odoo.addons.liwan_payments.models.payment_transaction'
# What a refused step after the capture is logged by.
RECEIPT_LOGGER = 'odoo.addons.liwan_payments.models.payment_receipt'


class ReceiptMoves:
    """What the tests of a receipt share: a step that is refused until it is allowed again, and one run of the finishing cron.
    ``self.mailed`` collects the invoices stock would e-mail, instead of rendering and sending them."""

    def setUp(self):
        super().setUp()
        self.mailed = []
        self.patch(
            type(self.env['account.move.send']), '_generate_and_send_invoices',
            lambda model, moves, **_: self.mailed.extend(moves.ids),
        )

    def refuse(self, model, method, refuses=lambda records: True, error=UserError):
        """Make ``method`` of ``model`` raise ``error`` while ``refuses(records)`` holds; returns the switch, ``{'on': bool}``."""
        Model = type(self.env[model])
        original = getattr(Model, method)
        switch = {'on': True}

        def refused(records, *args, **kwargs):
            if switch['on'] and refuses(records):
                message = f'{method} is refused'
                raise error(message)
            return original(records, *args, **kwargs)
        self.patch(Model, method, refused)
        return switch

    def refuse_invoices(self):
        return self.refuse('account.move', 'action_post', lambda moves: any(move.is_invoice() for move in moves))

    def finish_due(self):
        """Run the cron an hour after the last run; its commits are no-ops inside the test transaction."""
        earlier = fields.Datetime.now() - timedelta(hours=1)
        self.env['payment.transaction'].search([
            ('liwan_invoice_tried_at', '>', earlier), '|', ('liwan_invoice_cause', '!=', False), ('is_post_processed', '=', False),
        ]).liwan_invoice_tried_at = earlier
        self.patch(type(self.env['ir.cron']), '_commit_progress', lambda cron, processed=0, **_: float('inf'))
        self.env['liwan.payments.service']._liwan_cron_finish_due_invoices()
        self.env.invalidate_all()

    def past_deadline(self, order):
        order.liwan_payment_deadline = fields.Datetime.subtract(fields.Datetime.now(), minutes=1)
        return order

    def notify(self, tx):
        """One delivery of the gateway's successful notification of ``tx``, recorded as the relay does."""
        tx._process('paymob', self.paymob_notification(tx, round(tx.amount * 100)))
        tx._liwan_post_process_now()

    def captured(self, order, amount):
        """A checkout of ``amount`` for ``order`` that the gateway captured, recorded as the relay does."""
        tx = self.paymob_transaction(amount, sale_order_ids=[Command.set(order.ids)], partner_id=order.partner_id.id)
        self.notify(tx)
        return tx

    def left_open(self, tx):
        """What the ledger still holds open of the payment of ``tx``."""
        return -sum(tx.payment_id.move_id.line_ids.filtered(
            lambda line: line.account_id.account_type == 'asset_receivable',
        ).mapped('amount_residual'))

    def assert_recorded(self, tx, amount):
        self.assertEqual((tx.state, tx.is_post_processed, tx.payment_id.amount), ('done', True, amount))
        self.assertIn(tx.payment_id.state, ('in_process', 'paid'))
        self.assertEqual(self.env['account.payment'].search_count([('payment_transaction_id', '=', tx.id)]), 1)
