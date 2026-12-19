# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The Purchasing agent's read tool lists orders through ``GET /api/v1/purchase/orders``; the route is the order service's."""
from odoo.tests import tagged

from odoo.addons.liwan_api.tests.common import AiAgentCase


@tagged('post_install', '-at_install', 'liwan')
class TestPurchaseAiAgent(AiAgentCase):
    agent_key = 'purchase'

    def test_the_agent_and_its_tools_follow_the_capabilities(self):
        self.assert_agent_follows_capabilities()
