# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.policy import SMTP
from unittest.mock import patch

from markupsafe import Markup
from psycopg2 import IntegrityError
from psycopg2.errors import UniqueViolation

from odoo import Command
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import config

from .common import make_demo
from .test_mail_domain import PLATFORM_SENDER, DomainFixture
from odoo.addons.liwan_api.tests.common import (
    PROBE_FEATURE,
    LiwanApiCase,
    register_probe_feature,
    set_probe_feature,
)
from odoo.addons.liwan_notify.models.access_service import (
    MAIL_DOMAIN_MANAGE,
    MAIL_TEMPLATES_MANAGE,
)
from odoo.addons.liwan_notify.models.message_template import (
    BODY_MAX,
    SMS_MAX,
    SUBJECT_MAX,
    LiwanMessageTemplateRegistry,
    MessageTemplateInputError,
    render_text,
    sms_metrics,
    text_to_safe_html,
)
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

ROUTE = '/api/v1/settings/message-templates'
SECOND_FEATURE = 'test_probe_second.enabled'
VALID_SID = 'HX' + 'a1b2c3d4' * 4

PROBE_FULL = {
    'key': 'probe.welcome',
    'owner': 'liwan_notify',
    'app': 'probe_alpha',
    'feature_key': PROBE_FEATURE,
    'channels': ('email', 'sms', 'whatsapp'),
    'auto_channels': ('email',),
    'title_ar': 'رسالة ترحيب',
    'title_en': 'Welcome message',
    'description_ar': 'ترسل للعميل عند التسجيل',
    'description_en': 'Sent to the customer on sign-up',
    'variables': (
        {
            'key': 'customer_name',
            'label_ar': 'اسم العميل',
            'label_en': 'Customer name',
            'sample_ar': 'سارة',
            'sample_en': 'Sara',
        },
        {
            'key': 'ref',
            'label_ar': 'المرجع',
            'label_en': 'Reference',
            'sample_ar': 'REF-100',
            'sample_en': 'REF-100',
        },
    ),
    'default_subject_ar': 'مرحباً {{customer_name}}',
    'default_subject_en': 'Welcome {{customer_name}}',
    'default_body_ar': 'أهلاً {{customer_name}}\nمرجعك {{ref}}',
    'default_body_en': 'Hello {{customer_name}}\nReference {{ref}}',
    'default_sms_ar': 'مرحباً {{customer_name}} - {{ref}}',
    'default_sms_en': 'Hi {{customer_name}} - {{ref}}',
}

PROBE_EMAIL_ONLY = {
    'key': 'probe.receipt',
    'owner': 'liwan_notify',
    'app': 'probe_beta',
    'feature_key': SECOND_FEATURE,
    'channels': ('email',),
    'auto_channels': ('email',),
    'title_ar': 'إيصال',
    'title_en': 'Receipt',
    'description_ar': 'إيصال الدفع',
    'description_en': 'Payment receipt',
    'variables': (
        {
            'key': 'amount',
            'label_ar': 'المبلغ',
            'label_en': 'Amount',
            'sample_ar': '150 ريال',
            'sample_en': '150 SAR',
        },
    ),
    'default_subject_ar': 'إيصال {{amount}}',
    'default_subject_en': 'Receipt {{amount}}',
    'default_body_ar': 'تم استلام {{amount}}',
    'default_body_en': 'Received {{amount}}',
}

WIRE_KEYS = {
    'key', 'app', 'owner', 'channels', 'auto_channels', 'title_ar', 'title_en', 'description_ar',
    'description_en', 'is_customized', 'revision', 'updated_at', 'variables', 'values', 'defaults',
    'preview', 'sms_metrics',
}


