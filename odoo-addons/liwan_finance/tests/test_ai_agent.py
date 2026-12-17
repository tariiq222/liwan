# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from odoo.addons.liwan_api.tests.common import AiAgentCase


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceAiAgent(AiAgentCase):
    agent_key = 'finance'

    def test_the_agent_and_its_tools_follow_the_capabilities(self):
        self.assert_agent_follows_capabilities()

    def test_the_settings_tool_reports_the_bank_auto_match_scope(self):
        tools = {tool['name']: tool for tool in self.env['liwan.ai.tool.registry']._liwan_ai_tool_definitions()}
        settings = tools['finance.get_settings']
        self.assertIn('auto_match_scope', settings['result_summary'])
        self.assertIn('bank auto-match scope', settings['description_en'])

    def test_cheque_tool_exposes_status_not_bank_details(self):
        tool = self.env['liwan.ai.tool.registry']._liwan_ai_tool_map()['finance.list_cheques']
        self.assertEqual((tool['kind'], tool['capability']), ('read', 'finance.payments.read'))
        self.assertEqual(tool['route'], {'method': 'GET', 'path': '/api/v1/finance/cheques'})
        self.assertIn('items[].cheque_status', tool['result_summary'])
        self.assertNotIn('items[].cheque_bank_name', tool['result_summary'])
