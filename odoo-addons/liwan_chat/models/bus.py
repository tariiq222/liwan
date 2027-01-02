# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.http import request

from odoo.addons.bus.models.bus import channel_with_db
from odoo.addons.bus.websocket import wsrequest
from odoo.addons.liwan_api.session_company import (
    SOCKET_COMPANY_CONTEXT,
    WORKING_COMPANY_KEY,
    socket_company_context,
)


def _is_chat_target(channel):
    return isinstance(channel, (tuple, list)) and len(channel) >= 3 and channel[1] == 'discuss.channel'


class LiwanChatBus(models.Model):
    _inherit = 'bus.bus'

    @api.model
    def _poll(self, channels, last=0, ignore_ids=None):
        """Recheck chat membership before delivering to an already-subscribed socket.

        R9: stock has no public per-recipient delivery hook. The supported
        subscription builder runs only on subscribe; send-side bus listeners
        cannot revoke a listening client's stored subscriptions. Odoo 19's
        bus/websocket.py:_dispatch_bus_notifications calls this model method in
        the socket user's fresh environment for every delivery. Filter targets
        here and keep the stock poll and platform lifecycle guard through super.
        """
        database = self.env.cr.dbname
        targets = [channel_with_db(database, channel) for channel in channels]
        chat_ids = {
            target[2] for target in targets
            if _is_chat_target(target) and target[0] == database
        }
        allowed_ids = set()
        context = socket_company_context(self.env, self.env.context.get(SOCKET_COMPANY_CONTEXT)) if chat_ids else None
        scoped = self.with_context(**context) if context else self
        if (
            chat_ids and context
            and scoped.env['liwan.entitlement.service']._liwan_feature_read('chat.enabled')
            and scoped.env['liwan.chat.service']._liwan_is_internal_chat_user(scoped.env.user)
        ):
            allowed_ids = set(scoped.env['discuss.channel'].search([
                ('id', 'in', list(chat_ids)),
                ('company_id', '=', scoped.env.company.id),
                ('is_member', '=', True),
            ]).ids)
        targets = [
            target for target in targets
            if not _is_chat_target(target)
            or (target[0] == database and target[2] in allowed_ids)
        ]
        return super()._poll(targets, last, ignore_ids)


class LiwanChatIrWebsocket(models.AbstractModel):
    _inherit = 'ir.websocket'

    def _build_bus_channel_list(self, channels):
        """Use the canonical server session company when stock chooses group subscriptions.

        This public subscription extension never writes the session. Delivery
        revalidates the separate server-written projection on every poll.
        """
        req = request or wsrequest
        selected = req.session.get(WORKING_COMPANY_KEY) if req.session.uid == self.env.uid else None
        context = socket_company_context(self.env, selected)
        scoped = self.with_context(**context) if context else self
        return super(LiwanChatIrWebsocket, scoped)._build_bus_channel_list(channels)
