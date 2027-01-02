# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

EVENTS_FEATURE = 'telephony.enabled'
RECORDING_FEATURE = 'telephony.recording'
QUEUES_FEATURE = 'telephony.queues'
IVR_FEATURE = 'telephony.ivr'
MONITORING_FEATURE = 'telephony.monitoring'
EXTENSIONS_LIMIT = 'telephony.extensions'


class LiwanTelephonyFeatureRegistry(models.AbstractModel):
    _inherit = 'liwan.feature.registry'

    @api.model
    def _liwan_feature_definitions(self):
        return super()._liwan_feature_definitions() + (
            {
                'key': 'telephony.enabled',
                'type': 'boolean',
                'owner': 'liwan_telephony',
                'module': 'liwan_telephony',
            },
            {
                'key': 'telephony.recording',
                'type': 'boolean',
                'owner': 'liwan_telephony',
                'module': 'liwan_telephony',
                'parent': 'telephony.enabled',
                'label_ar': 'التسجيل',
                'label_en': 'Recording',
            },
            {
                'key': 'telephony.queues',
                'type': 'boolean',
                'owner': 'liwan_telephony',
                'module': 'liwan_telephony',
                'parent': 'telephony.enabled',
                'label_ar': 'قوائم الانتظار',
                'label_en': 'Queues',
            },
            {
                'key': 'telephony.ivr',
                'type': 'boolean',
                'owner': 'liwan_telephony',
                'module': 'liwan_telephony',
                'parent': 'telephony.enabled',
                'label_ar': 'مخطط الرد الآلي',
                'label_en': 'Visual call routing',
            },
            {
                'key': 'telephony.monitoring',
                'type': 'boolean',
                'owner': 'liwan_telephony',
                'module': 'liwan_telephony',
                'parent': 'telephony.enabled',
                'label_ar': 'الاستماع للمكالمات الحية',
                'label_en': 'Live call monitoring',
            },
            {
                'key': 'telephony.extensions',
                'type': 'limit',
                'owner': 'liwan_telephony',
                'module': 'liwan_telephony',
                'label_ar': 'عدد التحويلات',
                'label_en': 'Extensions',
            },
        )

    @api.model
    def _liwan_module_definitions(self):
        return super()._liwan_module_definitions() + (
            {'id': 'liwan_telephony'},
        )
