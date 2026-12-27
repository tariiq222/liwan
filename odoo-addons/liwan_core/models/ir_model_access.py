# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models

from .account_fence import ALL_FIELDS


class IrModelAccess(models.Model):
    _inherit = 'ir.model.access'
    # An access right grants a model to other people, so every row is fenced.
    _liwan_account_fields = ALL_FIELDS
