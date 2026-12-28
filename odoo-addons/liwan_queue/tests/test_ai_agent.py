# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'liwan')
class TestQueueAiAgent(TransactionCase):

    def test_agent_is_registered_with_no_tool_yet(self):
        agent = self.env['liwan.ai.agent.registry']._liwan_ai_agent_map()['queue']
        self.assertEqual((agent['owner'], agent['feature_key']), ('liwan_queue', 'queue.enabled'))
        tools = self.env['liwan.ai.tool.registry']._liwan_ai_tool_map().values()
        self.assertFalse([tool['name'] for tool in tools if tool['owner'] == 'liwan_queue'])
