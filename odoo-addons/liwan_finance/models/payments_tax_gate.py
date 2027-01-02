# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .posting_gate import zatca_blocks_posting
from odoo.addons.liwan_payments.models.order_service import InvoicingRefused

# ``details.reason`` of a new online order that is refused: what is missing, with Finance and without it.
ZATCA_NOT_LINKED = 'zatca_not_linked'
TAX_INVOICING_NEEDS_FINANCE = 'tax_invoicing_needs_finance'


class LiwanPaymentsService(models.AbstractModel):
    _inherit = 'liwan.payments.service'

    @api.model
    def _liwan_require_order_invoicing(self, company, partner):
        """Refuse a new online order whose invoice would be refused as ``not_linked`` once it is paid.

        It asks ``zatca_blocks_posting``, the rule of that later refusal, about the invoice stock would make of the order; both
        records are only computed. The currency of the buyer may choose the journal, so while the buyer is unknown the order is
        refused only when the invoice would be in every currency a sales journal of the company is kept in. A company without a
        sales journal of its own has no invoice to ask about: the pay link refuses that one (``_liwan_payment_recordable``).
        """
        super()._liwan_require_order_invoicing(company, partner)
        env = self._liwan_elevated(self).env
        journals = env['account.journal'].with_context(active_test=True).search([('company_id', '=', company.id), ('type', '=', 'sale')])
        if not journals:
            return
        order = env['sale.order'].with_company(company).new({'company_id': company.id, 'partner_id': partner.id})
        values = order._prepare_invoice()
        invoices = [values] if partner else [values, *({**values, 'currency_id': currency.id} for currency in journals.currency_id)]
        if not all(zatca_blocks_posting(order.env['account.move'].new(invoice)) for invoice in invoices):
            return
        if self.env['liwan.entitlement.service']._liwan_feature_included('finance.enabled'):
            reason, message = ZATCA_NOT_LINKED, 'link the sales journal to ZATCA before taking online payments'
        else:
            reason, message = TAX_INVOICING_NEEDS_FINANCE, 'tax invoicing of online payments needs the Finance application'
        raise InvoicingRefused(reason, message)
