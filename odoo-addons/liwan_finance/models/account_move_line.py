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

    def _liwan_kept_taxes(self):
        """The taxes this line keeps while its establishment is not registered for VAT: those of the invoice its
        credit note reverses, which carried that VAT when it was issued.

        A bridge adds the taxes of the document the line was made from.
        """
        self.ensure_one()
        return self.move_id._liwan_credited_taxes()

    def _liwan_require_kept_taxes(self):
        """Refuse a tax these lines do not keep on a sales line of an establishment not registered for VAT."""
        refused = self._liwan_unregistered_sale_lines().filtered(
            lambda line: line.tax_ids and line.tax_ids - line._liwan_kept_taxes(),
        )
        if refused:
            raise ValidationError(self.env._('A sales line of a company not registered for VAT has no tax.'))

    def _compute_tax_ids(self):
        """Stock taxes first, then a line of a sale document of an establishment not registered for VAT loses every
        tax it does not keep (plan D20).

        It sits on the stock compute, so it holds whenever the line is created without explicit taxes or its product
        or account is edited. A line keeps the tax it was issued with when the registration changes. Every purchase
        line keeps what stock computed.
        """
        super()._compute_tax_ids()
        for line in self._liwan_unregistered_sale_lines().filtered('tax_ids'):
            # A line still being created holds new ids, which a recordset intersection does not match to real taxes.
            kept = line._liwan_kept_taxes()
            line.tax_ids = line.tax_ids.filtered(lambda tax: tax._origin in kept)

    @api.constrains('tax_ids')
    def _check_liwan_unregistered_sale_tax(self):
        """Taxes written on a line (which the compute never sees) are refused for the same establishment, but the
        ones the line keeps (``_liwan_kept_taxes``). ``account.move._post`` asks again when the document posts."""
        self._liwan_require_kept_taxes()
