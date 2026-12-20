# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError


class LiwanHrExpenseLine(models.Model):
    """One expense of a claim: a day, a category, an amount and its receipts."""

    _name = 'liwan.hr.expense.line'
    _description = 'LiwanOS HR expense claim line'
    _liwan_scope = 'company'
    _order = 'date, id'

    claim_id = fields.Many2one('liwan.hr.expense.claim', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='claim_id.company_id', store=True, index=True)
    currency_id = fields.Many2one(related='claim_id.currency_id')
    date = fields.Date(required=True)
    category_id = fields.Many2one('liwan.hr.expense.category', required=True, ondelete='restrict', index=True)
    description = fields.Char(required=True)
    merchant = fields.Char()
    amount = fields.Monetary(currency_field='currency_id', required=True)

    _amount_positive = models.Constraint('CHECK(amount > 0)', 'an expense amount must be positive')

    @api.constrains('category_id', 'claim_id')
    def _check_category_company(self):
        for line in self:
            if line.category_id.company_id != line.claim_id.company_id:
                raise ValidationError(self.env._('The expense category belongs to another company.'))

    # --- the write gate ----------------------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.is_superuser():
            for vals in vals_list:
                self._liwan_require_editable(self.env['liwan.hr.expense.claim'].browse(vals.get('claim_id')))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.is_superuser():
            if 'claim_id' in vals:
                raise AccessError(self.env._('A line never moves to another claim.'))
            self._liwan_require_editable(self.claim_id)
        return super().write(vals)

    def unlink(self):
        if not self.env.is_superuser():
            self._liwan_require_editable(self.claim_id)
        return super().unlink()

    @api.model
    def _liwan_require_editable(self, claims):
        """Lines change only while their claim is the caller's own draft."""
        if any(claim.state != 'draft' for claim in claims) or not claims._liwan_is_claimant():
            raise AccessError(self.env._('Only the claimant edits the lines of a draft claim.'))
