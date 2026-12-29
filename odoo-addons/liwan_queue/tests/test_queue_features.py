# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'liwan')
class TestQueueFeatures(TransactionCase):

    def test_registry_declares_enabled_and_three_child_modules(self):
        definitions = {
            item['key']: item
            for item in self.env['liwan.feature.registry']._liwan_feature_definitions()
            if item['owner'] == 'liwan_queue'
        }
        self.assertEqual(set(definitions), {'queue.enabled', 'queue.kiosk', 'queue.display', 'queue.mobile'})
        self.assertEqual(definitions['queue.enabled']['type'], 'boolean')
        for key in ('queue.kiosk', 'queue.display', 'queue.mobile'):
            self.assertEqual(
                (definitions[key]['type'], definitions[key]['parent']), ('boolean', 'queue.enabled'), key,
            )
