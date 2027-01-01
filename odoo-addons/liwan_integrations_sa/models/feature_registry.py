# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class LiwanIntegrationsFeatureRegistry(models.AbstractModel):
    _inherit = 'liwan.feature.registry'

    @api.model
    def _liwan_feature_definitions(self):
        return super()._liwan_feature_definitions() + (
            {
                'key': 'integrations.enabled',
                'type': 'boolean',
                'owner': 'liwan_integrations_sa',
                'module': 'liwan_integrations_sa',
            },
            {
                'key': 'integrations.sites',
                'type': 'boolean',
                'owner': 'liwan_integrations_sa',
                'module': 'liwan_integrations_sa',
                'parent': 'integrations.enabled',
                'label_ar': 'ربط المواقع',
                'label_en': 'Website connection',
                'off_warning_ar': 'تتوقف المواقع المربوطة فورًا: يُرفض كل طلب يصل بمفتاح موقع حتى يُعاد تشغيل هذه الخاصية.',
                'off_warning_en': 'Connected websites stop at once: every request made with a site key is refused until this is '
                                  'switched back on.',
            },
        )

    @api.model
    def _liwan_module_definitions(self):
        return super()._liwan_module_definitions() + (
            {'id': 'liwan_integrations_sa'},
        )
