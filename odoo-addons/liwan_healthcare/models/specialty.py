# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models

from .access_service import SETTINGS_MANAGE
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule


class LiwanHealthcareSpecialty(models.Model):
    """One entry of a company's specialty list; archived, never deleted."""
    _name = 'liwan.healthcare.specialty'
    _description = 'LiwanOS healthcare specialty'
    _order = 'sequence, id'
    _liwan_scope = 'company'

    company_id = fields.Many2one(
        'res.company', required=True, index=True, ondelete='restrict', default=lambda self: self.env.company,
    )
    name = fields.Char(required=True)
    sequence = fields.Integer(required=True, default=10)
    active = fields.Boolean(default=True)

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
                raise LiwanAccessRule(code, 'a specialty stays in its company', field='company_id', status=403)
        return super().write(vals)