@tagged('post_install', '-at_install', 'liwan')
class TestMessageTemplateHelpersAndModel(TransactionCase):

    def setUp(self):
        super().setUp()
        register_probe_feature(self, PROBE_FEATURE)
        set_probe_feature(self, PROBE_FEATURE, enabled=True)
        self.registry_model = self.env['liwan.message.template.registry']
        self.patch(type(self.registry_model), '_liwan_message_templates', lambda model: (PROBE_FULL,))

    def test_sms_metrics_gsm7_extension_and_ucs2(self):
        self.assertEqual(sms_metrics(''), {'encoding': 'gsm7', 'chars': 0, 'segments': 0, 'per_segment': 160})
        self.assertEqual(sms_metrics('a' * 160), {'encoding': 'gsm7', 'chars': 160, 'segments': 1, 'per_segment': 160})
        self.assertEqual(sms_metrics('a' * 161), {'encoding': 'gsm7', 'chars': 161, 'segments': 2, 'per_segment': 153})
        self.assertEqual(sms_metrics('a' * 306), {'encoding': 'gsm7', 'chars': 306, 'segments': 2, 'per_segment': 153})
        self.assertEqual(sms_metrics('a' * 307), {'encoding': 'gsm7', 'chars': 307, 'segments': 3, 'per_segment': 153})
        # Each GSM-7 extension character counts as 2 septets.
        self.assertEqual(sms_metrics('€' * 80), {'encoding': 'gsm7', 'chars': 160, 'segments': 1, 'per_segment': 160})
        self.assertEqual(sms_metrics('€' * 81), {'encoding': 'gsm7', 'chars': 162, 'segments': 2, 'per_segment': 153})
        # Arabic switches to UCS-2 (70 / 67).
        self.assertEqual(sms_metrics('م' * 70), {'encoding': 'ucs2', 'chars': 70, 'segments': 1, 'per_segment': 70})
        self.assertEqual(sms_metrics('م' * 71), {'encoding': 'ucs2', 'chars': 71, 'segments': 2, 'per_segment': 67})
        # Surrogate pair emoji takes 2 UTF-16 code units.
        self.assertEqual(sms_metrics('😀'), {'encoding': 'ucs2', 'chars': 2, 'segments': 1, 'per_segment': 70})

    def test_render_text_is_single_pass_and_safe(self):
        self.assertEqual(render_text('Hi {{ customer_name }}, ref {{ref}}', {'customer_name': 'Nora', 'ref': 42}), 'Hi Nora, ref 42')
        self.assertEqual(render_text('Hi {{customer_name}}!', {'customer_name': None}), 'Hi !')
        # Value containing another placeholder or regex backreference is never re-interpolated.
        self.assertEqual(render_text('{{a}}', {'a': '{{b}} \\1', 'b': 'LEAK'}), '{{b}} \\1')

    def test_text_to_safe_html_escapes_html_and_builds_paragraphs(self):
        self.assertEqual(text_to_safe_html(''), Markup(''))
        self.assertEqual(text_to_safe_html('   \n\n  '), Markup(''))
        rendered = text_to_safe_html('Line 1 <script>x</script>\nLine 2 & "q"\n\nPara 2')
        self.assertIsInstance(rendered, Markup)
        self.assertEqual(
            str(rendered),
            '<p>Line 1 &lt;script&gt;x&lt;/script&gt;<br/>Line 2 &amp; &#34;q&#34;</p><p>Para 2</p>',
        )

    def test_registry_validates_descriptors_strictly(self):
        bad_cases = (
            {**PROBE_FULL, 'key': 'BadKey'},
            {**PROBE_FULL, 'key': 'a.b.c'},
            {**PROBE_FULL, 'owner': ''},
            {**PROBE_FULL, 'app': '   '},
            {**PROBE_FULL, 'title_ar': ''},
            {**PROBE_FULL, 'feature_key': 'unregistered.feature'},
            {**PROBE_FULL, 'channels': ()},
            {**PROBE_FULL, 'channels': ('carrier_pigeon',)},
            {**PROBE_FULL, 'auto_channels': ('whatsapp',), 'channels': ('email',)},
            {**PROBE_FULL, 'variables': ({'key': 'BadVar', 'label_ar': 'a', 'label_en': 'a', 'sample_ar': 'a', 'sample_en': 'a'},)},
            {**PROBE_FULL, 'variables': (PROBE_FULL['variables'][0], PROBE_FULL['variables'][0])},
            {**PROBE_FULL, 'default_subject_ar': '', 'default_subject_en': ''},
            {**PROBE_FULL, 'default_subject_ar': 'Hi {{unknown}}'},
            {**PROBE_FULL, 'default_subject_ar': 'Line 1\nLine 2'},
            {**PROBE_FULL, 'default_sms_ar': '', 'default_sms_en': ''},
            {**PROBE_FULL, 'default_whatsapp_template_sid': 'bad'},
        )
        for bad in bad_cases:
            with self.subTest(bad=bad['key']), self.assertRaises(ValidationError):
                self.patch(type(self.registry_model), '_liwan_message_templates', lambda model, item=bad: (item,))
                self.registry_model._liwan_template_map()
        # Duplicate key is also refused.
        with self.assertRaises(ValidationError):
            self.patch(type(self.registry_model), '_liwan_message_templates', lambda model: (PROBE_FULL, PROBE_FULL))
            self.registry_model._liwan_template_map()

    def test_render_email_returns_none_when_uncustomized_and_renders_when_customized(self):
        self.assertIsNone(self.registry_model._liwan_render_email('probe.welcome', {'customer_name': 'Nora'}))
        row = self.env['liwan.message.template'].create({
            'company_id': self.env.company.id,
            'template_key': 'probe.welcome',
            'subject_ar': 'أهلاً {{customer_name}}',
            'subject_en': 'Hello {{customer_name}}',
            'body_ar': 'مرحباً <b>{{customer_name}}</b>\n\nالمرجع {{ref}}',
            'body_en': 'Hi {{customer_name}}',
            'sms_ar': 'نص {{customer_name}}',
            'sms_en': 'SMS {{customer_name}}',
            'revision': 1,
        })
        rendered = self.registry_model._liwan_render_email(
            'probe.welcome', {'customer_name': '<Nora>', 'ref': 'R-9'},
        )
        self.assertEqual(rendered['subject'], 'أهلاً <Nora> / Hello <Nora>')
        self.assertEqual(rendered['subject_ar'], 'أهلاً <Nora>')
        self.assertEqual(rendered['subject_en'], 'Hello <Nora>')
        self.assertEqual(rendered['body_ar_text'], 'مرحباً <b><Nora></b>\n\nالمرجع R-9')
        self.assertEqual(str(rendered['body_ar_html']), '<p>مرحباً &lt;b&gt;&lt;Nora&gt;&lt;/b&gt;</p><p>المرجع R-9</p>')
        self.assertEqual(str(rendered['body_en_html']), '<p>Hi &lt;Nora&gt;</p>')
        # Clearing secondary subject omits the separator.
        row.write({'subject_en': ''})
        single = self.registry_model._liwan_render_email('probe.welcome', {'customer_name': 'Nora', 'ref': 'R-9'})
        self.assertEqual(single['subject'], 'أهلاً Nora')

    def test_render_sms_uses_default_or_custom_row_and_falls_back_when_one_lang_empty(self):
        default_ar = self.registry_model._liwan_render_sms('probe.welcome', {'customer_name': 'سارة', 'ref': 'R-1'}, lang='ar')
        self.assertEqual(default_ar['body'], 'مرحباً سارة - R-1')
        self.assertEqual(default_ar['encoding'], 'ucs2')
        self.assertEqual(default_ar['segments'], 1)
        default_en = self.registry_model._liwan_render_sms('probe.welcome', {'customer_name': 'Sara', 'ref': 'R-1'}, lang='en')
        self.assertEqual(default_en['body'], 'Hi Sara - R-1')
        self.assertEqual(default_en['encoding'], 'gsm7')

        self.env['liwan.message.template'].create({
            'company_id': self.env.company.id,
            'template_key': 'probe.welcome',
            'subject_ar': 'ع',
            'body_ar': 'ن',
            'sms_ar': '',
            'sms_en': 'Custom {{customer_name}}',
            'revision': 1,
        })
        fallback = self.registry_model._liwan_render_sms('probe.welcome', {'customer_name': 'Sara'}, lang='ar')
        self.assertEqual(fallback['body'], 'Custom Sara')

    def test_capabilities_builtin_role_and_acls(self):
        access = self.env['liwan.access.service']
        admin_role = self.env.ref('liwan_core.role_system_admin')
        admin_keys = set(admin_role.permission_ids.mapped('key'))
        self.assertIn(MAIL_TEMPLATES_MANAGE, admin_keys)
        self.assertNotIn(MAIL_DOMAIN_MANAGE, admin_keys)
        self.assertNotIn(MAIL_TEMPLATES_MANAGE, set(self.env.ref('liwan_core.role_employee').permission_ids.mapped('key')))
        self.assertNotIn(MAIL_TEMPLATES_MANAGE, set(self.env.ref('liwan_core.role_vendor_support').permission_ids.mapped('key')))

        for legacy_group in ('liwan_core.group_access_admin', 'liwan_core.group_customer_admin'):
            legacy_user = new_test_user(self.env, login=f'legacy_{legacy_group.split(".")[-1]}', groups=f'base.group_user,{legacy_group}')
            self.assertIn(MAIL_TEMPLATES_MANAGE, access._liwan_legacy_capability_keys(legacy_user))

        # Ordinary user can read templates (for zero-sudo rendering) but never write/create/unlink.
        plain = new_test_user(self.env, login='tpl_plain_reader', groups='liwan_core.group_employee')
        row = self.env['liwan.message.template'].create({
            'company_id': self.env.company.id,
            'template_key': 'probe.welcome',
            'subject_ar': 'ع',
            'body_ar': 'ن',
            'revision': 1,
        })
        rendered = self.registry_model.with_user(plain)._liwan_render_email('probe.welcome', {'customer_name': 'Sara'})
        self.assertEqual(rendered['subject'], 'ع')
        with self.assertRaises(AccessError):
            row.with_user(plain).write({'subject_ar': 'x'})
        with self.assertRaises(AccessError):
            self.env['liwan.message.template'].with_user(plain).create({
                'company_id': self.env.company.id, 'template_key': 'probe.other',
            })
        with self.assertRaises(AccessError):
            row.with_user(plain).unlink()

        # Unique constraint per (company_id, template_key).
        with self.assertRaises(IntegrityError), self.env.cr.savepoint():
            self.env['liwan.message.template'].create({
                'company_id': self.env.company.id, 'template_key': 'probe.welcome',
            })

    def test_validate_values_rejects_bad_inputs(self):
        descriptor = self.registry_model._liwan_template_map()['probe.welcome']
        for payload, field in (
            ({'unknown_key': 'x'}, 'unknown_key'),
            ({'subject_ar': 123}, 'subject_ar'),
            ({'subject_ar': 'a' * (SUBJECT_MAX + 1)}, 'subject_ar'),
            ({'body_ar': 'a' * (BODY_MAX + 1)}, 'body_ar'),
            ({'sms_ar': 'a' * (SMS_MAX + 1)}, 'sms_ar'),
            ({'subject_ar': 'line1\nline2'}, 'subject_ar'),
            ({'subject_en': 'line1\rline2'}, 'subject_en'),
            ({'body_ar': 'Hello {{evil}}'}, 'body_ar'),
            ({'body_en': 'Hello {{bad-var}}'}, 'body_en'),
            ({'sms_ar': 'Hello {{}}'}, 'sms_ar'),
            ({'sms_en': 'Hello {{customer_name'}, 'sms_en'),
            ({'whatsapp_template_sid': 'HXshort'}, 'whatsapp_template_sid'),
            ({'whatsapp_template_sid': f'{VALID_SID}\n'}, 'whatsapp_template_sid'),
            ({'subject_ar': '', 'subject_en': ''}, 'subject_ar'),
            ({'body_ar': '   ', 'body_en': ''}, 'body_ar'),
        ):
            with self.subTest(payload=payload), self.assertRaises(MessageTemplateInputError) as caught:
                self.registry_model._liwan_validate_values(descriptor, payload)
            self.assertEqual(caught.exception.field, field)


