# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from odoo.addons.liwan_api.tests.common import AiAgentCase


@tagged('post_install', '-at_install', 'liwan')
class TestQueueAiAgent(AiAgentCase):
    agent_key = 'queue'

    def test_the_agent_reads_the_board_and_never_the_label(self):
        agent = self.env['liwan.ai.agent.registry']._liwan_ai_agent_map()['queue']
        self.assertEqual((agent['owner'], agent['feature_key']), ('liwan_queue', 'queue.enabled'))
        self.assertEqual(agent['sensitive_fields'], ['display_label'])
        [tool] = [tool for tool in self.env['liwan.ai.tool.registry']._liwan_ai_tool_map().values() if tool['owner'] == 'liwan_queue']
        self.assertEqual((tool['name'], tool['kind'], tool['capability']), ('queue.board', 'read', 'queue.board.read'))
        self.assertEqual(tool['route'], {'method': 'GET', 'path': '/api/v1/queue/board'})

    def test_the_agent_and_its_tool_follow_the_capability(self):
        self.assert_agent_follows_capabilities()
