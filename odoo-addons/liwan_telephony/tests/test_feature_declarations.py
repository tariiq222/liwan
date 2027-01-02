# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, tagged

LIMIT_LABELS = {
    'telephony.extensions': ('عدد التحويلات', 'Extensions'),
}


@tagged('post_install', '-at_install')
class TestTelephonyFeatureDeclarations(TransactionCase):

    def _features(self):
        definitions = self.env['liwan.feature.registry']._liwan_feature_definitions()
        return {item['key']: item for item in definitions}

    def test_live_monitoring_is_a_part_of_the_phone(self):
        feature = self._features()['telephony.monitoring']
        self.assertEqual((feature['type'], feature['owner'], feature['parent']), ('boolean', 'liwan_telephony', 'telephony.enabled'))
        self.assertEqual((feature['label_ar'], feature['label_en']), ('الاستماع للمكالمات الحية', 'Live call monitoring'))

    def test_each_limit_has_both_labels(self):
        features = self._features()
        for key, labels in LIMIT_LABELS.items():
            with self.subTest(key=key):
                self.assertEqual((features[key].get('label_ar'), features[key].get('label_en')), labels)
