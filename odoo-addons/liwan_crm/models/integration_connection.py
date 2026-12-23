# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models

from .crm_lead_intake import TURNSTILE_PROVIDER
from odoo.addons.liwan_crm.providers import turnstile


class LiwanCrmIntegrationConnection(models.Model):
    _inherit = 'liwan.integration.connection'

    def _liwan_probe(self):
        """The Turnstile connection is probed by CRM's own provider module; every other provider by the service."""
        if self.provider == TURNSTILE_PROVIDER:
            return turnstile.probe(self.external_id, self._liwan_provider_credentials(recheck_marked=True))
        return super()._liwan_probe()
