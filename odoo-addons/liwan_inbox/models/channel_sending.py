# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Sending health of a channel for campaigns: the messaging-limit budget and the Marketing Messages API choice."""
from odoo import fields, models
from odoo.exceptions import UserError

from .campaign_constants import (
    DEFAULT_TIER_CAP,
    MARKETING_APIS,
    MARKETING_ONBOARDINGS,
    TIER_CAPS,
)
from .constants import ROLLING_DAY
from odoo.addons.liwan_inbox.adapters import whatsapp

# Unique customers messaged outside a service window, over every channel of one business account: Meta keeps the
# limit per account, so the channels of every company that connected it count together.
USED_ADDRESSES_SQL = """
    SELECT DISTINCT identity.address
      FROM liwan_inbox_message message
      JOIN liwan_inbox_conversation conversation ON conversation.id = message.conversation_id
      JOIN liwan_inbox_channel channel ON channel.id = conversation.channel_id
      JOIN liwan_inbox_contact_identity identity ON identity.id = conversation.identity_id
     WHERE message.direction = 'out' AND message.business_initiated AND message.delivery_state != 'failed'
       AND message.date >= %s AND channel.connection_id = ANY(%s)
"""


class LiwanInboxChannelSending(models.Model):
    _inherit = 'liwan.inbox.channel'

    marketing_api = fields.Selection(MARKETING_APIS, required=True, default='cloud_api')
    marketing_onboarding = fields.Selection(MARKETING_ONBOARDINGS, required=True, default='unknown')
    sending_checked_at = fields.Datetime()
    campaign_ids = fields.One2many('liwan.inbox.campaign', 'channel_id')

    def unlink(self):
        if self.campaign_ids:
            raise UserError(self.env._('A channel with campaigns cannot be deleted; disable it instead.'))
        return super().unlink()

    def _liwan_tier_cap(self):
        """Unique customers Meta lets the business message per rolling day (None: unlimited)."""
        self.ensure_one()
        return TIER_CAPS.get(self.messaging_limit, DEFAULT_TIER_CAP)

    def _liwan_used_addresses(self):
        """The WhatsApp ids messaged outside a service window in the last 24 hours over the channel's business account."""
        self.ensure_one()
        self.env.flush_all()
        self.env.cr.execute(USED_ADDRESSES_SQL, [fields.Datetime.now() - ROLLING_DAY, self.connection_id._liwan_account_connection_ids()])
        return {row[0] for row in self.env.cr.fetchall()}

    def _liwan_remaining_24h(self, used=None):
        """Customers that can still be messaged now (None: unlimited)."""
        self.ensure_one()
        cap = self._liwan_tier_cap()
        if cap is None:
            return None
        return max(cap - len(self._liwan_used_addresses() if used is None else used), 0)

    def _liwan_refresh_sending(self):
        """Read the number's tier and quality and the Marketing Messages API onboarding from Meta; a provider error propagates."""
        self.ensure_one()
        self._liwan_fetch_health()
        if self._liwan_is_twilio():
            self.sending_checked_at = fields.Datetime.now()
            return
        credentials = self._liwan_credentials()
        self.write({
            'marketing_onboarding': whatsapp.fetch_marketing_onboarding(credentials),
            'sending_checked_at': fields.Datetime.now(),
        })
