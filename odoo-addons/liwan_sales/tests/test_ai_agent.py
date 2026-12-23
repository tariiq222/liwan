# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from odoo.addons.liwan_api.models.ai_tool_registry import DATE_SCHEMA
from odoo.addons.liwan_api.tests.common import AiAgentCase


@tagged('post_install', '-at_install', 'liwan')
class TestSalesAiAgent(AiAgentCase):
    agent_key = 'sales'

    def test_the_agent_and_its_tools_follow_the_capabilities(self):
        self.assert_agent_follows_capabilities()

    def test_sales_report_tools_register_aggregate_routes_and_summaries(self):
        tools = self.env['liwan.ai.tool.registry']._liwan_ai_tool_map()

        summary = tools['sales.get_sales_summary']
        self.assertEqual((summary['kind'], summary['capability']), ('read', 'sales.reports.read'))
        self.assertEqual(summary['feature_key'], 'sales.enabled')
        self.assertEqual(summary['route'], {'method': 'GET', 'path': '/api/v1/sales/reports/summary'})
        self.assertEqual(summary['input_schema']['properties'], {'date_from': DATE_SCHEMA, 'date_to': DATE_SCHEMA})
        self.assertEqual(summary['input_map'], {'query': {'date_from': '$date_from', 'date_to': '$date_to'}})
        self.assertEqual(summary['result_summary'], [
            'currency.name', 'currency.symbol',
            'confirmed.orders', 'confirmed.amount_untaxed', 'confirmed.amount_total',
            'quotations.orders', 'quotations.amount_untaxed', 'quotations.amount_total',
            'cancelled.orders', 'cancelled.amount_untaxed', 'cancelled.amount_total',
        ])

        breakdown = tools['sales.get_sales_breakdown']
        self.assertEqual((breakdown['kind'], breakdown['capability']), ('read', 'sales.reports.read'))
        self.assertEqual(breakdown['feature_key'], 'sales.enabled')
        self.assertEqual(breakdown['route'], {'method': 'GET', 'path': '/api/v1/sales/reports/breakdown'})
        self.assertEqual(breakdown['input_schema'].get('required'), ['by'])
        self.assertEqual(breakdown['input_schema']['properties']['by']['enum'], ['period', 'salesperson', 'customer', 'product'])
        self.assertEqual(breakdown['input_schema']['properties']['period']['enum'], ['day', 'week', 'month'])
        self.assertEqual(
            breakdown['input_map'],
            {'query': {'by': '$by', 'period': '$period', 'date_from': '$date_from', 'date_to': '$date_to', 'limit': '$limit'}},
        )
        self.assertEqual(breakdown['result_summary'], [
            'by', 'period', 'currency.name', 'currency.symbol',
            'items[].label', 'items[].orders', 'items[].quantity',
            'items[].amount_untaxed', 'items[].amount_total', 'total',
        ])

    def test_sales_agent_instructions_forbid_computing_period_differences(self):
        agent = self.env['liwan.ai.agent.registry']._liwan_ai_agent_map()['sales']
        self.assertIn('never compute a difference or percentage', agent['instructions_en'])
        self.assertIn('ولا تحسب فرقًا أو نسبة مئوية', agent['instructions_ar'])
