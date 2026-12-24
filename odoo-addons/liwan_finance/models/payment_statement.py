# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.fields import Domain


class LiwanPaymentsStatementService(models.AbstractModel):
    _inherit = 'liwan.payments.service'

    @api.model
    def _liwan_statement_credit_domain(self, statement):
        """A cheque is the customer's money only once the bank collects it, so credit that rests on one does not count.

        That is what an uncollected cheque leaves unallocated, and the credit note of an invoice such a cheque settles: the
        invoice was not really paid. The whole note waits, also when the cheque settled only a part of the invoice.
        """
        domain = super()._liwan_statement_credit_domain(statement)
        items = statement.env['account.move.line'].search(
            self._liwan_statement_item_domain(statement) & domain & Domain('amount_residual_currency', '<', 0),
        )
        waiting = items.filtered(
            lambda item: item.payment_id._liwan_uncollected() or item.move_id.reversed_entry_id._liwan_uncollected_cheques(),
        )
        return domain & Domain('id', 'not in', waiting.ids)
