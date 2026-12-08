# Part of Odoo. See LICENSE file for full copyright and licensing details.
from collections import defaultdict

from odoo import api, models
from odoo.exceptions import ValidationError


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    def _liwan_unregistered_sale_lines(self):
        """The invoice lines of sale documents (receipts included) whose establishment is not registered for VAT.

        ``res.company._liwan_vat_registered`` decides, the rule ``liwan_orders`` applies to a sale order line. With or
        without a product: a line may also take its taxes from its account or from what the caller typed.
        """
        lines_by_company = defaultdict(lambda: self.env['account.move.line'])
        for line in self:
            if line.display_type == 'product' and line.move_id.is_sale_document(include_receipts=True):
                lines_by_company[line.company_id] += line
        unregistered = self.env['account.move.line']
        for company, lines in lines_by_company.items():
            if not company._liwan_vat_registered():
                unregistered += lines
        return unregistered

    def _compute_tax_ids(self):
        """Stock taxes first, then a line of a sale document of an establishment not registered for VAT loses every
        tax (plan D20).

        It sits on the stock compute, so it holds whenever the line is created without explicit taxes or its product
        or account is edited. A line keeps the tax it was issued with when the registration changes. Every purchase
        line keeps what stock computed.
        """
        super()._compute_tax_ids()
        self._liwan_unregistered_sale_lines().tax_ids = False

    @api.constrains('tax_ids')
    def _check_liwan_unregistered_sale_tax(self):
        """Taxes written on a line (which the compute never sees) are refused for the same establishment.

        A credit note keeps the taxes of the entry it reverses: an establishment that left the registration still
        credits an invoice it issued with VAT, and the reversal carries that VAT.
        """
        refused = self._liwan_unregistered_sale_lines().filtered(
            lambda line: line.tax_ids - line.move_id._liwan_reversed_taxes(),
        )
        if refused:
            raise ValidationError(self.env._('A sales line of a company not registered for VAT has no tax.'))
