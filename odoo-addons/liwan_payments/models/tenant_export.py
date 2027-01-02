# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from odoo.addons.liwan_api.models.tenant_export_hooks import REASON_CREDENTIALS


class LiwanPaymentsTenantExport(models.AbstractModel):
    _inherit = 'liwan.tenant.export.hooks'

    @api.model
    def _liwan_export_technical_models(self):
        return {
            **super()._liwan_export_technical_models(),
            'liwan.payments.statement': REASON_CREDENTIALS,
            'liwan.payments.buy.link': REASON_CREDENTIALS,
            'liwan.payments.buy.quote': REASON_CREDENTIALS,
            'liwan.payments.buy.verification': REASON_CREDENTIALS,
        }
