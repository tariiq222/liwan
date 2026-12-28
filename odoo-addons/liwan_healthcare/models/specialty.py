# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class LiwanHealthcareSpecialty(models.Model):
    """One entry of a company's specialty list; archived, never deleted."""
    _name = 'liwan.healthcare.specialty'
    _inherit = 'liwan.healthcare.company.mixin'
    _description = 'LiwanOS healthcare specialty'
    _order = 'sequence, id'
    _liwan_scope = 'company'

    name = fields.Char(required=True)
    sequence = fields.Integer(required=True, default=10)
    active = fields.Boolean(default=True)
