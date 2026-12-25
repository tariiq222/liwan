# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_ai.tests.common import AiProbe
from odoo.addons.liwan_api.tests.common import LiwanApiCase
from odoo.addons.liwan_api.tests.support_settings import (
    PASSWORD,
    SupportApprovalAsserts,
    SupportSettingsMixin,
    allow_support_approvals,
)
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

AUTHORIZE = '/api/v1/ai/config/authorize'


def enable_ai(env):
    profile = env.ref('liwan_platform.tenant_profile')
    profile.with_context(**{OPERATOR_CONTEXT: True}).write({'support_access_enabled': True, 'features': {**profile.features, 'ai.enabled': True}})


@tagged('post_install', '-at_install', 'liwan')
class TestAiApprovalSettings(SupportSettingsMixin, LiwanApiCase):
    """What the assistant may send outside, spend and answer each person belong to the customer."""

    settings_path = '/api/v1/ai/settings'
    settings_model = 'liwan.ai.settings'
    manage_capability = 'ai.settings.manage'
    protected_settings = {
        'external_send': 'approve', 'monthly_spend_ceiling': 5000, 'messages_per_user_monthly': 40, 'knowledge_enabled': True,
    }
    open_settings = {'input_tokens_per_run': 50_000}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        enable_ai(cls.env)

    def assert_provider_refused(self, response):
        self.assertEqual((response.status_code, response.json()['code']), (403, 'support_cannot_decide'), response.text)

    def assert_setting_closed(self, name):
        record = self.stored_settings()
        before = record[name]
        value = self.protected_settings[name]
        self.assert_approval_refused(self.save_settings(self.settings_support, {name: value}))
        self.assert_approval_refused_in_orm(lambda: record.with_user(self.settings_support).sudo().write({name: value}))
        self.env.invalidate_all()
        self.assertEqual(record[name], before)

    def test_support_opens_no_contact_with_outside_parties(self):
        self.assert_setting_closed('external_send')

    def test_support_moves_no_spend_ceiling(self):
        self.assert_setting_closed('monthly_spend_ceiling')

    def test_support_moves_no_message_limit_of_a_person(self):
        self.assert_setting_closed('messages_per_user_monthly')

    def test_support_opens_no_search_in_the_records(self):
        self.assert_setting_closed('knowledge_enabled')

    def test_the_provider_answers_its_own_guard_whatever_the_switch_says(self):
        """Its refusal wins over the approval fence and over the switch that opens it: nothing is stored or logged."""
        names = ['provider_mode', *self.protected_settings]
        before = self.stored_values(names)
        for allowed in (False, True):
            allow_support_approvals(self.env, allowed)
            for values in ({'provider_mode': 'tenant_key'}, {'provider_mode': 'tenant_key', **self.protected_settings}):
                with self.subTest(allowed=allowed, settings=sorted(values)):
                    self.assert_provider_refused(self.save_settings(self.settings_support, values))
                    record = self.stored_settings().with_user(self.settings_support).sudo()
                    with self.assertRaises(LiwanAccessRule) as caught:
                        record.write(values)
                    self.assertEqual(caught.exception.code, 'support_cannot_decide')
                    self.assertEqual(self.stored_values(names), before)
            with self.subTest(allowed=allowed, part='key'):
                # The key travels with its provider, model and address.
                self.assert_provider_refused(self.api('POST', AUTHORIZE, {'part': 'key'}))
        self.assertFalse(self.support_entries())

    def test_the_switch_changes_nothing_about_the_open_parts(self):
        for allowed, tokens in ((False, 50_000), (True, 60_000)):
            allow_support_approvals(self.env, allowed)
            with self.subTest(allowed=allowed):
                saved = self.save_settings(self.settings_support, {'provider_mode': 'platform', 'input_tokens_per_run': tokens})
                self.assertEqual((saved.status_code, saved.json()['input_tokens_per_run']), (200, tokens), saved.text)
                self.assertEqual(self.api('POST', AUTHORIZE, {'part': 'retention'}).json(), {'ok': True})
        self.assertFalse(self.support_entries())


@tagged('post_install', '-at_install', 'liwan')
class TestAiAgentApprovalSettings(SupportApprovalAsserts, AiProbe, LiwanApiCase):
    """Whether an agent runs, writes or serves a role, and which tool waits for a confirmation, belong to the customer."""

    def setUp(self):
        super().setUp()
        enable_ai(self.env)
        self._install_probe()
        self.settings_support = new_test_user(self.env, login='agent_support', password=PASSWORD, groups='liwan_core.group_vendor_support')
        self.settings_manager = new_test_user(self.env, login='agent_manager', password=PASSWORD, groups='liwan_core.group_employee')
        self.settings_managers |= self.settings_support
        self._grant_ai_settings(self.settings_manager)
        self.agent = self.env['liwan.ai.agent.setting'].create({'agent_key': 'probe'})
        self.tool = self.env['liwan.ai.tool.setting'].create({'tool_name': 'probe.list_things', 'mode': 'approval'})

    def patch_agent(self, user, values):
        self.authenticate(user.login, PASSWORD)
        return self.api('PATCH', '/api/v1/ai/agents/probe', {**values, 'revision': self.agent.revision})

    def assert_closed(self, record, values, wire):
        name, = values
        before = record[name]
        self.assert_approval_refused(self.patch_agent(self.settings_support, wire))
        self.assert_approval_refused_in_orm(lambda: record.with_user(self.settings_support).sudo().write(values))
        self.env.invalidate_all()
        self.assertEqual(record[name], before)

    def test_support_switches_no_agent_off(self):
        self.assert_closed(self.agent, {'enabled': False}, {'enabled': False})

    def test_support_changes_no_agent_to_read_only(self):
        self.assert_closed(self.agent, {'read_only': True}, {'read_only': True})

    def test_support_limits_no_agent_to_a_role(self):
        role = self.env.ref('liwan_core.role_employee')
        self.assert_closed(self.agent, {'role_ids': [Command.set(role.ids)]}, {'role_ids': role.ids})

    def test_support_changes_no_tool_mode(self):
        self.assert_closed(self.tool, {'mode': 'on'}, {'tools': {'probe.list_things': 'on'}})
        # A tool without a row is on: deleting the stored mode, or storing another one, changes it as well.
        as_support = self.env['liwan.ai.tool.setting'].with_user(self.settings_support).sudo()
        self.assert_approval_refused_in_orm(as_support.browse(self.tool.id).unlink)
        self.assert_approval_refused_in_orm(lambda: as_support.create({'tool_name': 'probe.rename_thing', 'mode': 'off'}))

    def test_support_still_changes_whether_an_agent_remembers(self):
        response = self.patch_agent(self.settings_support, {'memory': False})
        self.assertEqual(response.status_code, 200, response.text)
        self.env.invalidate_all()
        self.assertFalse(self.agent.memory)

    def test_the_customers_manager_is_unaffected(self):
        response = self.patch_agent(self.settings_manager, {'enabled': False, 'tools': {'probe.list_things': 'on'}})
        self.assertEqual(response.status_code, 200, response.text)
        self.env.invalidate_all()
        self.assertEqual((self.agent.enabled, self.tool.mode), (False, 'on'))
