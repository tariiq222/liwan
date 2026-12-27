# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from odoo.addons.liwan_ai.models.ai_settings import DEFAULT_INPUT_TOKENS_PER_RUN
from odoo.addons.liwan_ai.tests.common import CREATE_CAP, READ_CAP, WRITE_CAP, AiProbe
from odoo.addons.liwan_api.models.ai_tool_registry import SENSITIVE_FIELDS
from odoo.addons.liwan_api.tests.common import LiwanApiCase, set_probe_feature
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT


@tagged('post_install', '-at_install', 'liwan')
class TestAiToolsRoute(AiProbe, LiwanApiCase):

    def setUp(self):
        super().setUp()
        self._install_probe()
        self._grant_ai_use(self.employee)
        self.authenticate('api_emp', 'api_emp_pass_123')

    def _set_limit(self, key, value):
        profile = self.env.ref('liwan_platform.tenant_profile')
        profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({
            'features': {**(profile.features or {}), key: value},
        })

    def test_lists_only_the_tools_the_user_has_capabilities_for(self):
        self.granted = {READ_CAP}
        body = self.api('GET', '/api/v1/ai/tools').json()
        self.assertEqual([item['name'] for item in body['items']], ['probe.list_things'])
        self.assertEqual(body['total'], 1)
        tool = body['items'][0]
        self.assertEqual(tool['kind'], 'read')
        self.assertEqual(tool['route'], {'method': 'GET', 'path': '/api/v1/probe/things'})
        self.assertEqual(tool['input_map'], {'query': {'limit': '$limit', 'filter': 'mine'}})
        self.assertEqual(tool['description'], {'ar': 'يعرض الأشياء', 'en': 'List things'})
        self.assertIsNone(tool['draft_target'])
        self.assertIs(tool['platform'], False)
        self.assertNotIn('capability', tool)
        self.assertNotIn('owner', tool)

    def test_a_tenant_suspended_for_non_payment_reads_the_catalog_but_cannot_start_a_paid_run(self):
        self.granted = {READ_CAP}
        profile = self.env.ref('liwan_platform.tenant_profile')
        profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({'status': 'suspended', 'suspension_reason': 'non_payment'})
        # The catalog is a read (the caller's history and own notes are served from it), and a run starts at its audit row.
        catalog = self.api('GET', '/api/v1/ai/tools')
        self.assertEqual(catalog.status_code, 200, catalog.text)
        self.assertEqual(catalog.json()['total'], 1)
        refused = self.api('POST', '/api/v1/ai/audit', {
            'conversation_id': 'r_paid_01', 'kind': 'message', 'tool_name': None, 'input': None,
            'result': 'ok', 'http_status': None, 'draft': None, 'approved': None, 'expected_billing': 'platform',
        })
        self.assertEqual((refused.status_code, refused.json()['code']), (403, 'tenant_read_only'))
        self.assertEqual(self.api('GET', '/api/v1/ai/tools?mode=help').status_code, 200)
        # The conversation's mode is a read of the caller's own audit row, no model call.
        self.assertEqual(self.api('GET', '/api/v1/ai/conversations/run-1/mode').status_code, 200)

    def test_draft_tool_carries_its_target_and_no_route(self):
        self.granted = {CREATE_CAP}
        body = self.api('GET', '/api/v1/ai/tools').json()
        self.assertEqual([item['name'] for item in body['items']], ['probe.draft_thing'])
        self.assertIsNone(body['items'][0]['route'])
        self.assertEqual(body['items'][0]['draft_target'], '/things/new')

    def test_no_capability_means_an_empty_catalog_not_an_error(self):
        body = self.api('GET', '/api/v1/ai/tools').json()
        self.assertEqual(body, {'items': [], 'total': 0, 'agents': [], 'limits': body['limits'], 'blocked_fields': body['blocked_fields']})

    def test_the_catalog_names_every_blocked_field_for_the_executor(self):
        # The executor strips these at any depth (spec 2026-11-04 §6.12): the platform constant and each agent's own fields.
        blocked = self.api('GET', '/api/v1/ai/tools').json()['blocked_fields']
        self.assertEqual(blocked, sorted(blocked))
        self.assertTrue(set(blocked) >= SENSITIVE_FIELDS)
        self.assertIn('secret_note', blocked)

    def test_limits_block_reports_configured_values(self):
        self.granted = {READ_CAP, WRITE_CAP}
        self._set_limit('ai.tool_calls.per_run', 5)
        body = self.api('GET', '/api/v1/ai/tools').json()
        self.assertEqual(body['limits'], {
            'tool_calls_per_run': 5, 'messages_monthly': None, 'messages_used': 0, 'assist_monthly': None, 'assist_used': 0,
            'policy': {
                'provider_mode': 'platform', 'consent_signed': False, 'read_only': None,
                'output_tokens_per_run': None,
                # The tenant's own ceiling on the input tokens of one request (issue #554); the default applies until set.
                'input_tokens_per_run': DEFAULT_INPUT_TOKENS_PER_RUN,
                # The prepaid balance (spec 2026-11-10 §5.4): this tenant lists no granted total, so it has none.
                'balance_granted': None, 'balance_left': None, 'allowance': None, 'allowance_left': None,
                'allowance_resets_at': None, 'blocked': None, 'blocked_resets_at': None, 'spend_ceiling': None, 'spend_this_month': None,
            },
        })

    def test_tools_whose_feature_is_off_are_hidden(self):
        self.granted = {READ_CAP}
        set_probe_feature(self, enabled=False)
        response = self.api('GET', '/api/v1/ai/tools')
        # The assistant itself stays on (ai.enabled): it answers with no tool rather than refusing.
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['items'], [])

    def test_ai_disabled_answers_feature_not_included(self):
        self.granted = {READ_CAP}
        self._set_limit('ai.knowledge', False)
        self._set_limit('ai.enabled', False)
        profile = self.env.ref('liwan_platform.tenant_profile')
        profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({
            'retained_read_features': [k for k in (profile.retained_read_features or []) if k != 'ai.enabled'],
        })
        response = self.api('GET', '/api/v1/ai/tools')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()['details'], {'reason': 'feature', 'feature': 'ai.enabled'})

    def test_anonymous_is_rejected(self):
        self.logout()
        response = self.api('GET', '/api/v1/ai/tools')
        self.assertIn(response.status_code, (401, 403, 404))
        # auth='user' routes never answer a catalog to a visitor.
        self.assertNotIn(b'probe.list_things', response.content)
