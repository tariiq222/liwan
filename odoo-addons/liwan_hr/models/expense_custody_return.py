# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import AccessError


class LiwanHrCustodyReturn(models.Model):
    """Money an employee gives back out of a custody. It is the accounting source of the inbound payment.

    It is created and moved only by the finance bridge's actions, which hold the write token.
    """

    _name = 'liwan.hr.custody.return'
    _inherit = ['liwan.hr.expense.revisioned']
    _description = 'LiwanOS HR custody return'
    _liwan_scope = 'company'
    _order = 'date desc, id desc'

    custody_id = fields.Many2one('liwan.hr.custody', required=True, ondelete='restrict', index=True)
    company_id = fields.Many2one(related='custody_id.company_id', store=True, index=True)
    currency_id = fields.Many2one(related='custody_id.currency_id')
    date = fields.Date(required=True, default=fields.Date.context_today)
    amount = fields.Monetary(currency_field='currency_id', required=True)
    note = fields.Text()
    state = fields.Selection([('draft', 'Draft'), ('cancelled', 'Cancelled')], required=True, default='draft', copy=False)

    _amount_positive = models.Constraint('CHECK(amount > 0)', 'a returned amount must be positive')

    def _liwan_finance_view(self):
        """The accounting block of the answer: none without the finance bridge, which overrides it."""
        return

    def _liwan_require_open(self):
        if not self._liwan_open():
            raise AccessError(self.env._('A custody return is recorded by the custody actions.'))

    @api.model_create_multi
    def create(self, vals_list):
        self._liwan_require_open()
        return super().create(vals_list)

    def write(self, vals):
        self._liwan_require_open()
        return super().write(vals)

    def unlink(self):
        if not self.env.is_superuser():
            raise AccessError(self.env._('A custody return is never deleted.'))
        return super().unlink()
