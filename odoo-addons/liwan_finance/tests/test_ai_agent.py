# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from odoo.addons.liwan_api.tests.common import AiAgentCase
from odoo.addons.liwan_finance.models.statement_report import AGED_BUCKET_NAMES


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

    def test_receivables_aging_tool_exposes_buckets_without_partner_rows(self):
        tool = self.env['liwan.ai.tool.registry']._liwan_ai_tool_map()['finance.get_receivables_aging']
        self.assertEqual((tool['kind'], tool['capability']), ('read', 'finance.statements.read'))
        self.assertEqual(tool['feature_key'], 'finance.enabled')
        self.assertEqual(tool['route'], {'method': 'GET', 'path': '/api/v1/finance/reports/aged-partner-balance'})
        self.assertEqual(tool['input_schema'].get('required'), ['date_to'])
        self.assertEqual(tool['input_schema']['properties']['kind']['enum'], ['receivable', 'payable'])
        self.assertEqual(tool['input_map'], {'query': {'date_to': '$date_to', 'kind': '$kind'}})
        self.assertEqual(tool['result_summary'], [
            'date_to', 'kind', 'currency',
            *(f'totals.{bucket}' for bucket in AGED_BUCKET_NAMES), 'totals.total',
            'accounts[].account.code', 'accounts[].account.name',
            *(f'accounts[].{bucket}' for bucket in AGED_BUCKET_NAMES), 'accounts[].total',
        ])
        self.assertFalse(any('partner' in path for path in tool['result_summary']))

    def test_invoice_counts_tool_registers_summary_route(self):
        tool = self.env['liwan.ai.tool.registry']._liwan_ai_tool_map()['finance.get_invoice_counts']
        self.assertEqual((tool['kind'], tool['capability']), ('read', 'finance.invoices.read'))
        self.assertEqual(tool['feature_key'], 'finance.enabled')
        self.assertEqual(tool['route'], {'method': 'GET', 'path': '/api/v1/finance/invoices/summary'})
        self.assertEqual(set(tool['input_schema']['properties']), {'move_type', 'date_from', 'date_to'})
        self.assertEqual(
            tool['input_map'],
            {'query': {'move_type': '$move_type', 'date_from': '$date_from', 'date_to': '$date_to'}},
        )
        self.assertEqual(tool['result_summary'], ['total', 'draft', 'posted', 'cancel'])

    def test_finance_agent_instructions_forbid_computing_period_differences(self):
        agent = self.env['liwan.ai.agent.registry']._liwan_ai_agent_map()['finance']
        self.assertIn('never compute a difference or percentage', agent['instructions_en'])
        self.assertIn('ولا تحسب فرقًا أو نسبة مئوية', agent['instructions_ar'])
