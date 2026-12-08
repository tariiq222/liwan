# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.http import SessionExpiredException

from odoo.addons.bus.websocket import wsrequest

# A socket outlives the handshake the tenant lifecycle gate saw (``ir.http``), so a suspension is checked again on
# both directions of an open one. Stock closes the socket with SESSION_EXPIRED on this exception.


class LiwanPlatformIrWebsocket(models.AbstractModel):
    _inherit = 'ir.websocket'

    @classmethod
    def _authenticate(cls):
        """Every message a client sends: close the socket of a session the tenant lifecycle forbids."""
        super()._authenticate()
        wsrequest.env['bus.bus']._liwan_assert_socket_allowed()


class LiwanPlatformBus(models.Model):
    _inherit = 'bus.bus'

    @api.model
    def _liwan_assert_socket_allowed(self):
        if self.env['liwan.entitlement.service']._liwan_session_forbidden(self.env.user):
            raise SessionExpiredException()

    @api.model
    def _poll(self, channels, last=0, ignore_ids=None):
        """Every delivery: a socket that only listens is closed by the next notification, which it never receives.

        ``_poll`` is the one model call stock makes while dispatching to an open socket.
        """
        self._liwan_assert_socket_allowed()
        return super()._poll(channels, last, ignore_ids)
