# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Tenant policy changes invalidate callback delivery without doing network I/O."""
from odoo import models

from odoo.addons.liwan_platform.models.entitlement_service import POLICY_FIELDS


class LiwanOSTelephonyTenantProfile(models.Model):
    _inherit = 'liwan.tenant.profile'

    def write(self, vals):
        result = super().write(vals)
        if POLICY_FIELDS.intersection(vals) and self.env.registry.ready:
            self.env['liwan.telephony.queue'].with_context(active_test=False).search([
                '|', ('callback_enabled', '=', True), ('callback_sync_enabled', '=', True),
            ])._liwan_mark_callback_pending()
        return result
