# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class LiwanInboxFeatureRegistry(models.AbstractModel):
    _inherit = 'liwan.feature.registry'

    @api.model
    def _liwan_feature_definitions(self):
        # Literal entries: tools/catalog_check.py reads the definitions from source.
        modules = (
            {
                'key': 'inbox.whatsapp',
                'type': 'boolean',
                'owner': 'liwan_inbox',
                'module': 'liwan_inbox',
                'parent': 'inbox.enabled',
                'label_ar': 'واتساب',
                'label_en': 'WhatsApp',
            },
            {
                'key': 'inbox.tiktok',
                'type': 'boolean',
                'owner': 'liwan_inbox',
                'module': 'liwan_inbox',
                'parent': 'inbox.enabled',
                'label_ar': 'تيك توك',
                'label_en': 'TikTok',
            },
            {
                'key': 'inbox.team',
                'type': 'boolean',
                'owner': 'liwan_inbox',
                'module': 'liwan_inbox',
                'parent': 'inbox.enabled',
                'label_ar': 'الفريق والتوزيع',
                'label_en': 'Team and distribution',
            },
            {
                'key': 'inbox.automation',
                'type': 'boolean',
                'owner': 'liwan_inbox',
                'module': 'liwan_inbox',
                'parent': 'inbox.enabled',
                'label_ar': 'الأتمتة',
                'label_en': 'Automation',
            },
            {
                'key': 'inbox.flows',
                'type': 'boolean',
                'owner': 'liwan_inbox',
                'module': 'liwan_inbox',
                'parent': 'inbox.enabled',
                'label_ar': 'النماذج',
                'label_en': 'Forms',
            },
            {
                'key': 'inbox.reports',
                'type': 'boolean',
                'owner': 'liwan_inbox',
                'module': 'liwan_inbox',
                'parent': 'inbox.enabled',
                'label_ar': 'تقارير رسائل العملاء',
                'label_en': 'Customer message reports',
            },
            {
                'key': 'inbox.campaigns',
                'type': 'boolean',
                'owner': 'liwan_inbox',
                'module': 'liwan_inbox',
                'parent': 'inbox.enabled',
                'label_ar': 'الحملات',
                'label_en': 'Campaigns',
            },
            {
                'key': 'inbox.catalog',
                'type': 'boolean',
                'owner': 'liwan_inbox',
                'module': 'liwan_inbox',
                'parent': 'inbox.enabled',
                'label_ar': 'الكتالوج',
                'label_en': 'Catalog',
            },
        )
        return super()._liwan_feature_definitions() + (
            {
                'key': 'inbox.enabled',
                'type': 'boolean',
                'owner': 'liwan_inbox',
                'module': 'liwan_inbox',
                'presets': (
                    {
                        'id': 'reply',
                        'label_ar': 'رد بسيط',
                        'label_en': 'Simple reply',
                        'features': (
                            'inbox.whatsapp',
                        ),
                    },
                    {
                        'id': 'service',
                        'label_ar': 'خدمة العملاء',
                        'label_en': 'Customer service',
                        'features': (
                            'inbox.whatsapp', 'inbox.team', 'inbox.automation', 'inbox.reports',
                        ),
                    },
                    {
                        'id': 'selling',
                        'label_ar': 'بيع بالمحادثة',
                        'label_en': 'Selling by chat',
                        'features': (
                            'inbox.whatsapp', 'inbox.tiktok', 'inbox.automation', 'inbox.campaigns', 'inbox.catalog',
                        ),
                    },
                    {
                        'id': 'full',
                        'label_ar': 'كامل',
                        'label_en': 'Full',
                        'features': tuple(module['key'] for module in modules),
                    },
                ),
            },
            *modules,
            {
                'key': 'inbox.channels',
                'type': 'limit',
                'owner': 'liwan_inbox',
                'module': 'liwan_inbox',
            },
            {
                'key': 'inbox.messages_out',
                'type': 'limit',
                'owner': 'liwan_inbox',
                'module': 'liwan_inbox',
            },
            {
                'key': 'inbox.campaign_recipients',
                'type': 'limit',
                'owner': 'liwan_inbox',
                'module': 'liwan_inbox',
            },
        )

    @api.model
    def _liwan_module_definitions(self):
        return super()._liwan_module_definitions() + (
            {'id': 'liwan_inbox'},
        )
