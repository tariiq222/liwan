# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A company that reviews every invoice: what the gateway pays of a staff quotation is billed without a request, and nothing else is."""
from odoo import SUPERUSER_ID
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .test_gateway_billing import GatewayBillingCase
from odoo.addons.liwan_payments.tests.receipt_common import (
    LOGGER,
    RECEIPT_LOGGER,
    ReceiptMoves,
)


@tagged('post_install', '-at_install', 'liwan')
class TestGatewayAuthority(ReceiptMoves, GatewayBillingCase):

    def review_every_invoice(self, segregation):
        self.custom_user('inv_reviewer', ['finance.approvals.review', 'finance.invoices.read'], company=self.fin)
        settings = self.env['liwan.finance.settings'].with_user(self.finance_manager).with_company(self.fin)._liwan_current()
        settings._liwan_apply(settings.revision, modules={'approvals': True})
        settings.env['liwan.operation.process']._liwan_default_process('customer_invoice', settings.revision)
        settings._liwan_apply(settings.revision, policy={'customer_invoice': {'approval': 'always', 'segregation': segregation}})

    def assert_billed(self, order, *billed):
        order.invalidate_recordset()
        self.assertEqual(order.state, 'sale')
        self.assertEqual(sorted(order.invoice_ids.mapped(lambda move: (move.amount_total, move.amount_residual, move.state))), list(billed))
        self.assertFalse(order.invoice_ids.liwan_approval_request_id)

    def test_a_captured_deposit_of_a_quotation_is_billed_at_once(self):
        self.review_every_invoice('create_approve_post')
        order = self.staff_order()
        self.settle(30.0, self.start_checkout(order).reference)
        self.assert_billed(order, (30.0, 0.0, 'posted'))

    @mute_logger(LOGGER, RECEIPT_LOGGER)
    def test_a_captured_quotation_is_billed_from_the_cron(self):
        self.review_every_invoice('create_approve_post')
        refused = self.refuse('liwan.payments.service', '_liwan_post_order_documents')
        order = self.staff_order(percent=1.0)
        transaction = self.settle(100.0, self.start_checkout(order).reference)
        self.assertEqual((transaction.is_post_processed, transaction.liwan_invoice_cause), (True, 'other'))
        self.assert_billed(order)
        refused['on'] = False
        self.finish_due()
        self.assert_billed(order, (100.0, 0.0, 'posted'))
        self.assertFalse(transaction.liwan_invoice_cause)

    def test_a_staff_draft_posted_while_the_deposit_is_posted_gets_no_authority(self):
        self.review_every_invoice('off')
        order = self.staff_order(percent=1.0)
        transaction = self.start_checkout(order)
        self.confirm(order)
        claimed = self.invoice_order(self.biller, order, {'method': 'amount', 'amount': 80.0})['invoicing']['invoices'][0]
        draft = self.env['account.move'].browse(claimed['id'])
        refusals = []
        Move = self.registry['account.move']
        action_post = Move.action_post

        def posting(moves):
            if moves.filtered(lambda move: move.move_type == 'out_invoice'):  # the deposit, not the entry of the payment
                with self.assertRaises(UserError) as caught, moves.env.cr.savepoint():
                    action_post(draft.with_env(moves.env).with_user(SUPERUSER_ID))  # who needs no posting right
                refusals.append(caught.exception.code)
            return action_post(moves)
        self.patch(Move, 'action_post', posting)
        self.settle(100.0, transaction.reference)
        self.assertEqual(refusals, ['approval_required'])
        self.assert_billed(order, (20.0, 0.0, 'posted'), (80.0, 80.0, 'draft'))
