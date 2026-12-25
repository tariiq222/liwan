# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A demo workspace runs the platform assistant within its caps and nothing that reaches past it."""
from datetime import timedelta

from odoo import fields
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_ai.models import consent_text
from odoo.addons.liwan_ai.tests.common import AiProbe
from odoo.addons.liwan_api.tests.common import LiwanApiCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

SIGNATURE = {'text_version': consent_text.CONSENT_VERSION, 'text_hash': consent_text.CONSENT_TEXT_HASH}
REFUSED = ({'provider_mode': 'tenant_key'}, {'external_send': 'approve'}, {'knowledge_enabled': True})
ALLOWED = (
    {'messages_per_user_monthly': 3}, {'input_tokens_per_run': 5000}, {'provider_mode': 'platform'},
    {'external_send': 'draft_only'}, {'knowledge_enabled': False},
)


def message(conversation_id):
    return {
        'conversation_id': conversation_id, 'kind': 'message', 'tool_name': None, 'input': None, 'result': 'ok',
        'http_status': None, 'draft': None, 'approved': None, 'expected_billing': 'platform',
    }


@tagged('post_install', '-at_install', 'liwan')
class TestDemoAssistant(AiProbe, LiwanApiCase):

    def setUp(self):
        super().setUp()
        self._install_probe()
        self._grant_ai_use(self.employee)
        self.manager = new_test_user(
            self.env, login='ai_demo_admin', password='ai_demo_admin_pass_123', name='Huda',
            groups='liwan_core.group_employee,liwan_ai.group_cap_ai_use',
        )
        self._grant_ai_settings(self.manager)
        self.tenant_profile = self.env.ref('liwan_platform.tenant_profile')
        self.env.cr.execute(
            "UPDATE liwan_tenant_profile SET commercial_mode='saas', entitlement_source='control_plane', valid_until=NULL"
            ' WHERE id=%s', [self.tenant_profile.id],
        )
        self.tenant_profile.invalidate_recordset()

    def _operator(self):
        return self.tenant_profile.sudo().with_context(**{OPERATOR_CONTEXT: True})

    def _make_demo(self, expires_in=timedelta(hours=24)):
        self._operator().write({'is_demo': True, 'demo_expires_at': fields.Datetime.now() + expires_in})
        self.env.flush_all()

    def _patch_settings(self, values):
        revision = self.env['liwan.ai.settings']._liwan_current().revision
        return self.api('PATCH', '/api/v1/ai/settings', {**values, 'revision': revision})

    def test_an_active_demo_runs_the_assistant_and_stops_at_its_cap(self):
        self._operator().write({'features': {**(self.tenant_profile.features or {}), 'ai.messages.monthly': 1}})
        self._make_demo()
        self.assertFalse(self.env['liwan.entitlement.service']._liwan_may_act_outward())
        self.assertIsNone(self.env['liwan.ai.audit'].with_user(self.employee)._liwan_ai_read_only())
        self.authenticate('api_emp', 'api_emp_pass_123')
        admitted = self.api('POST', '/api/v1/ai/audit', message('r_demo_first'))
        self.assertEqual(admitted.status_code, 200, admitted.text)
        refused = self.api('POST', '/api/v1/ai/audit', message('r_demo_second'))
        self.assertEqual(refused.status_code, 403, refused.text)
        self.assertEqual(refused.json()['details'], {'reason': 'limit', 'limit_key': 'ai.messages.monthly'})

    def test_a_demo_refuses_its_own_key_outside_contact_and_knowledge(self):
        self._make_demo()
        self.authenticate('ai_demo_admin', 'ai_demo_admin_pass_123')
        settings = self.env['liwan.ai.settings']._liwan_current()
        before = (settings.provider_mode, settings.external_send, settings.knowledge_enabled, settings.revision)
        for values in REFUSED:
            with self.subTest(values=values):
                refused = self._patch_settings(values)
                self.assertEqual((refused.status_code, refused.json()['code']), (403, 'demo_external_disabled'), refused.text)
        authorize = self.api('POST', '/api/v1/ai/config/authorize', {'part': 'key'})
        self.assertEqual((authorize.status_code, authorize.json()['code']), (403, 'demo_external_disabled'), authorize.text)
        settings.invalidate_recordset()
        self.assertEqual((settings.provider_mode, settings.external_send, settings.knowledge_enabled, settings.revision), before)

    def test_a_demo_keeps_its_other_settings_and_its_consent(self):
        self._make_demo()
        self.authenticate('ai_demo_admin', 'ai_demo_admin_pass_123')
        for values in ALLOWED:
            with self.subTest(values=values):
                changed = self._patch_settings(values)
                self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual(self.api('POST', '/api/v1/ai/consent', SIGNATURE).status_code, 200)
        self.assertEqual(self.api('POST', '/api/v1/ai/consent/revoke').status_code, 200)

    def test_a_paid_tenant_takes_every_value_and_may_change_the_ai_configuration(self):
        self.authenticate('ai_demo_admin', 'ai_demo_admin_pass_123')
        for values in REFUSED:
            with self.subTest(values=values):
                changed = self._patch_settings(values)
                self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual(self.api('POST', '/api/v1/ai/config/authorize', {'part': 'key'}).status_code, 200)

    def _allow_knowledge(self):
        self._operator().write({'features': {**(self.tenant_profile.features or {}), 'ai.knowledge': True}})

    def _apply(self, key, value, expected):
        return self.api('POST', f'/api/v1/ai/setup/settings/{key}', {'value': value, 'expected': expected})

    def _offered(self):
        return {item['key'] for item in self.api('GET', '/api/v1/ai/setup/settings').json()['items']}

    def test_the_setup_agent_is_neither_offered_nor_allowed_what_a_demo_refuses(self):
        self._allow_knowledge()
        self._make_demo()
        self.authenticate('ai_demo_admin', 'ai_demo_admin_pass_123')
        offered = self._offered()
        self.assertIn('ai.messages_per_user_monthly', offered)
        self.assertFalse(offered & {'ai.external_send', 'ai.knowledge_enabled', 'ai.provider_mode'})
        for key, value, expected in (('ai.external_send', 'approve', 'draft_only'), ('ai.knowledge_enabled', True, False)):
            with self.subTest(key=key):
                refused = self._apply(key, value, expected)
                self.assertEqual((refused.status_code, refused.json()['code']), (403, 'demo_external_disabled'), refused.text)
        # The provider mode is no declared setting, so this route cannot write it at all.
        self.assertEqual(self._apply('ai.provider_mode', 'tenant_key', 'platform').status_code, 404)
        settings = self.env['liwan.ai.settings']._liwan_current()
        self.assertEqual((settings.provider_mode, settings.external_send, settings.knowledge_enabled), ('platform', 'draft_only', False))
        applied = self._apply('ai.messages_per_user_monthly', 3, 0)
        self.assertEqual(applied.status_code, 200, applied.text)

    def test_the_setup_agent_of_a_paid_tenant_applies_the_same_settings(self):
        self._allow_knowledge()
        self.authenticate('ai_demo_admin', 'ai_demo_admin_pass_123')
        self.assertLessEqual({'ai.external_send', 'ai.knowledge_enabled'}, self._offered())
        for key, value, expected in (('ai.external_send', 'approve', 'draft_only'), ('ai.knowledge_enabled', True, False)):
            with self.subTest(key=key):
                applied = self._apply(key, value, expected)
                self.assertEqual(applied.status_code, 200, applied.text)

    def test_an_expired_demo_stays_read_only(self):
        self._make_demo(timedelta(seconds=-1))
        audit = self.env['liwan.ai.audit'].with_user(self.employee)
        self.assertEqual(audit._liwan_ai_read_only(), 'tenant_read_only')
        with self.assertRaises(LiwanAccessRule) as refusal:
            audit.create(message('r_demo_expired'))
        self.assertEqual(refusal.exception.code, 'demo_expired')
        self.assertFalse(self.env['liwan.ai.audit'].search([]))
