# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models


class LiwanInventoryRecord(models.Model):
    _name = 'liwan.inventory.record'
    _description = 'Inventory record'
    _liwan_scope = 'company'
    _order = 'name, id'

    name = fields.Char(required=True)
    company_id = fields.Many2one(
        'res.company', required=True, default=lambda self: self.env.company, index=True,
    )
