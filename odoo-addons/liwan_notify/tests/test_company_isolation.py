# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Company isolation of message template customizations and inventory of liwan_notify GET record routes."""
from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged
from odoo.tests.common import HOST

from odoo.addons.liwan_api.tests.common import (
    PROBE_FEATURE,
    LiwanApiCase,
    assert_isolation_discovery,
    cover_isolation_routes,
    register_probe_feature,
    set_probe_feature,
)

TEMPLATE_ROUTE = '/api/v1/settings/message-templates/<string:template_key>'
EXPECTED_GET_RECORD_ROUTES = 1
cover_isolation_routes([TEMPLATE_ROUTE], 'liwan_notify test_company_isolation')

PROBE_KEY = 'probe.isolation'
PROBE_DESCRIPTOR = {
    'key': PROBE_KEY,
    'owner': 'liwan_notify',
    'app': 'probe',
    'feature_key': PROBE_FEATURE,
    'channels': ('email', 'sms'),
    'auto_channels': ('email',),
    'title_ar': 'قالب اختبار العزل',
    'title_en': 'Isolation probe template',
    'description_ar': 'قالب للتحقق من عزل الشركات',
    'description_en': 'Template used to verify company isolation',
    'variables': (
        {
            'key': 'customer_name',
            'label_ar': 'اسم العميل',
            'label_en': 'Customer name',
            'sample_ar': 'سارة',
            'sample_en': 'Sara',
        },
    ),
    'default_subject_ar': 'مرحباً {{customer_name}}',
    'default_subject_en': 'Hello {{customer_name}}',
    'default_body_ar': 'نص افتراضي',
    'default_body_en': 'Default body',
    'default_sms_ar': 'رسالة {{customer_name}}',
    'default_sms_en': 'SMS {{customer_name}}',
}


@tagged('post_install', '-at_install', 'liwan')
class TestLiwanNotifyIsolationDiscovery(LiwanApiCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company_a = cls.env.company
        cls.company_b = cls.env['res.company'].create({'name': 'Notify Templates Company B'})
        cls.manager_a = new_test_user(
            cls.env,
            login='tpl_iso_manager_a',
            password='tpl_iso_pass_123',
            name='Template Manager A',
            groups='liwan_core.group_employee',
            company_id=cls.company_a.id,
            company_ids=[Command.set([cls.company_a.id, cls.company_b.id])],
        )
        cls.manager_b = new_test_user(
            cls.env,
            login='tpl_iso_manager_b',
            password='tpl_iso_pass_123',
            name='Template Manager B',
            groups='liwan_core.group_employee',
            company_id=cls.company_b.id,
            company_ids=[Command.set([cls.company_b.id])],
        )
        admin_role = cls.env.ref('liwan_core.role_system_admin')
        access = cls.env['liwan.access.service']
        access.with_company(cls.company_a)._liwan_replace_assignments(
            cls.manager_a, [{'role_id': admin_role.id, 'company_id': cls.company_a.id}],
        )
        access.with_company(cls.company_b)._liwan_replace_assignments(
            cls.manager_b, [{'role_id': admin_role.id, 'company_id': cls.company_b.id}],
        )

    def setUp(self):
        super().setUp()
        register_probe_feature(self)
        set_probe_feature(self, enabled=True)
        registry = type(self.env['liwan.message.template.registry'])
        self.patch(registry, '_liwan_message_templates', lambda model: (PROBE_DESCRIPTOR,))
        Template = self.env['liwan.message.template']
        self.row_a = Template.with_company(self.company_a).create({
            'company_id': self.company_a.id,
            'template_key': PROBE_KEY,
            'subject_ar': 'تخصيص شركة أ',
            'subject_en': 'Company A custom',
            'body_ar': 'محتوى أ',
            'body_en': 'Body A',
            'sms_ar': 'نص أ',
            'sms_en': 'SMS A',
            'revision': 1,
        })
        self.row_b = Template.with_company(self.company_b).create({
            'company_id': self.company_b.id,
            'template_key': PROBE_KEY,
            'subject_ar': 'تخصيص شركة ب',
            'subject_en': 'Company B custom',
            'body_ar': 'محتوى ب',
            'body_en': 'Body B',
            'sms_ar': 'نص ب',
            'sms_en': 'SMS B',
            'revision': 2,
        })

    def test_orm_isolates_message_templates_by_company(self):
        env_a = self.env['liwan.message.template'].with_user(self.manager_a).with_context(
            allowed_company_ids=[self.company_a.id],
        )
        self.assertEqual(env_a.search([]), self.row_a)
        with self.assertRaises(AccessError):
            self.row_b.with_user(self.manager_a).with_context(
                allowed_company_ids=[self.company_a.id],
            ).read(['subject_ar'])
        # Membership in company_b without a write role in company_b must not allow writes there.
        with self.assertRaises(AccessError):
            self.row_b.with_user(self.manager_a).with_context(
                allowed_company_ids=[self.company_b.id],
            ).write({'subject_ar': 'hijack'})

    def test_template_routes_stay_pinned_to_working_company_under_forgery(self):
        self.authenticate('tpl_iso_manager_a', 'tpl_iso_pass_123')
        path = f'/api/v1/settings/message-templates/{PROBE_KEY}'
        plain = self.api('GET', path)
        self.assertEqual(plain.status_code, 200, plain.text)
        self.assertEqual(plain.json()['values']['subject_en'], 'Company A custom')

        forged = f'{self.company_b.id}-{self.company_a.id}'
        self.opener.cookies.set('cids', forged, domain=HOST, path='/')
        try:
            for response in (
                self.api('GET', path),
                self.api('GET', f'{path}?cids={self.company_b.id},{self.company_a.id}'),
            ):
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()['values']['subject_en'], 'Company A custom')
                self.assertNotIn('Company B custom', response.text)
        finally:
            self.opener.cookies.clear(domain=HOST, path='/', name='cids')

        listed = self.api('GET', '/api/v1/settings/message-templates')
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(listed.json()['items'][0]['values']['subject_en'], 'Company A custom')

        self.authenticate('tpl_iso_manager_b', 'tpl_iso_pass_123')
        other = self.api('GET', path)
        self.assertEqual(other.status_code, 200, other.text)
        self.assertEqual(other.json()['values']['subject_en'], 'Company B custom')
        self.assertEqual(other.json()['revision'], 2)

    def test_discovery_covers_every_get_record_route(self):
        assert_isolation_discovery(self, 'liwan_notify', EXPECTED_GET_RECORD_ROUTES)
