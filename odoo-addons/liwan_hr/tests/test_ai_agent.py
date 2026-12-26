# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import set_hr_feature
from odoo.addons.liwan_api.tests.common import AiAgentCase


@tagged('post_install', '-at_install', 'liwan')
class TestHrAiAgent(AiAgentCase):
    agent_key = 'hr'

    def test_the_agent_and_its_tools_follow_the_capabilities(self):
        self.assert_agent_follows_capabilities()

        response = self.api('GET', '/api/v1/ai/tools')
        self.assertEqual(response.status_code, 200, response.text)
        hr_tools = [
            (tool['name'], tool['route'], tool['result_summary'])
            for tool in response.json()['items']
            if tool['name'].startswith('hr.')
            or (tool['route'] or {}).get('path', '').startswith('/api/v1/hr/')
        ]
        self.assertEqual(hr_tools, [(
            'hr.get_my_profile',
            {'method': 'GET', 'path': '/api/v1/hr/me'},
            ['id', 'name', 'job_title', 'department.name', 'manager.name'],
        )])

    def test_payroll_warning_and_insurance_capabilities_are_sensitive(self):
        registry = self.env['liwan.ai.tool.registry']
        for key in (
            'hr.payroll.read', 'hr.payroll.manage', 'hr.payroll.approve', 'hr.payroll.config', 'hr.payroll.audit.read',
            'hr.payroll.finance.manage', 'hr.warnings.read', 'hr.warnings.manage', 'hr.insurance.read', 'hr.insurance.manage',
        ):
            with self.subTest(key=key):
                self.assertEqual(registry._liwan_ai_blocked_capability([key]), key)
        for key in ('hr.employees.read', 'hr.leave.read', 'hr.leave.request', 'hr.offboarding.read'):
            with self.subTest(key=key):
                self.assertIsNone(registry._liwan_ai_blocked_capability([key]))

    def test_the_agent_directs_to_leave_only_while_the_module_is_held(self):
        registry = self.env['liwan.ai.agent.registry']
        for enabled in (True, False):
            set_hr_feature(self, 'hr.leave', enabled)
            agent = registry._liwan_ai_agent_map()['hr']
            for field, word in (
                ('description_en', 'leave'), ('instructions_en', 'leave'), ('description_ar', 'إجاز'), ('instructions_ar', 'إجاز'),
            ):
                with self.subTest(enabled=enabled, field=field):
                    self.assertEqual(word in agent[field], enabled)
