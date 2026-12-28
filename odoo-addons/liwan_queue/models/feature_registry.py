# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class LiwanQueueFeatureRegistry(models.AbstractModel):
    _inherit = 'liwan.feature.registry'

    @api.model
    def _liwan_feature_definitions(self):
        return super()._liwan_feature_definitions() + (
            {
                'key': 'queue.enabled',
                'type': 'boolean',
                'owner': 'liwan_queue',
                'module': 'liwan_queue',
            },
            {
                'key': 'queue.kiosk',
                'type': 'boolean',
                'owner': 'liwan_queue',
                'module': 'liwan_queue',
                'parent': 'queue.enabled',
                'label_ar': 'جهاز إصدار التذاكر',
                'label_en': 'Kiosk',
            },
            {
                'key': 'queue.display',
                'type': 'boolean',
                'owner': 'liwan_queue',
                'module': 'liwan_queue',
                'parent': 'queue.enabled',
                'label_ar': 'شاشة النداء',
                'label_en': 'Display',
            },
            {
                'key': 'queue.mobile',
                'type': 'boolean',
                'owner': 'liwan_queue',
                'module': 'liwan_queue',
                'parent': 'queue.enabled',
                'label_ar': 'التذكرة على الجوال',
                'label_en': 'Mobile ticket',
            },
        )

    @api.model
    def _liwan_module_definitions(self):
        return super()._liwan_module_definitions() + (
            {'id': 'liwan_queue'},
        )
