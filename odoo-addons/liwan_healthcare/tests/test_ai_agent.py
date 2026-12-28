# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_api.models.ai_tool_registry import read_tool

OWNER = 'liwan_healthcare'
FEATURE = 'healthcare.enabled'
ROUTE_PREFIX = '/api/v1/healthcare'


@tagged('post_install', '-at_install', 'liwan')
class TestHealthcareAiGuard(TransactionCase):
    """No health data reaches a model provider: the agent has no tool, and none can be registered."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.agents = cls.env['liwan.ai.agent.registry']
        cls.tools = cls.env['liwan.ai.tool.registry']
        cls.knowledge = cls.env['liwan.ai.knowledge.registry']
        # Every capability under the application's prefix, whichever addon registered it.
        cls.capabilities = sorted(
            key for key in cls.env['liwan.access.service']._liwan_capability_map() if key.startswith('healthcare.')
        )

    def test_the_agent_is_registered_with_no_tool_and_no_knowledge_source(self):
        self.assertEqual(self.agents._liwan_ai_agent_map()['healthcare']['owner'], OWNER)
        for tool in self.tools._liwan_ai_tool_map().values():
            self.assertNotEqual(tool['owner'], OWNER, tool['name'])
            self.assertFalse(((tool.get('route') or {}).get('path') or '').startswith(ROUTE_PREFIX), tool['name'])
        for model, source in self.knowledge._liwan_ai_knowledge_map().items():
            self.assertNotEqual(source['owner'], OWNER, model)
            self.assertFalse(model.startswith('liwan.healthcare.'), model)

    def test_a_tool_behind_any_healthcare_capability_is_refused(self):
        self.assertTrue(self.capabilities)
        definitions = type(self.tools)._liwan_ai_tool_definitions
        for capability in self.capabilities:
            tool = read_tool(
                OWNER, FEATURE, 'healthcare.list_probe', capability, ('اختبار', 'Probe'), f'{ROUTE_PREFIX}/probe', {}, {}, ['total'],
            )
            with self.subTest(capability):
                self.patch(type(self.tools), '_liwan_ai_tool_definitions', lambda model, tool=tool: (*definitions(model), tool))
                with self.assertRaisesRegex(ValidationError, f'capability {capability} is sensitive'):
                    self.tools._liwan_ai_tool_map()

    def test_a_knowledge_source_behind_any_healthcare_capability_is_refused(self):
        self.assertTrue(self.capabilities)
        for capability in self.capabilities:
            source = {
                'model': 'res.partner', 'owner': OWNER, 'feature_key': FEATURE, 'title_field': 'name', 'fields': ['function'],
                'label_ar': 'اختبار', 'label_en': 'Probe', 'indexer_capabilities': [capability],
            }
            with self.subTest(capability):
                self.patch(type(self.knowledge), '_liwan_ai_knowledge_sources', lambda model, source=source: [source])
                with self.assertRaisesRegex(ValidationError, f'capability {capability} is sensitive'):
                    self.knowledge._liwan_ai_knowledge_map()

    def test_the_agent_blocks_no_field_name_of_another_application(self):
        agents = self.agents._liwan_ai_agent_definitions()
        agent = next(item for item in agents if item['key'] == 'healthcare')
        self.assertNotIn('sensitive_fields', agent)
        blocked = set(self.tools._liwan_ai_blocked_fields())
        others = tuple(item for item in agents if item['key'] != 'healthcare')
        self.patch(type(self.agents), '_liwan_ai_agent_definitions', lambda model: others)
        added = blocked - set(self.tools._liwan_ai_blocked_fields())
        # Blocked names apply to every application: a project risk score must stay readable by its own tool.
        for name in ('score', 'risk', 'alias', 'assessment', 'recipient_name'):
            self.assertNotIn(name, added)
        self.assertEqual(added, set())
