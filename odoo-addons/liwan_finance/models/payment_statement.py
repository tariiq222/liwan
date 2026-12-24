# Part of Odoo. See LICENSE file for full copyright and licensing details.
from collections import defaultdict

from odoo import api, models

from .posting_source import source_managed


class LiwanPaymentsStatementService(models.AbstractModel):
    _inherit = 'liwan.payments.service'

    @api.model
    def _liwan_statement_uncollected_credit(self, statement, items):
        """A cheque is the customer's money only once the bank collects it, so the credit it gave is held back until then.

        That is what the cheque leaves unallocated, the part of a credit note that gives back what the cheque settled, and
        a debt of the customer that is no invoice (a refund paid out) and that the cheque closed: open, it would use the
        credit up.
        """
        held = defaultdict(float)
        for item in items.filtered(lambda item: item.payment_id._liwan_uncollected()):
            held[item] -= min(item.amount_residual_currency, 0.0)
        self._liwan_hold_credit_notes(items, held)
        closed = statement.env['account.partial.reconcile'].search([
            ('debit_move_id', 'any', self._liwan_statement_item_domain(statement)),
            ('credit_move_id.payment_id.liwan_is_cheque', '=', True),
        ])
        for partial in closed._liwan_of_uncollected_cheques():
            held[partial.debit_move_id] += partial.debit_amount_currency
        return held

    @api.model
    def _liwan_hold_credit_notes(self, items, held):
        """Add to ``held``, on each note, what uncollected cheques settled of the invoices credited by the notes among ``items``.

        The amount of one invoice is shared by its notes, each up to what is open of it; a note with fewer invoices takes
        its part first, so one that has another invoice to take from does not use it up.
        """
        credited = {item: item.move_id._liwan_statement_credited_invoices() for item in items if item.amount_residual_currency < 0}
        invoices = items.env['account.move'].union(*credited.values())
        left = {invoice: invoice._liwan_uncollected_amount() for invoice in invoices}
        for item in sorted(credited, key=lambda item: (len(credited[item]), item.id)):
            open_amount = -item.amount_residual_currency
            for invoice in credited[item].filtered(lambda invoice, item=item: invoice.currency_id == item.currency_id):
                part = min(open_amount, left[invoice])
                held[item] += part
                left[invoice] -= part
                open_amount -= part

    @api.model
    def _liwan_statement_spendable(self, items):
        """Finance sets no receipt against another document when it carries withholding or belongs to a source document."""
        return super()._liwan_statement_spendable(items).filtered(
            lambda item: not (item.payment_id.withholding_line_ids or source_managed(item.payment_id)),
        )

    @api.model
    def _liwan_statement_match(self, invoice, item, amount):
        """A receipt set against an invoice is audited, as when staff allocate it."""
        super()._liwan_statement_match(invoice, item, amount)
        if item.payment_id:
            invoice.env['liwan.finance.audit.event']._liwan_log('payment_allocated', item.payment_id)


class AccountMove(models.Model):
    _inherit = 'account.move'

    def _liwan_statement_credited_invoices(self):
        """The customer invoices this credit note gives money back for: the one it reverses, or, for the final document of
        a sales order that came out as a credit note, the posted invoices of the order lines it bills (a down payment)."""
        self.ensure_one()
        if self.move_type != 'out_refund' or self.reversed_entry_id:
            return self._liwan_credited_invoice()
        return self.invoice_line_ids.sale_line_ids.invoice_lines.move_id.filtered(
            lambda move: move.move_type == 'out_invoice' and move.state == 'posted',
        )

    def _liwan_uncollected_amount(self):
        """What cheques the bank has not collected settle of this invoice, in its currency."""
        self.ensure_one()
        receivable = self.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable')
        return sum(receivable.matched_credit_ids._liwan_of_uncollected_cheques().mapped('debit_amount_currency'))


class AccountPartialReconcile(models.Model):
    _inherit = 'account.partial.reconcile'

    def _liwan_of_uncollected_cheques(self):
        """The matchings in which a customer cheque the bank has not collected settles something.

        The reversal of a bounced cheque closes the cheque itself and settles nothing.
        """
        return self.filtered(lambda partial: (
            partial.credit_move_id.payment_id._liwan_uncollected()
            and partial.debit_move_id.move_id.reversed_entry_id != partial.credit_move_id.move_id
        ))
