# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models


class LiwanPurchaseCompany(models.Model):
    _inherit = 'res.company'
    # Stock's own second approval of an order and its amount, which confirming an order still asks.
    _liwan_approval_fields = frozenset({'po_double_validation', 'po_double_validation_amount'})
