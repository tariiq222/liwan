# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Healthcare data stays out of the general tenant export: this addon declares no dataset, and every model of the
application is mapped to the clinical reason, which also refuses a dataset another addon would declare over one."""
from odoo import api, models

from odoo.addons.liwan_api.models.tenant_export_hooks import REASON_CLINICAL

MODEL_PREFIX = 'liwan.healthcare.'


class LiwanHealthcareTenantExport(models.AbstractModel):
    _inherit = 'liwan.tenant.export.hooks'

    @api.model
    def _liwan_export_technical_models(self):
        # Read from the registry, so a model added later cannot be forgotten.
        return {
            **super()._liwan_export_technical_models(),
            **dict.fromkeys((name for name in self.env.registry if name.startswith(MODEL_PREFIX)), REASON_CLINICAL),
        }
