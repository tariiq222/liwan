# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.tests import new_test_user, tagged

from .common import LiwanApiCase

URL = '/api/v1/platform/features'
FIELDS = {
    'key', 'type', 'owner', 'parent', 'requires', 'label_ar', 'label_en', 'off_warning_ar', 'off_warning_en', 'presets',
}
ROOT = 'test_app.enabled'
BASIC = 'test_app.basic'
EXTRA = 'test_app.extra'
LIMIT = 'test_app.max_items'
PRESETS = (
    {'id': 'small', 'label_ar': 'صغيرة', 'label_en': 'Small', 'features': (BASIC,)},
    {'id': 'medium', 'label_ar': 'متوسطة', 'label_en': 'Medium', 'features': (BASIC, EXTRA)},
    {'id': 'large', 'label_ar': 'كبيرة', 'label_en': 'Large', 'features': (EXTRA, BASIC)},
)


def _probe(key, **metadata):
    return {'key': key, 'type': 'boolean', 'owner': 'liwan_platform', 'module': 'liwan_platform', **metadata}


@tagged('post_install', '-at_install', 'liwan')
class TestPlatformFeatures(LiwanApiCase):
    """A shared service names no application, so the metadata comes from a test-only application."""

    def setUp(self):
        super().setUp()
        registry = type(self.env['liwan.feature.registry'])
        definitions = registry._liwan_feature_definitions
        probes = (
            _probe(ROOT, presets=PRESETS),
            _probe(BASIC, parent=ROOT, label_ar='الأساسي', label_en='Basic'),
            _probe(
                EXTRA, parent=ROOT, requires=(BASIC,), label_ar='الإضافي', label_en='Extra',
                off_warning_ar='ستتوقف الرسائل', off_warning_en='Messages will stop',
            ),
            _probe(LIMIT, type='limit', label_ar='أقصى عدد', label_en='Maximum items'),
        )
        self.patch(registry, '_liwan_feature_definitions', lambda model: (*definitions(model), *probes))

    def _authenticate_admin(self):
        new_test_user(
            self.env, login='features_admin', password='features_admin_pass_123',
            groups='liwan_core.group_access_admin',
        )
        self.authenticate('features_admin', 'features_admin_pass_123')

    def test_lists_every_feature_with_its_metadata_in_definition_order(self):
        self._authenticate_admin()
        response = self.api('GET', URL)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(set(body), {'items', 'total'})
        self.assertEqual(body['total'], len(body['items']))
        self.assertEqual(
            [item['key'] for item in body['items']],
            list(self.env['liwan.feature.registry']._liwan_feature_map()),
        )
        for item in body['items']:
            self.assertEqual(set(item), FIELDS, item['key'])
        items = {item['key']: item for item in body['items']}
        self.assertEqual(items[EXTRA], {
            'key': EXTRA, 'type': 'boolean', 'owner': 'liwan_platform', 'parent': ROOT,
            'requires': [BASIC], 'label_ar': 'الإضافي', 'label_en': 'Extra',
            'off_warning_ar': 'ستتوقف الرسائل', 'off_warning_en': 'Messages will stop', 'presets': [],
        })
        for key in (ROOT, 'users.limit'):
            self.assertIsNone(items[key]['off_warning_ar'])
            self.assertIsNone(items[key]['off_warning_en'])
        self.assertEqual((items[LIMIT]['label_ar'], items[LIMIT]['label_en']), ('أقصى عدد', 'Maximum items'))
        self.assertIsNone(items[ROOT]['parent'])
        self.assertIsNone(items[ROOT]['label_ar'])
        self.assertIsNone(items[ROOT]['label_en'])
        self.assertEqual(
            items[ROOT]['presets'],
            [{**preset, 'features': list(preset['features'])} for preset in PRESETS],
        )

    def test_a_user_without_the_capability_is_refused(self):
        self.authenticate('api_emp', 'api_emp_pass_123')
        response = self.api('GET', URL)
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(response.json()['code'], 'forbidden')

    def test_a_capability_an_addon_registers_opens_the_registry_and_nothing_else(self):
        registry = type(self.env['liwan.feature.registry'])
        readers = registry._liwan_registry_reader_capabilities
        self.assertIn('settings.company.read', self.env['liwan.feature.registry']._liwan_registry_reader_capabilities())
        user = new_test_user(
            self.env, login='features_reader', password='features_reader_pass_123', groups='liwan_core.group_employee',
        )
        role = self.env['liwan.access.role'].create({
            'key': 'features_reader', 'name_ar': 'قارئ', 'name_en': 'Reader', 'type': 'custom',
            'permission_ids': [Command.set(self.env['liwan.access.permission'].search([('key', '=', 'access.roles.read')]).ids)],
        })
        self.env['liwan.access.service']._liwan_replace_assignments(
            user, [{'role_id': role.id, 'company_id': self.env.company.id}],
        )
        self.authenticate('features_reader', 'features_reader_pass_123')
        self.assertEqual(self.api('GET', URL).status_code, 403)
        self.patch(registry, '_liwan_registry_reader_capabilities', lambda model: (*readers(model), 'access.roles.read'))
        self.assertEqual(self.api('GET', URL).status_code, 200)
        self.assertEqual(self.api('GET', '/api/v1/admin/company').status_code, 403)

    def test_anonymous_is_refused(self):
        self.assertEqual(self.api('GET', URL).status_code, 401)
