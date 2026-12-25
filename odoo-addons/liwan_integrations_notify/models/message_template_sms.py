# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Bridge: route message-template SMS test sends through ``liwan.integration.messaging``."""
from odoo import api, models

from odoo.addons.liwan_integrations_sa.models.constants import FEATURE


class LiwanMessageTemplateSmsBridge(models.AbstractModel):
    _inherit = 'liwan.message.template.registry'

    @api.model
    def _liwan_send_test_sms(self, to, body, sender_id=None):
        self.env['liwan.entitlement.service'].require(FEATURE)
        return self.env['liwan.integration.messaging']._liwan_send(
            to, 'test', channel='sms', body=body, sender=sender_id,
        )
