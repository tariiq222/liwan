# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_ai.tests.common import PROBE_TOOLS, AiProbe


@tagged('post_install', '-at_install', 'liwan')
class TestAiToolRegistry(AiProbe, TransactionCase):

    def setUp(self):
        super().setUp()
        self._install_probe()

    def _with(self, **changes):
        base = dict(PROBE_TOOLS[0])
        base.update(changes)
        return (base,)

    def _assert_rejected(self, tools, fragment):
        self.patch(type(self.env['liwan.ai.tool.registry']), '_liwan_ai_tool_definitions', lambda model: tools)
        with self.assertRaises(ValidationError) as caught:
            self.env['liwan.ai.tool.registry']._liwan_ai_tool_map()
        self.assertIn(fragment, str(caught.exception))

    def test_probe_tools_validate_and_keep_registration_order(self):
        tools = self.env['liwan.ai.tool.registry']._liwan_ai_tool_map()
        self.assertEqual(list(tools), ['probe.list_things', 'probe.rename_thing', 'probe.draft_thing'])

    def test_duplicate_name_is_rejected(self):
        self._assert_rejected((PROBE_TOOLS[0], PROBE_TOOLS[0]), 'duplicate tool probe.list_things')

    def test_name_must_start_with_owner_prefix(self):
        # The message names the offending tool by its declared name and the owner it must match.
        self._assert_rejected(self._with(name='other.list_things'), 'tool other.list_things: name prefix must match owner liwan_probe')

    def test_unknown_kind_is_rejected(self):
        self._assert_rejected(self._with(kind='delete'), 'kind')

    def test_read_tool_must_use_get_or_post_with_a_body(self):
        self._assert_rejected(self._with(route={'method': 'PATCH', 'path': '/api/v1/probe/things'}), 'GET, or POST')
        self._assert_rejected(self._with(route={'method': 'POST', 'path': '/api/v1/probe/things'}), 'maps its inputs to the body')
        post = self._with(route={'method': 'POST', 'path': '/api/v1/probe/things'}, input_map={'body': {'limit': '$limit'}})
        self.patch(type(self.env['liwan.ai.tool.registry']), '_liwan_ai_tool_definitions', lambda model: post)
        self.assertIn('probe.list_things', self.env['liwan.ai.tool.registry']._liwan_ai_tool_map())

    def test_service_inputs_are_mapped_but_never_offered(self):
        tool = self._with(input_map={'query': {'limit': '$limit', 'refs': '$refs'}})
        self._assert_rejected(tool, 'unknown input refs')
        tool = self._with(input_map={'query': {'refs': '$refs'}}, service_inputs=['refs'])
        self.patch(type(self.env['liwan.ai.tool.registry']), '_liwan_ai_tool_definitions', lambda model: tool)
        self.assertIn('probe.list_things', self.env['liwan.ai.tool.registry']._liwan_ai_tool_map())
        self._assert_rejected(self._with(service_inputs='refs'), 'service_inputs')

    def test_a_platform_tool_is_a_read_tool_and_a_setting_is_a_boolean_ai_setting(self):
        self._assert_rejected(self._with(platform='yes'), 'platform must be a boolean')
        self._assert_rejected(self._with(kind='write_light', platform=True, preview='_liwan_probe_preview_rename', route={'method': 'POST', 'path': '/api/v1/probe/things'}), 'platform')
        self._assert_rejected(self._with(setting='messages_per_user_monthly'), 'setting must be a boolean field')
        self._assert_rejected(self._with(setting='no_such_field'), 'setting must be a boolean field')
        self._assert_rejected(self._with(setting=['knowledge_enabled']), 'setting must be')

    def test_route_must_be_under_api_v1(self):
        self._assert_rejected(self._with(route={'method': 'GET', 'path': '/web/things'}), '/api/v1/')

    def test_draft_tool_has_target_and_no_route(self):
        draft = dict(PROBE_TOOLS[2])
        draft['route'] = {'method': 'POST', 'path': '/api/v1/probe/things'}
        self._assert_rejected((draft,), 'route')
        draft = dict(PROBE_TOOLS[2])
        draft.pop('draft_target')
        self._assert_rejected((draft,), 'draft_target')

    def test_draft_tool_needs_the_model_its_record_lives_in(self):
        draft = dict(PROBE_TOOLS[2])
        draft.pop('draft_model')
        self._assert_rejected((draft,), 'draft_model')
        self._assert_rejected(({**PROBE_TOOLS[2], 'draft_model': 'no.such.model'},), 'draft_model')
        # Only a draft tool names one.
        self._assert_rejected(self._with(draft_model='res.partner'), 'draft_model')

    def test_a_write_or_draft_tool_declares_a_callable_preview_and_a_read_tool_none(self):
        for tool in (PROBE_TOOLS[1], PROBE_TOOLS[2]):
            without = {key: value for key, value in tool.items() if key != 'preview'}
            self._assert_rejected((without,), 'declares preview')
            self._assert_rejected(({**tool, 'preview': None},), 'declares preview')
            self._assert_rejected(({**tool, 'preview': '_liwan_probe_no_such_method'},), 'declares preview')
            self._assert_rejected(({**tool, 'preview': 7},), 'declares preview')
            # A preview names a private _liwan_ method, never a public one of the model such as ``unlink``.
            self._assert_rejected(({**tool, 'preview': 'unlink'},), 'declares preview')
        self._assert_rejected(self._with(preview='_liwan_probe_preview_rename'), 'a read tool has no preview')

    def test_input_map_may_only_reference_schema_properties(self):
        self._assert_rejected(
            self._with(input_map={'query': {'limit': '$page_size'}}), 'page_size',
        )

    def test_path_placeholders_must_be_mapped(self):
        self._assert_rejected(
            self._with(route={'method': 'GET', 'path': '/api/v1/probe/things/{thing_id}'}), 'thing_id',
        )

    def test_missing_capability_or_descriptions_are_rejected(self):
        self._assert_rejected(self._with(capability=''), 'capability')
        self._assert_rejected(self._with(description_ar=''), 'description_ar')

    def test_result_summary_must_be_a_list_of_paths(self):
        self._assert_rejected(self._with(result_summary='items'), 'result_summary')
        self._assert_rejected(self._with(result_summary=['items[]', 'bad path!']), 'bad path!')
