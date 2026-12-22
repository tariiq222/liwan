# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import UserError


class LiwanPlatformOutboundMail(models.AbstractModel):
    """A demo workspace has no sender and sends nothing after the commit."""
    _inherit = 'liwan.outbound.mail'

    @api.model
    def _liwan_sender(self):
        if not self.env['liwan.entitlement.service']._liwan_external_comms_allowed():
            return None
        return super()._liwan_sender()

    @api.model
    def _liwan_send_after_commit(self, label, uid, build, on_sent=None, on_failed=None):
        if not self.env['liwan.entitlement.service']._liwan_external_comms_allowed():
            return None
        return super()._liwan_send_after_commit(label, uid, build, on_sent=on_sent, on_failed=on_failed)


class LiwanPlatformMailServer(models.Model):
    """The transport fence: a demo workspace never opens an SMTP socket, whoever calls `send_email`."""
    _inherit = 'ir.mail_server'

    def send_email(self, message, *args, **kwargs):
        if not self.env['liwan.entitlement.service']._liwan_external_comms_allowed():
            msg = 'demo_external_disabled'
            raise UserError(msg)
        return super().send_email(message, *args, **kwargs)