@tagged('post_install', '-at_install', 'liwan')
class TestMessageTemplateRoutes(DomainFixture, LiwanApiCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin_user = new_test_user(
            cls.env,
            login='tpl_sys_admin',
            password='tpl_sys_admin_pass_123',
            name='Template Admin',
            email='tpl-admin@acme.example',
            groups='liwan_core.group_employee',
        )
        cls.env['liwan.access.service']._liwan_replace_assignments(cls.admin_user, [{
            'role_id': cls.env.ref('liwan_core.role_system_admin').id,
            'company_id': cls.env.company.id,
        }])
        cls.no_email_user = new_test_user(
            cls.env,
            login='tpl_no_email',
            password='tpl_no_email_pass_123',
            name='No Email Manager',
            email=False,
            groups='liwan_core.group_employee',
        )
        permission = cls.env['liwan.access.permission'].search([('key', '=', MAIL_TEMPLATES_MANAGE)])
        role = cls.env['liwan.access.role'].create({
            'key': 'test_tpl_manager',
            'name_ar': 'مدير القوالب',
            'type': 'custom',
            'permission_ids': [Command.set(permission.ids)],
        })
        cls.env['liwan.access.service']._liwan_replace_assignments(cls.no_email_user, [{
            'role_id': role.id,
            'company_id': cls.env.company.id,
        }])

    def setUp(self):
        super().setUp()
        register_probe_feature(self, PROBE_FEATURE)
        set_probe_feature(self, PROBE_FEATURE, enabled=True)
        register_probe_feature(self, SECOND_FEATURE)
        set_probe_feature(self, SECOND_FEATURE, enabled=True)
        registry = type(self.env['liwan.message.template.registry'])
        self.patch(registry, '_liwan_message_templates', lambda model: (PROBE_FULL, PROBE_EMAIL_ONLY))
        self.env['ir.config_parameter'].sudo().set_param('mail.default.from', PLATFORM_SENDER)
        self.patch(type(self.env['liwan.mail.domain']), '_liwan_provider_configured', lambda model: False)

    def _login_admin(self):
        self.authenticate('tpl_sys_admin', 'tpl_sys_admin_pass_123')

    def test_capability_gate_blocks_plain_employee_and_allows_system_admin(self):
        self.authenticate('api_emp', 'api_emp_pass_123')
        for method, path, body in (
            ('GET', ROUTE, None),
            ('GET', f'{ROUTE}/probe.welcome', None),
            ('PATCH', f'{ROUTE}/probe.welcome', {'revision': 0, 'subject_ar': 'س'}),
            ('POST', f'{ROUTE}/probe.welcome/reset', {'revision': 0}),
            ('POST', f'{ROUTE}/probe.welcome/test', {'channel': 'email'}),
        ):
            with self.subTest(method=method, path=path):
                response = self.api(method, path, body)
                self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'))
        self._login_admin()
        self.assertEqual(self.api('GET', ROUTE).status_code, 200)

    def test_list_filters_by_app_and_feature_entitlement(self):
        self._login_admin()
        both = self.api('GET', ROUTE)
        self.assertEqual(both.status_code, 200, both.text)
        self.assertEqual(both.json()['total'], 2)
        self.assertEqual([item['key'] for item in both.json()['items']], ['probe.welcome', 'probe.receipt'])

        only_alpha = self.api('GET', f'{ROUTE}?app=probe_alpha')
        self.assertEqual(only_alpha.status_code, 200)
        self.assertEqual([item['key'] for item in only_alpha.json()['items']], ['probe.welcome'])

        bad_query = self.api('GET', f'{ROUTE}?unexpected=1')
        self.assertEqual((bad_query.status_code, bad_query.json()['field']), (422, 'unexpected'))

        set_probe_feature(self, SECOND_FEATURE, enabled=False)
        after_disable = self.api('GET', ROUTE)
        self.assertEqual([item['key'] for item in after_disable.json()['items']], ['probe.welcome'])
        self.assertEqual(self.api('GET', f'{ROUTE}/probe.receipt').status_code, 404)
        self.assertEqual(self.api('PATCH', f'{ROUTE}/probe.receipt', {'revision': 0, 'subject_ar': 'x'}).status_code, 404)

        # Retained-read keeps GET open while refusing writes with 403 feature_not_included.
        set_probe_feature(self, SECOND_FEATURE, enabled=False, retained=True)
        self.assertEqual(self.api('GET', f'{ROUTE}/probe.receipt').status_code, 200)
        refused = self.api('PATCH', f'{ROUTE}/probe.receipt', {'revision': 0, 'subject_ar': 'x'})
        self.assertEqual((refused.status_code, refused.json()['code']), (403, 'feature_not_included'))
        self.assertEqual(self.api('GET', f'{ROUTE}/does.not_exist').status_code, 404)

    def test_full_crud_revision_conflict_and_reset_cycle(self):
        self._login_admin()
        initial = self.api('GET', f'{ROUTE}/probe.welcome')
        self.assertEqual(initial.status_code, 200, initial.text)
        body = initial.json()
        self.assertEqual(set(body), WIRE_KEYS)
        self.assertEqual((body['is_customized'], body['revision'], body['updated_at']), (False, 0, None))
        self.assertEqual(body['values'], body['defaults'])
        self.assertEqual(body['preview']['subject_ar'], 'مرحباً سارة')
        self.assertEqual(body['preview']['subject_en'], 'Welcome Sara')
        self.assertEqual(body['sms_metrics']['ar']['encoding'], 'ucs2')
        self.assertEqual(body['sms_metrics']['en']['encoding'], 'gsm7')

        # Customize one field: defaults survive for untouched fields.
        saved = self.api('PATCH', f'{ROUTE}/probe.welcome', {
            'revision': 0,
            'subject_ar': 'أهلاً {{customer_name}}!',
            'whatsapp_template_sid': VALID_SID,
        })
        self.assertEqual(saved.status_code, 200, saved.text)
        data = saved.json()
        self.assertEqual((data['is_customized'], data['revision']), (True, 1))
        self.assertTrue(data['updated_at'])
        self.assertEqual(data['values']['subject_ar'], 'أهلاً {{customer_name}}!')
        self.assertEqual(data['values']['subject_en'], 'Welcome {{customer_name}}')
        self.assertEqual(data['values']['whatsapp_template_sid'], VALID_SID)
        self.assertEqual(data['preview']['subject_ar'], 'أهلاً سارة!')

        # Stale revision is rejected with 409 conflict.
        stale = self.api('PATCH', f'{ROUTE}/probe.welcome', {'revision': 0, 'subject_ar': 'قديم'})
        self.assertEqual((stale.status_code, stale.json()['code']), (409, 'conflict'))

        # Clearing secondary language succeeds; clearing the remaining one fails with 422.
        cleared = self.api('PATCH', f'{ROUTE}/probe.welcome', {
            'revision': 1, 'subject_en': '', 'whatsapp_template_sid': None,
        })
        self.assertEqual(cleared.status_code, 200, cleared.text)
        self.assertEqual((cleared.json()['values']['subject_en'], cleared.json()['values']['whatsapp_template_sid']), ('', None))
        both_empty = self.api('PATCH', f'{ROUTE}/probe.welcome', {'revision': 2, 'subject_ar': ''})
        self.assertEqual((both_empty.status_code, both_empty.json()['code'], both_empty.json()['field']), (422, 'invalid', 'subject_ar'))

        # Reset requires matching revision and restores defaults.
        stale_reset = self.api('POST', f'{ROUTE}/probe.welcome/reset', {'revision': 1})
        self.assertEqual((stale_reset.status_code, stale_reset.json()['code']), (409, 'conflict'))
        reset = self.api('POST', f'{ROUTE}/probe.welcome/reset', {'revision': 2})
        self.assertEqual(reset.status_code, 200, reset.text)
        self.assertEqual((reset.json()['is_customized'], reset.json()['revision'], reset.json()['updated_at']), (False, 0, None))
        self.assertEqual(reset.json()['values'], reset.json()['defaults'])

        # Idempotent reset on uncustomized template with revision 0 succeeds.
        again = self.api('POST', f'{ROUTE}/probe.welcome/reset', {'revision': 0})
        self.assertEqual((again.status_code, again.json()['revision']), (200, 0))

    def test_strict_payload_validation_on_patch_and_reset(self):
        self._login_admin()
        for payload, field in (
            ({'subject_ar': 'س'}, 'revision'),
            ({'revision': True, 'subject_ar': 'س'}, 'revision'),
            ({'revision': -1, 'subject_ar': 'س'}, 'revision'),
            ({'revision': '0', 'subject_ar': 'س'}, 'revision'),
            ({'revision': 0, 'extra': 1}, 'extra'),
            ({'revision': 0, 'body_ar': 'مرحباً {{unknown}}'}, 'body_ar'),
            ({'revision': 0, 'subject_ar': 'a\nb'}, 'subject_ar'),
            ({'revision': 0, 'subject_ar': 'a\rb'}, 'subject_ar'),
            ({'revision': 0, 'subject_en': 'a\u2028b'}, 'subject_en'),
            ({'revision': 0, 'subject_en': 'a\u2029b'}, 'subject_en'),
            ({'revision': 0, 'subject_en': 'a\vb'}, 'subject_en'),
            ({'revision': 0, 'subject_en': 'a\fb'}, 'subject_en'),
            ({'revision': 0, 'subject_en': 'a\x85b'}, 'subject_en'),
            ({'revision': 0, 'whatsapp_template_sid': 'bad'}, 'whatsapp_template_sid'),
        ):
            with self.subTest(payload=payload):
                response = self.api('PATCH', f'{ROUTE}/probe.welcome', payload)
                self.assertEqual((response.status_code, response.json()['code'], response.json()['field']), (422, 'invalid', field))
        extra_reset = self.api('POST', f'{ROUTE}/probe.welcome/reset', {'revision': 0, 'force': True})
        self.assertEqual((extra_reset.status_code, extra_reset.json()['field']), (422, 'force'))

    def test_runtime_line_breaks_in_rendered_subjects_are_sanitized_for_smtp(self):
        company = self.env.company
        self.env['liwan.message.template'].create({
            'company_id': company.id,
            'template_key': 'probe.welcome',
            'subject_ar': 'أهلاً {{customer_name}}',
            'subject_en': 'Welcome {{customer_name}}',
            'body_ar': 'نص {{customer_name}}',
            'body_en': 'Body {{customer_name}}',
            'revision': 1,
        })
        poisoned = 'Board\r\nBcc: evil@example.com\u2028Next\u2029Line\vTab\fForm\x85Nel'
        rendered = self.env['liwan.message.template.registry']._liwan_render_email(
            'probe.welcome', {'customer_name': poisoned, 'ref': 'R-1'}, company=company,
        )
        self.assertIsNotNone(rendered)
        for ch in ('\r', '\n', '\v', '\f', '\x85', '\u2028', '\u2029'):
            self.assertNotIn(ch, rendered['subject'])
            self.assertNotIn(ch, rendered['subject_ar'])
            self.assertNotIn(ch, rendered['subject_en'])
        msg = EmailMessage(policy=SMTP)
        msg['Subject'] = rendered['subject']
        self.assertEqual(msg['Subject'], rendered['subject'])

    def test_concurrent_initial_patch_unique_violation_returns_409_conflict(self):
        self._login_admin()
        with patch.object(
            type(self.env['liwan.message.template']),
            'create',
            side_effect=UniqueViolation('duplicate key value violates unique constraint "liwan_message_template_company_key_unique"'),
        ):
            response = self.api('PATCH', f'{ROUTE}/probe.welcome', {'revision': 0, 'subject_ar': 'أول تعديل'})
        self.assertEqual((response.status_code, response.json()['code']), (409, 'conflict'))

    def test_email_test_send_draft_escaping_and_refusals(self):
        self._login_admin()
        # Open-relay guard: `to` is forbidden for email tests.
        relay = self.api('POST', f'{ROUTE}/probe.welcome/test', {'channel': 'email', 'to': 'victim@example.com'})
        self.assertEqual((relay.status_code, relay.json()['field']), (422, 'to'))

        # Draft renders safely without modifying stored template.
        with patch.object(type(self.env['mail.mail']), 'send_after_commit', autospec=True):
            sent = self.api('POST', f'{ROUTE}/probe.welcome/test', {
                'channel': 'email',
                'draft': {
                    'subject_ar': 'تجربة {{customer_name}}',
                    'body_ar': '<b>مرحباً</b> {{customer_name}}\n\nمرجع {{ref}}',
                },
            })
        self.assertEqual(sent.status_code, 200, sent.text)
        body = sent.json()
        self.assertEqual(set(body), {'channel', 'mail_id', 'state'})
        self.assertEqual(body['channel'], 'email')
        mail = self.env['mail.mail'].sudo().browse(body['mail_id'])
        self.assertEqual((mail.liwan_kind, mail.email_to), ('mail.template.test', 'tpl-admin@acme.example'))
        self.assertEqual(mail.subject, 'تجربة سارة / Welcome Sara')
        self.assertIn('&lt;b&gt;مرحباً&lt;/b&gt; سارة', mail.body_html)
        self.assertNotIn('<b>مرحباً</b>', mail.body_html)
        self.assertIn('<div dir="rtl">', mail.body_html)
        self.assertIn('<div dir="ltr">', mail.body_html)
        self.assertFalse(self.env['liwan.message.template'].search([('template_key', '=', 'probe.welcome')]))

        # Invalid draft placeholder is refused.
        bad_draft = self.api('POST', f'{ROUTE}/probe.welcome/test', {
            'channel': 'email', 'draft': {'body_ar': 'Bad {{nope}}'},
        })
        self.assertEqual((bad_draft.status_code, bad_draft.json()['field']), (422, 'body_ar'))

        # No sender configured -> 422 no_sender.
        self.env['ir.config_parameter'].sudo().set_param('mail.default.from', '')
        with patch.object(config, 'get', lambda *args: None):
            no_sender = self.api('POST', f'{ROUTE}/probe.welcome/test', {'channel': 'email'})
        self.assertEqual((no_sender.status_code, no_sender.json()['code']), (422, 'no_sender'))

        # Unverified tenant domain -> 422 mail_domain_unverified.
        self._install_provider()
        self.patch(type(self.env['liwan.mail.domain']), '_liwan_provider_configured', lambda model: True)
        refused = self.api('POST', f'{ROUTE}/probe.welcome/test', {'channel': 'email'})
        self.assertEqual((refused.status_code, refused.json()['code']), (422, 'mail_domain_unverified'))

        # Caller without an email address -> 422 invalid.
        self.authenticate('tpl_no_email', 'tpl_no_email_pass_123')
        no_email = self.api('POST', f'{ROUTE}/probe.welcome/test', {'channel': 'email'})
        self.assertEqual((no_email.status_code, no_email.json()['field']), (422, 'email'))

    def test_sms_test_validation_and_unavailable_without_bridge(self):
        self._login_admin()
        # Unsupported channel on email-only template -> 422.
        unsupported = self.api('POST', f'{ROUTE}/probe.receipt/test', {'channel': 'sms', 'to': '+966501234567'})
        self.assertEqual((unsupported.status_code, unsupported.json()['field']), (422, 'channel'))
        # Unsupported test channel ('whatsapp') -> 422.
        wa = self.api('POST', f'{ROUTE}/probe.welcome/test', {'channel': 'whatsapp'})
        self.assertEqual((wa.status_code, wa.json()['field']), (422, 'channel'))
        # Missing/too-long phone and invalid sender_id -> 422.
        for payload, field in (
            ({'channel': 'sms'}, 'to'),
            ({'channel': 'sms', 'to': ' '}, 'to'),
            ({'channel': 'sms', 'to': '+1' + '0' * 35}, 'to'),
            ({'channel': 'sms', 'to': '+966501234567', 'sender_id': 0}, 'sender_id'),
            ({'channel': 'sms', 'to': '+966501234567', 'lang': 'fr'}, 'lang'),
            ({'channel': 'sms', 'to': '+966501234567', 'draft': {'sms_ar': '', 'sms_en': ''}}, 'sms_ar'),
        ):
            with self.subTest(payload=payload):
                response = self.api('POST', f'{ROUTE}/probe.welcome/test', payload)
                self.assertEqual((response.status_code, response.json()['code'], response.json()['field']), (422, 'invalid', field))

        # Base implementation without the integrations bridge reports 422 sms_unavailable.
        self.patch(
            type(self.env['liwan.message.template.registry']),
            '_liwan_send_test_sms',
            LiwanMessageTemplateRegistry._liwan_send_test_sms,
        )
        unavailable = self.api('POST', f'{ROUTE}/probe.welcome/test', {'channel': 'sms', 'to': '+966501234567'})
        self.assertEqual((unavailable.status_code, unavailable.json()['code']), (422, 'sms_unavailable'))

    def test_demo_workspace_and_read_only_tenant_gates(self):
        self._login_admin()
        make_demo(self.env, is_demo=True)
        demo = self.api('POST', f'{ROUTE}/probe.welcome/test', {'channel': 'email'})
        self.assertEqual((demo.status_code, demo.json()['code']), (403, 'demo_external_disabled'))
        make_demo(self.env, is_demo=False)

        profile = self.env.ref('liwan_platform.tenant_profile')
        if profile.commercial_mode != 'non_saas':
            profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({
                'valid_until': datetime.now(timezone.utc).date() - timedelta(days=1),
            })
            self.assertEqual(self.api('GET', f'{ROUTE}/probe.welcome').status_code, 200)
            ro = self.api('PATCH', f'{ROUTE}/probe.welcome', {'revision': 0, 'subject_ar': 'س'})
            self.assertEqual((ro.status_code, ro.json()['code']), (403, 'tenant_read_only'))
