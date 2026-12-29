# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, tagged

LIMIT_LABELS = {
    'projects.max_projects': ('عدد المشاريع', 'Projects'),
}


@tagged('post_install', '-at_install')
class TestPmoFeatureDeclarations(TransactionCase):

    def _features(self):
        definitions = self.env['liwan.feature.registry']._liwan_feature_definitions()
        return {item['key']: item for item in definitions}

    def test_each_limit_has_both_labels(self):
        features = self._features()
        for key, labels in LIMIT_LABELS.items():
            with self.subTest(key=key):
                self.assertEqual((features[key].get('label_ar'), features[key].get('label_en')), labels)
