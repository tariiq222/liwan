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
                'off_warning_ar': 'تتوقف القناة في الاتجاهين. رسائل العملاء التي تصل أثناء الإيقاف لا تُحفظ، وقد لا يمكن استرجاعها. الرسائل الصادرة التي كانت في الانتظار تُرسل عند إعادة تشغيل الوحدة. تبقى المحادثات السابقة قابلة للقراءة.',
                'off_warning_en': 'The channel stops in both directions. Customer messages that arrive while it is off are not stored '
                                  'and may not be recoverable. Outgoing messages that were waiting are sent when the module is '
                                  'switched back on. Earlier conversations stay readable.',
            },
            {
                'key': 'inbox.tiktok',
                'type': 'boolean',
                'owner': 'liwan_inbox',
                'module': 'liwan_inbox',
                'parent': 'inbox.enabled',
                'label_ar': 'تيك توك',
                'label_en': 'TikTok',
                'off_warning_ar': 'يتوقف استقبال الرسائل والرد من ليوان، وما يصل أثناء الإيقاف لا يُحفظ. بعد إعادة التشغيل يمكن استيراد جزء منه (محادثات آخر 90 يومًا، وأحدث 20 رسالة في كل محادثة). الرسائل التلقائية التي يرسلها تيك توك، مثل الترحيب، تتوقف مع الوحدة وتعود عند إعادة تشغيلها. الرسائل الصادرة التي كانت في الانتظار تُرسل عند إعادة تشغيل الوحدة. تبقى المحادثات السابقة قابلة للقراءة.',
                'off_warning_en': 'Receiving and replying from LiwanOS stops, and messages that arrive while it is off are not stored. '
                                  'After switching it back on, part of them can be imported (conversations of the last 90 days, '
                                  'the 20 newest messages of each). Automatic messages that TikTok sends itself, such as the '
                                  'welcome, stop with the module and come back when it is switched on again. '
                                  'Outgoing messages that were waiting are sent when the module is switched back on. '
                                  'Earlier conversations stay readable.',
            },
            {
                'key': 'inbox.team',
                'type': 'boolean',
                'owner': 'liwan_inbox',
                'module': 'liwan_inbox',
                'parent': 'inbox.enabled',
                'label_ar': 'الفريق والتوزيع',
                'label_en': 'Team and distribution',
                'off_warning_ar': 'مع سياسة «المسند إليه فقط» لا تصل المحادثة الجديدة إلى الموظف إلا بعد أن يسندها أحد إليه، ويمكنك تفعيل التوزيع التلقائي.',
                'off_warning_en': 'With the "Assignee only" policy, a new conversation reaches an agent only after someone '
                                  'assigns it to them; you can turn on automatic distribution.',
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
                'label_ar': 'عدد القنوات',
                'label_en': 'Channels',
            },
            {
                'key': 'inbox.messages_out',
                'type': 'limit',
                'owner': 'liwan_inbox',
                'module': 'liwan_inbox',
                'label_ar': 'الرسائل الصادرة في الشهر',
                'label_en': 'Outbound messages per month',
            },
            {
                'key': 'inbox.campaign_recipients',
                'type': 'limit',
                'owner': 'liwan_inbox',
                'module': 'liwan_inbox',
                'label_ar': 'مستلمو الحملات في الشهر',
                'label_en': 'Campaign recipients per month',
            },
        )

    @api.model
    def _liwan_module_definitions(self):
        return super()._liwan_module_definitions() + (
            {'id': 'liwan_inbox'},
        )
