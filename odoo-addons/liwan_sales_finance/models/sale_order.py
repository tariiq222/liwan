# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models

from .sales_settings import FEATURE as FINANCE_FEATURE
from odoo.addons.liwan_finance.serializers.common import dump_day, dump_number
from odoo.addons.liwan_sales.models.access_service import ORDERS_CONFIRM

INVOICES_READ = 'finance.invoices.read'
INVOICES_MANAGE = 'finance.invoices.manage'
SALES_FEATURE = 'sales.enabled'
CONFIRMED = 'sale'


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    def _liwan_reads_invoices(self, user):
        """Whether ``user`` reads the invoices of this order: Finance is in the plan and they hold ``finance.invoices.read``
        in the order's company. Without it the order shows no invoicing at all, so no number or amount leaks."""
        self.ensure_one()
        return bool(
            self.env['liwan.entitlement.service']._liwan_feature_read(FINANCE_FEATURE)
            and self.env['liwan.access.service']._liwan_has_capability(user, INVOICES_READ, company=self.company_id),
        )

    def _liwan_invoices_for(self, user):
        """Whether the company's ``invoice_actor`` setting lets ``user`` invoice this order: ``any_biller`` lets any caller
        who holds both rights, ``owner`` only its salesperson or a holder of ``sales.documents.assign``."""
        self.ensure_one()
        if self.env['liwan.sales.settings']._liwan_current().invoice_actor == 'any_biller':
            return True
        return self.env['liwan.sales.visibility']._liwan_acts_for(self, user)

    def _liwan_can_invoice(self, user):
        """Whether ``user`` may make an invoice of this order now: both applications can be written, they hold
        ``sales.orders.confirm`` and ``finance.invoices.manage`` in the order's company, the ``invoice_actor`` setting
        lets them act on this order, it is a confirmed staff document (an online order is invoiced by the payments
        service when it is paid), and an order in a foreign currency finds multi-currency switched on."""
        self.ensure_one()
        entitlement = self.env['liwan.entitlement.service']
        access = self.env['liwan.access.service']
        foreign = self.currency_id != self.company_id.currency_id
        return bool(
            self.liwan_staff_document and self.state == CONFIRMED and self._liwan_invoices_for(user)
            and (not foreign or self.env['liwan.finance.settings']._liwan_module_enabled('multi_currency', self.company_id))
            and entitlement._liwan_feature_write(SALES_FEATURE) and entitlement._liwan_feature_write(FINANCE_FEATURE)
            and access._liwan_has_capability(user, ORDERS_CONFIRM, company=self.company_id)
            and access._liwan_has_capability(user, INVOICES_MANAGE, company=self.company_id),
        )

    def _liwan_invoicing_status(self, figures, moves):
        """``none`` (not confirmed, or nothing to bill), ``to_invoice`` (no live invoice yet), ``partial`` (some invoiced,
        some still to invoice) or ``invoiced`` (nothing left to invoice)."""
        if self.state != CONFIRMED or self.currency_id.is_zero(self.amount_total):
            return 'none'
        live = moves.filtered(lambda move: move.state != 'cancel')
        if self.currency_id.is_zero(figures['to_invoice']):
            return 'invoiced' if live else 'none'
        return 'partial' if live else 'to_invoice'

    @staticmethod
    def _liwan_invoice_kind(move):
        """``credit_note``, ``down_payment`` (every product line is a down payment) or ``invoice`` (a final invoice
        that deducts down payments is an invoice)."""
        if move.move_type == 'out_refund':
            return 'credit_note'
        lines = move.invoice_line_ids.filtered(lambda line: line.display_type == 'product')
        return 'down_payment' if lines and all(line.is_downpayment for line in lines) else 'invoice'

    def _liwan_dump_invoice(self, move):
        return {
            'id': move.id,
            'number': dump_number(move.name),
            'state': move.state,
            'kind': self._liwan_invoice_kind(move),
            'payment_state': move.payment_state,
            'invoice_date': dump_day(move.invoice_date),
            'invoice_date_due': dump_day(move.invoice_date_due),
            'amount_total': move.currency_id.round(move.amount_total),
            'amount_residual': move.currency_id.round(move.amount_residual),
            'currency': move.currency_id.name,
        }

    def _liwan_invoicing(self, user):
        """The invoicing block of the staff order shape for ``user``: None unless they read finance invoices, else the
        status, the four amounts, the invoices (newest first) and what they may do now."""
        self.ensure_one()
        if not self._liwan_reads_invoices(user):
            return None
        moves = self._liwan_invoice_moves()
        figures = self._liwan_invoice_figures(moves)
        can_invoice = self._liwan_can_invoice(user)
        has_room = self.currency_id.compare_amounts(figures['to_invoice'], 0.0) > 0
        settings = self.env['liwan.sales.settings']._liwan_current()
        return {
            'status': self._liwan_invoicing_status(figures, moves),
            'amount_invoiced': figures['invoiced'],
            'amount_credited': figures['credited'],
            'amount_drafted': figures['drafted'],
            'amount_to_invoice': figures['to_invoice'],
            'amount_paid': figures['paid'],
            'invoices': [self._liwan_dump_invoice(move) for move in moves],
            # Stock invoices what its invoicing policy makes due (an undelivered good is not), so the whole-order action
            # follows its own status; a down payment only needs an amount left.
            'can_invoice': bool(can_invoice and self.invoice_status == 'to invoice'),
            'can_down_payment': bool(can_invoice and has_room and settings.invoice_down_payment == 'allow'),
        }

    def _liwan_staff_extras(self, user):
        return {**super()._liwan_staff_extras(user), 'invoicing': self._liwan_invoicing(user)}

    def _liwan_actions(self, user):
        """The state table of Sales, with one rule added: an order with a posted invoice is not cancelled (the invoice is
        credited in finance first), and an order with a draft invoice is cancelled only by someone who may cancel that
        invoice, which stock does with the order: it needs ``finance.invoices.manage`` and Finance in the plan for writing."""
        actions = super()._liwan_actions(user)
        if actions['cancel'] and self.state == CONFIRMED:
            live = self.invoice_ids.filtered(lambda move: move.state != 'cancel')
            may_cancel_drafts = bool(
                self.env['liwan.entitlement.service']._liwan_feature_write(FINANCE_FEATURE)
                and self.env['liwan.access.service']._liwan_has_capability(user, INVOICES_MANAGE, company=self.company_id),
            )
            if any(move.state == 'posted' for move in live) or (live and not may_cancel_drafts):
                actions['cancel'] = False
        return actions

    def _prepare_invoice(self):
        """The invoice of a staff order made through Sales carries its company's own sales journal, as a finance invoice
        does: stock's own pick may match a parent company's journal that a branch cannot read."""
        values = super()._prepare_invoice()
        if self.env.context.get('liwan_sales_invoice') and 'journal_id' not in values:
            journal = self.env['account.journal'].search([('company_id', '=', self.company_id.id), ('type', '=', 'sale')], limit=1)
            if journal:
                values['journal_id'] = journal.id
        return values
