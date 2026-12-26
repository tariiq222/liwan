# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import ValidationError


class LiwanPlatformSmsGateway(models.AbstractModel):
    """A demo workspace delivers no SMS: the channel is unavailable, so core ``_liwan_send`` refuses before any provider."""
    _inherit = 'liwan.sms.gateway'

    @api.model
    def _liwan_demo(self):
        return not self.env['liwan.entitlement.service']._liwan_external_comms_allowed()

    @api.model
    def _liwan_sms_available(self):
        return not self._liwan_demo() and super()._liwan_sms_available()

    @api.model
    def _liwan_send_authentica(self, mobile, code):
        if self._liwan_demo():
            msg = 'channel_unavailable'
            raise ValidationError(msg)
        return super()._liwan_send_authentica(mobile, code)

    @api.model
    def _liwan_send_twilio(self, mobile, code):
        if self._liwan_demo():
            msg = 'channel_unavailable'
            raise ValidationError(msg)
        return super()._liwan_send_twilio(mobile, code)
