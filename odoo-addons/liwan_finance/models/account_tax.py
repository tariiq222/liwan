# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import AccessError

from .fiscal_position import withholding_tax_in_use
from .posting_gate import PostingRefused
from .vendor_withholding import DEDUCTED, withholding_options

# The one sequence per chart company that numbers the payment withholding lines of its deducted (D) taxes.
WITHHOLDING_SEQUENCE_CODE = 'liwan_finance.withholding_tax'


class AccountTax(models.Model):
    _inherit = 'account.tax'

    def write(self, vals):
        """A withholding tax that open vendor bills use is not archived: their settlement would lose it."""
        if 'active' in vals and not vals['active'] and not self.env.su:
            if any(withholding_tax_in_use(tax) for tax in self.filtered('active')):
                raise PostingRefused(
                    self.env._('Open vendor bills use this withholding tax: settle or correct them before archiving it.'),
                    'invalid', 'active', details={'reason': 'withholding_in_use'},
                )
        return super().write(vals)

    @api.model
    def _liwan_provision_withholding_sequences(self, companies):
        """Give the deducted withholding taxes of each chart company in ``companies`` that have no numbering sequence
        the company's withholding sequence, created once. A configured sequence is never replaced; idempotent.

        Stock numbers each payment withholding line from its tax's sequence and refuses an unnumbered one, while a
        registration types no number. Run by the installer (chart load, company creation, ``_liwan_provision_all``)."""
        if not self.env.su:
            raise AccessError(self.env._('Only the installer provisions the withholding sequences.'))
        Sequence = self.env['ir.sequence']
        for company in companies.filtered(lambda item: not item.parent_id):
            unnumbered = self.browse([
                option.tax.id for option in withholding_options(self.env, company).values()
                if option.kind == DEDUCTED and not option.tax.withholding_sequence_id
            ])
            if not unnumbered:
                continue
            sequence = Sequence.search([('code', '=', WITHHOLDING_SEQUENCE_CODE), ('company_id', '=', company.id)], limit=1)
            if not sequence:
                sequence = Sequence.create({
                    'name': 'Withholding tax certificates', 'code': WITHHOLDING_SEQUENCE_CODE, 'company_id': company.id,
                    'prefix': 'WHT/%(year)s/', 'padding': 5,
                })
            unnumbered.write({'withholding_sequence_id': sequence.id})
