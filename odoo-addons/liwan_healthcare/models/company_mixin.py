# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models

from .access_service import SETTINGS_MANAGE
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule


class LiwanHealthcareCompanyMixin(models.AbstractModel):
    """A record of one company that only a settings manager working in that company writes, and that never moves to another.

    The model that inherits it declares its own record rule on the current company."""
    _name = 'liwan.healthcare.company.mixin'
    _description = 'LiwanOS healthcare record of one company'

    company_id = fields.Many2one(
        'res.company', required=True, index=True, ondelete='restrict', default=lambda self: self.env.company,
    )

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.is_superuser():
            self.env['liwan.access.service']._liwan_require_capability(SETTINGS_MANAGE)
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.is_superuser():
            self.env['liwan.access.service']._liwan_require_capability(SETTINGS_MANAGE)
            # The record rule is checked before the write only, so it does not stop a move into another company.
            if 'company_id' in vals:
                code = 'forbidden'
                raise LiwanAccessRule(code, 'the record stays in its company', field='company_id', status=403)
        return super().write(vals)
