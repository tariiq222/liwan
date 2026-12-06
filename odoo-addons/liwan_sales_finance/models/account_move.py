# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models

from odoo.addons.liwan_sales.models.access_service import READ
from odoo.addons.liwan_sales.models.staff_billing import LIVE_DEPOSIT_STATES, refuse

SALES_FEATURE = 'sales.enabled'


class AccountMove(models.Model):
    _inherit = 'account.move'

    def action_post(self):
        """Post the invoice, once every down payment it deducts has the deposit invoice behind it that the ledger holds."""
        for move in self:
            move._liwan_require_backed_deductions()
        return super().action_post()

    def _liwan_require_backed_deductions(self, posted=True):
        """422 ``invalid`` when a final invoice of a staff order deducts a down payment that is gone from its ledger.

        Stock builds the deduction of a final invoice from the down payment lines of the order, whatever became of the
        deposit invoice they were made for: the draft final of a 200 order still deducts a 20 deposit that was cancelled
        meanwhile, so it would post short. The backing of a deduction is the deposit invoice made for the same order
        line, less the posted credit notes that reverse it: posted when the final posts (``posted``), and posted or
        merely drafted when the draft is made, which is the only state a deduction may ever claim from. An online
        order's invoices are stock's and `liwan_payments`' business, not this plan's.
        """
        self.ensure_one()
        if self.move_type != 'out_invoice' or self._is_downpayment():
            return
        deductions = self.invoice_line_ids.filtered('is_downpayment')
        if not deductions or not deductions.sale_line_ids.order_id.filtered('liwan_staff_document'):
            return
        deducted = sum(abs(line.price_total) for line in deductions)
        if self.currency_id.compare_amounts(deducted, self._liwan_deposit_backing(posted)) > 0:
            refuse('invalid', 'this invoice deducts a down payment the order no longer holds; cancel it and invoice the order again')

    def _liwan_deposit_backing(self, posted):
        """The deposit invoices behind this invoice's deductions in its currency, posted only (else also drafted), less
        the posted credit notes made from them: what the deductions clear on the ledger."""
        states = ('posted',) if posted else LIVE_DEPOSIT_STATES
        deposits = self.invoice_line_ids.filtered('is_downpayment').sale_line_ids.filtered(
            'is_downpayment',
        ).invoice_lines.move_id.filtered(
            lambda move: move != self and move._is_downpayment() and move.state in states,
        )
        refunds = self.env['account.move'].search([
            ('move_type', '=', 'out_refund'), ('state', '=', 'posted'), ('reversed_entry_id', 'in', deposits.ids),
        ])
        return sum(self._liwan_in_invoice_currency(move, move.amount_total) for move in deposits) - sum(
            self._liwan_in_invoice_currency(move, move.amount_total) for move in refunds
        )

    def _liwan_in_invoice_currency(self, move, amount):
        """``amount`` of ``move`` in the currency of this invoice (a deposit may have been priced in another one)."""
        self.ensure_one()
        date = self.invoice_date or fields.Date.context_today(self)
        return move.currency_id._convert(amount, self.currency_id, self.company_id, date, round=False)

    def _liwan_detail_extras(self):
        return {**super()._liwan_detail_extras(), 'source_order': self._liwan_source_order()}

    def _liwan_source_order(self):
        """``{id, number}`` of the sales order this document was made from, when the caller reads it in Sales now (Sales is
        in the plan, they hold ``sales.read`` in the document's company and the visibility setting shows it to them), else
        None: the number never leaves the server otherwise. A credit note names the order of the invoice it reverses."""
        self.ensure_one()
        user = self.env.user
        if not (
            self.env['liwan.entitlement.service']._liwan_feature_read(SALES_FEATURE)
            and self.env['liwan.access.service']._liwan_has_capability(user, READ, company=self.company_id)
        ):
            return None
        origin = self.reversed_entry_id or self
        Order = self.env['sale.order']
        found = Order.search(
            [('id', 'in', origin.line_ids.sale_line_ids.order_id.ids), *self.env['liwan.sales.visibility']._liwan_domain(user)],
            order='id', limit=1,
        )
        return {'id': found.id, 'number': found.name} if found else None
