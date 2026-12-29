# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models

from .queue_settings import _range_check


class LiwanQueuePriority(models.Model):
    """A priority category of one branch; a heavier one is called first."""

    _name = 'liwan.queue.priority'
    _description = 'LiwanOS queue priority category'
    _liwan_scope = 'company'
    _rec_name = 'name_ar'
    _order = 'weight desc, id'

    company_id = fields.Many2one(
        'res.company', required=True, index=True, ondelete='cascade', default=lambda self: self.env.company,
    )
    name_ar = fields.Char(required=True)
    name_en = fields.Char(required=True)
    weight = fields.Integer(required=True, default=1)
    kiosk_selectable = fields.Boolean(default=False)
    active = fields.Boolean(default=True)

    _weight_range = _range_check('weight')
