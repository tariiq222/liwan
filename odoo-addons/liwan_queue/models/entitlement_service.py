# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .queue_device import SEEN_CONTEXT, SEEN_TOKEN


class LiwanQueueEntitlementService(models.AbstractModel):
    _inherit = 'liwan.entitlement.service'

    @api.model
    def _liwan_read_only_allowances(self):
        # A display or kiosk that polls stores that it was seen, on a read.
        allowances = super()._liwan_read_only_allowances()
        return {**allowances, 'seed': {**allowances['seed'], SEEN_CONTEXT: SEEN_TOKEN}}
