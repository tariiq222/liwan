# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, tagged

WARNINGS = {
    'inbox.whatsapp': (
        'تتوقف القناة في الاتجاهين. رسائل العملاء التي تصل أثناء الإيقاف لا تُحفظ، وقد لا يمكن استرجاعها. تبقى المحادثات السابقة قابلة للقراءة.',
        ('The channel stops in both directions. Customer messages that arrive while it is off are not stored '
         'and may not be recoverable. Earlier conversations stay readable.'),
    ),
    'inbox.tiktok': (
        'يتوقف استقبال الرسائل والرد من ليوان، وما يصل أثناء الإيقاف لا يُحفظ. بعد إعادة التشغيل يمكن استيراد جزء منه (محادثات آخر 90 يومًا، وأحدث 20 رسالة في كل محادثة). الرسائل التلقائية التي يرسلها تيك توك، مثل الترحيب، تستمر ما لم توقفها قبل إيقاف الوحدة. تبقى المحادثات السابقة قابلة للقراءة.',
        ('Receiving and replying from LiwanOS stops, and messages that arrive while it is off are not stored. '
         'After switching it back on, part of them can be imported (conversations of the last 90 days, the 20 newest '
         'messages of each). Automatic messages that TikTok sends itself, such as the welcome, continue unless you '
         'turn them off before switching the module off. Earlier conversations stay readable.'),
    ),
}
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
                self.assertEqual(warning, WARNINGS.get(key, (None, None)))
        self.assertLessEqual(set(WARNINGS), set(modules))
