# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class LiwanFeatureRegistryReaders(models.AbstractModel):
    _inherit = 'liwan.feature.registry'

    @api.model
    def _liwan_registry_reader_capabilities(self):
        """The capabilities that may read the registry, any one of them; an addon whose screen shows it adds its own."""
        return ('settings.company.read',)
