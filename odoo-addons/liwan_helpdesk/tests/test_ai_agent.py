# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The Support agent and its read tools are declared in the registries liwan_api owns."""
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'liwan')
class HelpdeskAiAgentTest(TransactionCase):

    def test_the_agent_is_registered_with_its_owner_and_page(self):
        agents = self.env['liwan.ai.agent.registry']._liwan_ai_agent_definitions()
        agent = next(item for item in agents if item['key'] == 'helpdesk')
        self.assertEqual(agent['owner'], 'liwan_helpdesk')
        self.assertEqual(agent['feature_key'], 'helpdesk.enabled')
        self.assertIn('helpdesk', agent['pages'])
        self.assertTrue(agent['name_ar'] and agent['name_en'])

    def test_every_tool_reads_a_route_with_its_own_capability(self):
        tools = {
            name: item
            for name, item in self.env['liwan.ai.tool.registry']._liwan_ai_tool_map().items()
            if item['owner'] == 'liwan_helpdesk'
        }
        expected_capabilities = {
            'helpdesk.list_tickets': 'helpdesk.tickets.read',
            'helpdesk.list_open_tickets': 'helpdesk.tickets.read',
            'helpdesk.get_ticket_counts': 'helpdesk.tickets.read',
            'helpdesk.get_report': 'helpdesk.reports.read',
        }
        expected_features = {
            'helpdesk.list_tickets': 'helpdesk.enabled',
            'helpdesk.list_open_tickets': 'helpdesk.enabled',
            'helpdesk.get_ticket_counts': 'helpdesk.enabled',
            'helpdesk.get_report': 'helpdesk.reports',
        }
        self.assertEqual(set(tools), set(expected_capabilities))
        capabilities = set(self.env['liwan.access.service']._liwan_capability_map())
        features = self.env['liwan.feature.registry']._liwan_feature_map()
        routing = {
            (rule.rule, method)
            for rule in self.env['ir.http'].routing_map().iter_rules()
            for method in (rule.methods or ())
        }
        for name, tool in tools.items():
            self.assertEqual(tool['kind'], 'read', name)
            self.assertEqual(tool['capability'], expected_capabilities[name], name)
            self.assertIn(tool['capability'], capabilities, name)
            self.assertEqual(tool['feature_key'], expected_features[name], name)
            self.assertIn(tool['feature_key'], features, name)
            self.assertEqual(tool['route']['method'], 'GET', name)
            self.assertTrue(tool['route']['path'].startswith('/api/v1/helpdesk/'), name)
            self.assertIn((tool['route']['path'], 'GET'), routing, name)
            self.assertTrue(tool['result_summary'], name)

    def test_the_assignee_options_are_the_ones_the_ticket_api_accepts(self):
        tools = {item['name']: item for item in self.env['liwan.ai.tool.registry']._liwan_ai_tool_definitions()
                 if item['owner'] == 'liwan_helpdesk'}
        schema = tools['helpdesk.list_tickets']['input_schema']['properties']['assignee']
        self.assertEqual(schema['enum'], ['me', 'none'])

    def test_ticket_counts_tool_reads_the_summary_route_with_no_inputs(self):
        tool = self.env['liwan.ai.tool.registry']._liwan_ai_tool_map()['helpdesk.get_ticket_counts']
        self.assertEqual(tool['capability'], 'helpdesk.tickets.read')
        self.assertEqual(tool['feature_key'], 'helpdesk.enabled')
        self.assertEqual(tool['route'], {'method': 'GET', 'path': '/api/v1/helpdesk/summary'})
        self.assertEqual(tool['input_schema']['properties'], {})
        self.assertEqual(tool['input_map'], {})
        self.assertEqual(tool['result_summary'], ['open', 'unassigned', 'mine', 'overdue'])

    def test_report_tool_uses_reports_subfeature_period_enum_and_kpi_fields(self):
        tool = self.env['liwan.ai.tool.registry']._liwan_ai_tool_map()['helpdesk.get_report']
        features = self.env['liwan.feature.registry']._liwan_feature_map()
        self.assertEqual(tool['capability'], 'helpdesk.reports.read')
        self.assertEqual(tool['feature_key'], 'helpdesk.reports')
        self.assertIn(tool['feature_key'], features)
        self.assertEqual(tool['route'], {'method': 'GET', 'path': '/api/v1/helpdesk/reports'})
        self.assertEqual(tool['input_schema']['properties']['period'], {'type': 'string', 'enum': ['7', '30', '90', '365']})
        self.assertEqual(tool['input_map'], {'query': {'period': '$period'}})
        report = self.env['liwan.helpdesk.reports']._liwan_report(30)
        expected_summary = [
            'period', 'total', 'open', 'closed',
            *(f'kpis.{key}' for key in report['kpis']),
            'agents[].name', 'agents[].open', 'agents[].closed', 'agents[].overdue',
        ]
        self.assertEqual(tool['result_summary'], expected_summary)
