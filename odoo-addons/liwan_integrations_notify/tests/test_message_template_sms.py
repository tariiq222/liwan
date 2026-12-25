# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_api.tests.common import PROBE_FEATURE
from odoo.addons.liwan_integrations_sa.models.constants import (
    FEATURE as INTEGRATIONS_FEATURE,
)
from odoo.addons.liwan_integrations_sa.tests.common import PASSWORD
from odoo.addons.liwan_integrations_sa.tests.test_integrations_messaging import (
    RECIPIENT,
    MessagingCase,
)
from odoo.addons.liwan_integrations_sa.tests.test_integrations_twilio import OTHER_SID
from odoo.addons.liwan_notify.models.access_service import MAIL_TEMPLATES_MANAGE
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

ROUTE = '/api/v1/settings/message-templates'
PROBE_KEY = 'probe.sms_bridge'
PROBE_TEMPLATE = {
    'key': PROBE_KEY,
    'owner': 'liwan_notify',
    'app': 'probe',
    'feature_key': PROBE_FEATURE,
    'channels': ('email', 'sms'),
    'auto_channels': ('email',),
    'title_ar': 'قالب رسالة نصية',
    'title_en': 'SMS probe template',
    'description_ar': 'قالب اختبار جسر الرسائل النصية',
    'description_en': 'Template for testing the SMS bridge',
    'variables': (
        {
            'key': 'customer_name',
            'label_ar': 'اسم العميل',
            'label_en': 'Customer name',
            'sample_ar': 'نورة',
            'sample_en': 'Nora',
        },
    ),
    'default_subject_ar': 'مرحباً {{customer_name}}',
    'default_subject_en': 'Hello {{customer_name}}',
    'default_body_ar': 'تفاصيل {{customer_name}}',
    'default_body_en': 'Details for {{customer_name}}',
    'default_sms_ar': 'مرحباً {{customer_name}} من ليوان',
    'default_sms_en': 'Hello {{customer_name}} from Liwan',
}


@tagged('post_install', '-at_install', 'liwan')
class TestMessageTemplateSmsBridge(MessagingCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tpl_only_manager = new_test_user(
            cls.env,
            login='tpl_only_sms_manager',
            password=PASSWORD,
            name='Template Only Manager',
            groups='liwan_core.group_employee',
        )
        permission = cls.env['liwan.access.permission'].search([('key', '=', MAIL_TEMPLATES_MANAGE)])
        role = cls.env['liwan.access.role'].create({
            'key': 'bridge_tpl_only_manager',
            'name_ar': 'مدير قوالب فقط',
            'type': 'custom',
            'permission_ids': [Command.set(permission.ids)],
        })
        cls.env['liwan.access.service']._liwan_replace_assignments(cls.tpl_only_manager, [{
            'role_id': role.id,
            'company_id': cls.env.company.id,
        }])

    def setUp(self):
        super().setUp()
        registry = type(self.env['liwan.message.template.registry'])
        self.patch(registry, '_liwan_message_templates', lambda model: (PROBE_TEMPLATE,))

    def test_sms_test_send_delegates_to_integration_messaging(self):
        # User holding only mail.templates.manage (not integrations.manage) can send SMS tests.
        self.login(self.tpl_only_manager)
        response = self.api('POST', f'{ROUTE}/{PROBE_KEY}/test', {
            'channel': 'sms',
            'lang': 'ar',
            'to': RECIPIENT,
        })
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(set(body), {'channel', 'message_id', 'state', 'segments'})
        self.assertEqual((body['channel'], body['state'], body['segments']), ('sms', 'queued', 1))
        row = self.Message.browse(body['message_id'])
        self.assertEqual((row.to, row.channel, row.origin, row.body), (RECIPIENT, 'sms', 'test', 'مرحباً نورة من ليوان'))
        self.assertEqual(row.sender_id, self.sms)

        # English draft with explicit sender_id.
        draft_resp = self.api('POST', f'{ROUTE}/{PROBE_KEY}/test', {
            'channel': 'sms',
            'lang': 'en',
            'to': RECIPIENT,
            'sender_id': self.sms.id,
            'draft': {'sms_en': 'Draft for {{customer_name}}'},
        })
        self.assertEqual(draft_resp.status_code, 200, draft_resp.text)
        draft_row = self.Message.browse(draft_resp.json()['message_id'])
        self.assertEqual(draft_row.body, 'Draft for Nora')

    def test_sms_test_rejects_foreign_company_sender_and_closed_integrations_feature(self):
        other = self.env['res.company'].create({'name': 'Foreign SMS Company'})
        foreign_conn = self.make_twilio(external_id=OTHER_SID, company=other)
        foreign_sender = self.env['liwan.integration.sender'].with_company(other).create({
            'company_id': other.id,
            'connection_id': foreign_conn.id,
            'channel': 'sms',
            'kind': 'alphanumeric',
            'value': 'ForeignCo',
            'is_default': True,
        })
        self.login(self.admin)
        wrong_sender = self.api('POST', f'{ROUTE}/{PROBE_KEY}/test', {
            'channel': 'sms',
            'to': RECIPIENT,
            'sender_id': foreign_sender.id,
        })
        self.assertError(wrong_sender, 422, 'sender_unavailable')

        profile = self.env.ref('liwan_platform.tenant_profile')
        profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({
            'features': {**(profile.features or {}), INTEGRATIONS_FEATURE: False},
        })
        closed = self.api('POST', f'{ROUTE}/{PROBE_KEY}/test', {'channel': 'sms', 'to': RECIPIENT})
        self.assertError(closed, 403, 'feature_not_included')

    def test_machine_identity_has_company_scoped_read_only_access_to_templates(self):
        other = self.env['res.company'].create({'name': 'Machine Key Company B'})
        Template = self.env['liwan.message.template']
        own = Template.with_company(self.env.company).create({
            'company_id': self.env.company.id,
            'template_key': PROBE_KEY,
            'subject_ar': 'قالب الشركة أ',
            'subject_en': 'Company A template',
            'body_ar': 'مرحباً {{customer_name}}',
            'body_en': 'Hi {{customer_name}}',
            'sms_ar': 'نص أ {{customer_name}}',
            'sms_en': 'SMS A {{customer_name}}',
            'revision': 1,
        })
        foreign = Template.with_company(other).create({
            'company_id': other.id,
            'template_key': PROBE_KEY,
            'subject_ar': 'قالب الشركة ب',
            'subject_en': 'Company B template',
            'body_ar': 'محتوى ب',
            'body_en': 'Body B',
            'revision': 1,
        })
        machine = self.env.ref('liwan_integrations_sa.user_integration_key')
        machine_env = Template.with_user(machine).with_context(allowed_company_ids=[self.env.company.id])
        self.assertEqual(machine_env.search([]), own)
        self.assertFalse(machine_env.search([]) & foreign)

        rendered = self.env['liwan.message.template.registry'].with_user(machine).with_context(
            allowed_company_ids=[self.env.company.id],
        )._liwan_render_email(PROBE_KEY, {'customer_name': 'Nora'})
        self.assertEqual(rendered['subject'], 'قالب الشركة أ / Company A template')

        with self.assertRaises(AccessError):
            own.with_user(machine).with_context(allowed_company_ids=[self.env.company.id]).write({'subject_ar': 'x'})
        with self.assertRaises(AccessError):
            machine_env.create({'company_id': self.env.company.id, 'template_key': 'probe.write_attempt'})
        with self.assertRaises(AccessError):
            own.with_user(machine).with_context(allowed_company_ids=[self.env.company.id]).unlink()
