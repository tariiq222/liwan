# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, tagged

CHANNEL_MODULES = ('inbox.whatsapp', 'inbox.tiktok')
WARNING = (
    'تتوقف القناة في الاتجاهين. رسائل العملاء التي تصل أثناء الإيقاف لا تُحفظ ولا يمكن استرجاعها. تبقى المحادثات السابقة قابلة للقراءة.',
    ('The channel stops in both directions. Customer messages that arrive while it is off are not stored '
     'and cannot be recovered. Earlier conversations stay readable.'),
)
LIMIT_LABELS = {
    'inbox.channels': ('عدد القنوات', 'Channels'),
    'inbox.messages_out': ('الرسائل الصادرة في الشهر', 'Outbound messages per month'),
    'inbox.campaign_recipients': ('مستلمو الحملات في الشهر', 'Campaign recipients per month'),
}


@tagged('post_install', '-at_install')
class TestInboxFeatureDeclarations(TransactionCase):

    def _features(self):
        definitions = self.env['liwan.feature.registry']._liwan_feature_definitions()
        return {item['key']: item for item in definitions}

    def test_each_limit_has_both_labels(self):
        features = self._features()
        for key, labels in LIMIT_LABELS.items():
            with self.subTest(key=key):
                self.assertEqual((features[key].get('label_ar'), features[key].get('label_en')), labels)

    def test_only_the_channel_modules_warn_before_going_off(self):
        modules = {
            key: (item.get('off_warning_ar'), item.get('off_warning_en'))
            for key, item in self._features().items()
            if item.get('parent') == 'inbox.enabled'
        }
        for key, warning in modules.items():
            with self.subTest(key=key):
                self.assertEqual(warning, WARNING if key in CHANNEL_MODULES else (None, None))
        self.assertLessEqual(set(CHANNEL_MODULES), set(modules))
