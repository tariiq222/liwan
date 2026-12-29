# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models
from odoo.exceptions import UserError


class LiwanSubscription(models.Model):
    _inherit = 'liwan.subscription'

    # What is left of the payments that prepay this subscription. Computed elevated: whoever posts an invoice learns that
    # there is money for it, and one who cannot reach that money is refused instead of posting the invoice as unpaid.
    liwan_prepayment_line_ids = fields.Many2many('account.move.line', compute='_compute_liwan_prepayment', compute_sudo=True)
    open_payment = fields.Boolean(compute='_compute_liwan_prepayment')
    prepaid_charge_ids = fields.Many2many(compute='_compute_liwan_prepayment')

    def _compute_liwan_prepayment(self):
        for subscription in self:
            payments = self.env['account.payment'].search([('liwan_subscription_id', '=', subscription.id)])
            keeping = payments._liwan_invoices_keeping_money().ids
            subscription.liwan_prepayment_line_ids = payments._liwan_open_receivables().filtered(lambda line: line.amount_residual < 0)
            subscription.open_payment = bool(subscription.liwan_prepayment_line_ids)
            subscription.prepaid_charge_ids = subscription.charge_ids.filtered(lambda charge: charge.invoice_id in keeping)

    def _liwan_prepaid_held_by(self, deadline):
        """Prove the receipt time only for this subscription's own contract and currently retained money."""
        inherited = super()._liwan_prepaid_held_by(deadline)
        if inherited or not all(self.env[name].has_access('read') for name in ('account.payment', 'payment.transaction', 'sale.order')):
            return inherited
        payments = self.env['account.payment'].search([
            ('liwan_subscription_id', '=', self.id), ('company_id', '=', self.company_id.id),
        ]).filtered(
            lambda payment: len(payment.payment_transaction_id.sale_order_ids) == 1
            and payment.payment_transaction_id.sale_order_ids.liwan_subscription_id == self
            and payment.payment_transaction_id.sale_order_ids.company_id == self.company_id
            and payment.payment_transaction_id.sale_order_ids.partner_id.commercial_partner_id == self.partner_id,
        )
        invoice_ids = self.charge_ids.filtered(lambda charge: not charge.refunded_on).mapped('invoice_id')
        return payments._liwan_receipt_held_by(deadline, self.company_id, self.partner_id, invoice_ids)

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
        self.invalidate_recordset(['liwan_prepayment_line_ids'])
        prepaid = self.liwan_prepayment_line_ids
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
