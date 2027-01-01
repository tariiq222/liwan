# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from .constants import (
    CAMPAIGN_RECIPIENTS_LIMIT,
    CHANNELS_LIMIT,
    INBOX_FEATURE,
    TEAM_FEATURE,
)

# Providers' deliveries are facts that already happened: they are recorded whatever the tenant's state.
INBOUND_HOOK_PATHS = frozenset({'/api/v1/inbox/hooks/whatsapp', '/api/v1/inbox/hooks/tiktok'})


class LiwanInboxEntitlementService(models.AbstractModel):
    _inherit = 'liwan.entitlement.service'

    @api.model
    def _liwan_api_write_allowed(self, path):
        return path in INBOUND_HOOK_PATHS or super()._liwan_api_write_allowed(path)

    @api.model
    def _liwan_inbox_teams_act(self):
        """Whether the stored teams decide who reads, receives and answers; if not, the inbox is one shared box.

        It is one only while the current policy has the application without its team module (owner decision 2026-12-31).
        Switching the whole application off closes the team module with it, and widens nobody's view of the history that
        stays readable. The policy decides, not the lifecycle: an unpaid or expired tenant keeps its teams.
        """
        return self._liwan_feature_included(TEAM_FEATURE) or not self._liwan_feature_included(INBOX_FEATURE)

    @api.model
    def _liwan_inbox_distribution_acts(self):
        """Whether new conversations are assigned automatically: by the team module, or in one shared box by the company's policy.

        Distribution is a write, so an unpaid or expired tenant gets none (owner decision 2027-01-01).
        """
        return self._liwan_feature_write(TEAM_FEATURE) or (
            self._liwan_feature_write(INBOX_FEATURE) and not self._liwan_inbox_teams_act()
        )

    @api.model
    def _liwan_count_usage(self, limit_key):
        if limit_key == CHANNELS_LIMIT:
            return self._liwan_count_channels()
        if limit_key == CAMPAIGN_RECIPIENTS_LIMIT:
            return self.env['liwan.inbox.campaign.recipient']._liwan_count_dispatched_this_month()
        return super()._liwan_count_usage(limit_key)

    @api.model
    def _liwan_count_channels(self):
        self.env.cr.execute('SELECT count(*) FROM liwan_inbox_channel')
        return self.env.cr.fetchone()[0]

    @api.model
    def _liwan_claim_channels(self, delta):
        return self._liwan_claim(CHANNELS_LIMIT, self._liwan_count_channels(), delta)
