# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models


class AccountPayment(models.Model):
    _inherit = 'account.payment'

    def _liwan_open_receivables(self):
        """The posted receivable lines of these payments that nothing has settled in full yet."""
        return self.move_id.line_ids.filtered(
            lambda line: line.account_id.account_type == 'asset_receivable' and line.parent_state == 'posted' and not line.reconciled,
        )

    def _liwan_invoices_keeping_money(self):
        """What took money of these payments and gave back less than that on its own credit notes, by a payment or a bank
        statement line: the invoices they settled."""
        keeping = self.env['account.move']
        settled = self.move_id.line_ids.matched_debit_ids.grouped(lambda partial: partial.debit_move_id.move_id)
        for invoice, taken in settled.items():
            credited = invoice.reversal_move_ids.line_ids.matched_debit_ids
            returned = credited.filtered(lambda part: part.debit_move_id.statement_line_id or part.debit_move_id.payment_id.payment_type == 'outbound')
            if invoice.company_currency_id.compare_amounts(sum(taken.mapped('amount')), sum(returned.mapped('amount'))) > 0:
                keeping |= invoice
        return keeping

    def _liwan_receipt_held_by(self, deadline, company, customer, invoice_ids=()):
        """Whether a particular receipt still held was confirmed by the server at or before ``deadline`` (naive UTC).

        The caller supplies its exact source payments and eligible invoice ids. Business dates, an unmatched balance of
        another receipt and a refunded source are never receipt-time evidence. No financial read access means no proof.
        """
        if not all(self.env[name].has_access('read') for name in (
            'account.payment', 'payment.transaction', 'account.move', 'account.move.line', 'account.partial.reconcile',
        )):
            return False
        invoices = self.env['account.move'].search([
            ('id', 'in', invoice_ids), ('company_id', '=', company.id), ('commercial_partner_id', '=', customer.id),
            ('move_type', '=', 'out_invoice'), ('state', '=', 'posted'),
        ])
        for payment in self:
            tx = payment.payment_transaction_id
            if (
                payment.company_id != company or payment.partner_id.commercial_partner_id != customer
                or payment.payment_type != 'inbound' or payment.partner_type != 'customer'
                or payment.state not in ('in_process', 'paid') or not tx or tx.payment_id != payment
                or tx.company_id != company or tx.currency_id != payment.currency_id
                or tx.state != 'done' or tx.operation in ('refund', 'validation')
                or not tx.last_state_change or tx.last_state_change > deadline
                or tx.currency_id.compare_amounts(tx._liwan_net_amount(), 0.0) <= 0
                or tx.currency_id.compare_amounts(tx.amount, payment.amount) != 0
            ):
                continue
            remaining = payment._liwan_open_receivables().filtered(
                lambda line: line.company_id == company and line.partner_id.commercial_partner_id == customer and line.amount_residual < 0,
            )
            if remaining or payment._liwan_invoices_keeping_money() & invoices:
                return True
        return False
