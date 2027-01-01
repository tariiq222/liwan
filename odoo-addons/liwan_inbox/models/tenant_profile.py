# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A change of the tenant's modules wakes the TikTok pause cron; no provider is called while the profile is locked."""
from odoo import models


class LiwanInboxTenantProfile(models.Model):
    _inherit = 'liwan.tenant.profile'

    def write(self, vals):
        result = super().write(vals)
        if 'features' in vals and self.env.registry.ready:
            self.env['liwan.inbox.tiktok.pause']._liwan_wake()
        return result
