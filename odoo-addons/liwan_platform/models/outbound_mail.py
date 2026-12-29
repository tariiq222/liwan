# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import UserError

from odoo.addons.liwan_core.models.outbound_mail import _signin_mail_allowed
from odoo.addons.liwan_core.models.sms_gateway import _signin_delivery_valid


class LiwanPlatformOutboundMail(models.AbstractModel):
    """A demo workspace has no sender and sends nothing after the commit."""
    _inherit = 'liwan.outbound.mail'

    @api.model
    def _liwan_sender(self):
        if not self.env['liwan.entitlement.service']._liwan_external_comms_allowed():
            return None
        return super()._liwan_sender()

    @api.model
    def _liwan_send_after_commit(self, label, uid, build, on_sent=None, on_failed=None, *, signin_scope=None):
        if not self.env['liwan.entitlement.service']._liwan_external_comms_allowed():
            return None
        if (self.env['liwan.entitlement.service']._liwan_restore_hold_active()
                and not _signin_delivery_valid(self.env, signin_scope, 'email')):
            return None
        return super()._liwan_send_after_commit(
            label, uid, build, on_sent=on_sent, on_failed=on_failed, signin_scope=signin_scope,
        )


class LiwanPlatformMailServer(models.Model):
    """The transport fence: a demo workspace never opens an SMTP socket, whoever calls `send_email`."""
    _inherit = 'ir.mail_server'

    def send_email(self, message, *args, **kwargs):
        if not self.env['liwan.entitlement.service']._liwan_external_comms_allowed():
            msg = 'demo_external_disabled'
            raise UserError(msg)
        if (self.env['liwan.entitlement.service']._liwan_restore_hold_active()
                and not _signin_mail_allowed(self.env, message)):
            msg = 'restore_external_disabled'
            raise UserError(msg)
        return super().send_email(message, *args, **kwargs)
