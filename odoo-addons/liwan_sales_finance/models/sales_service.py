# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from odoo.addons.liwan_finance.models.posting_gate import PostingRefused
from odoo.addons.liwan_sales.models.staff_billing import FINAL, refuse

AUDIT_FIELDS = ('invoice_line_ids', 'invoice_origin')


class LiwanSalesService(models.AbstractModel):
    _inherit = 'liwan.sales.service'

    @api.model
    def _liwan_transition(self, order_id, action):
        """Stock cancels the draft invoices with their order: finance's refusal of one keeps its code and message."""
        try:
            return super()._liwan_transition(order_id, action)
        except PostingRefused as error:
            refuse(error.code, str(error), field=error.field, details=error.details)

    @api.model
    def _liwan_invoice(self, order_id, values):
        """Make a draft customer invoice of the confirmed staff order ``order_id`` from parsed ``values``.

        ``values`` is ``{method: 'order'}`` (what is invoiceable, less the down payments already invoiced), or
        ``{method: 'percent', percent}`` or ``{method: 'amount', amount}`` (a down payment of that share of the order total
        or of that total, taxes included). The invoice is made by stock's ``sale.advance.payment.inv`` through the Sales
        billing plan, which a gateway settlement uses too; the bridge posts nothing: finance staff post it with finance's
        own rules. 404 for an order the caller does not read; 403 ``forbidden``
        for an online order and for an order that is not the caller's while ``invoice_actor`` is ``owner``; 403
        ``module_disabled`` for an order in a currency other than the company's while multi-currency is switched off; 409 ``conflict``
        while another request holds the order; 422 ``order_not_confirmed``, ``nothing_to_invoice``, ``down_payment_refused``, ``no_journal``,
        and ``invalid`` on ``percent`` or ``amount`` beyond what is left to invoice, or on a deduction of a down payment the
        order no longer holds.
        """
        order = self._liwan_invoiceable(order_id, values)
        # The Sales billing plan elevates the draft with the order's company, as stock itself makes the invoice with ``sudo()``.
        # Every check above has passed; the invoice comes back in the caller's environment.
        invoice = self.env['liwan.sales.billing']._liwan_draft_invoice(order, values)
        # The deduction of a draft deposit is allowed, but only of a deposit invoice the order still has.
        invoice._liwan_require_backed_deductions(posted=False)
        self.env['liwan.finance.audit.event']._liwan_log('invoice_created', invoice, fields_written=AUDIT_FIELDS, outcome=invoice.state)
        order.invalidate_recordset()
        return order

    @api.model
    def _liwan_invoiceable(self, order_id, values):
        """The order once every refusal has passed, in the order a person meets them.

        The order row is locked before any figure is read, so two requests for one order never both find room: the
        second is a 409 ``conflict`` to retry, and finds the first one's invoice when it does.
        """
        order = self._liwan_order(order_id)
        if not order.liwan_staff_document:
            refuse(
                'forbidden', 'an online order is invoiced when it is paid', status=403, details={'reason': 'online_order'},
            )
        if not order._liwan_invoices_for(self.env.user):
            refuse(
                'forbidden', 'this company lets only the salesperson of an order invoice it', status=403,
                details={'reason': 'not_the_salesperson'},
            )
        # An order in another currency is invoiced in it: that is the multi-currency section of Finance.
        self.env['liwan.finance.settings']._liwan_require_currency(order.currency_id.name, order.company_id)
        billing = self.env['liwan.sales.billing']
        order = billing._liwan_lock(order)
        if order.state != 'sale':
            refuse('order_not_confirmed', 'only a confirmed order is invoiced')
        figures = order._liwan_invoice_figures()
        if values['method'] != FINAL and self.env['liwan.sales.settings']._liwan_current().invoice_down_payment != 'allow':
            refuse('down_payment_refused', 'this company invoices an order whole: down payments are off in the Sales settings', field='method')
        billing._liwan_require_invoiceable(order, values, figures)
        if not self.env['account.journal']._liwan_own_journal(order.company_id, 'sale'):
            refuse('no_journal', 'create a sales journal in the finance settings first', field='journal_id')
        return order
