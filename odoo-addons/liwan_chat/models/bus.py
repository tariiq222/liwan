# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from odoo.addons.bus.models.bus import channel_with_db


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
        if (
            chat_ids
            and self.env['liwan.entitlement.service']._liwan_feature_read('chat.enabled')
            and self.env['liwan.chat.service']._liwan_is_internal_chat_user(self.env.user)
        ):
            allowed_ids = set(self.env['discuss.channel'].search([
                ('id', 'in', list(chat_ids)),
                ('company_id', '=', self.env.company.id),
                ('is_member', '=', True),
            ]).ids)
        targets = [
            target for target in targets
            if not _is_chat_target(target)
            or (target[0] == database and target[2] in allowed_ids)
        ]
        return super()._poll(targets, last, ignore_ids)
