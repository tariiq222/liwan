# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models
from odoo.exceptions import UserError


class LiwanSubscription(models.Model):
    _inherit = 'liwan.subscription'

    # What is left of the payments that prepay this subscription. Computed elevated: whoever posts an invoice learns that
    # there is money for it, and one who cannot reach that money is refused instead of posting the invoice as unpaid.
    liwan_prepayment_line_ids = fields.Many2many('account.move.line', compute='_compute_liwan_prepayment', compute_sudo=True)
    # Whether prepaid money may still go back that no paid charge counts: it is open, or on the invoice of another charge.
    liwan_prepayment_refundable = fields.Boolean(compute='_compute_liwan_prepayment', compute_sudo=True)

    def _compute_liwan_prepayment(self):
        for subscription in self:
            payments = self.env['account.payment'].search([('liwan_subscription_id', '=', subscription.id)])
            subscription.liwan_prepayment_line_ids = payments._liwan_open_receivables().filtered(lambda line: line.amount_residual < 0)
            unpaid = subscription.charge_ids.filtered(lambda charge: charge.settlement != 'paid')
            kept = payments._liwan_kept_by_invoices(unpaid.mapped('invoice_id'))
            subscription.liwan_prepayment_refundable = (
                bool(subscription.liwan_prepayment_line_ids) or subscription.currency_id.compare_amounts(kept, 0.0) > 0
            )

    def _liwan_with_fresh_prepayment(self):
        """This subscription with its prepayment read again: neither a payment nor a reconciliation invalidates it."""
        self.invalidate_recordset(['liwan_prepayment_line_ids', 'liwan_prepayment_refundable'])
        return self

    def _liwan_has_refundable_payment(self):
        """Prepaid money counts as well while no paid charge counts it."""
        return super()._liwan_has_refundable_payment() or self._liwan_with_fresh_prepayment().liwan_prepayment_refundable

    def _liwan_report_invoice_created(self, due, invoice_id):
        """The invoice of the charge takes the prepayment as it is posted. An error is not caught: a prepaid invoice
        that could not be settled must not be posted, and sent, as unpaid."""
        charge = super()._liwan_report_invoice_created(due, invoice_id)
        self._liwan_apply_prepayment()
        return charge

    def _liwan_apply_prepayment(self):
        """Settle the invoice of the unsettled charge with what is left of the prepayment, as stock settles an invoice with
        the payment of its transaction. What the invoice does not need stays for the next one."""
        self.ensure_one()
        prepaid = self._liwan_with_fresh_prepayment().liwan_prepayment_line_ids
        if not prepaid:
            return
        invoice = self.env['account.move'].browse(self._liwan_unsettled_charge().invoice_id or []).exists().filtered(
            lambda move: move.move_type == 'out_invoice' and move.state == 'posted' and move.commercial_partner_id == self.partner_id,
        )
        receivable = invoice.line_ids.filtered(lambda line: line.display_type == 'payment_term' and not line.reconciled)
        if not receivable:
            return
        if prepaid.account_id != receivable.account_id:
            raise UserError(self.env._('The prepayment of this subscription is on another receivable account than its invoice.'))
        (receivable | prepaid).reconcile()
