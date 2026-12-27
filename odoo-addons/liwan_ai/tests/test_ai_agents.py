# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import ValidationError
from odoo.fields import Command
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_ai.tests.common import (
    CREATE_CAP,
    PROBE_AGENT,
    PROBE_TOOLS,
    READ_CAP,
    WRITE_CAP,
    AiProbe,
)
from odoo.addons.liwan_api.models.ai_tool_registry import SENSITIVE_FIELDS
from odoo.addons.liwan_api.tests.common import LiwanApiCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

MESSAGE = {
    'conversation_id': 'r_agents_01', 'kind': 'message', 'tool_name': None, 'input': None,
    'result': 'ok', 'http_status': None, 'draft': None, 'approved': None, 'expected_billing': 'platform',
}
EXTERNAL_TOOL = {
    **PROBE_TOOLS[1],
    'name': 'probe.send_thing',
    'external': True,
    'route': {'method': 'POST', 'path': '/api/v1/probe/things/{thing_id}/send'},
}


@tagged('post_install', '-at_install', 'liwan')
class TestAiAgentRegistry(AiProbe, LiwanApiCase):

    def setUp(self):
        super().setUp()
        self._install_probe()

    def _rejected(self, agents, tools, fragment):
        self.patch(type(self.env['liwan.ai.agent.registry']), '_liwan_ai_agent_definitions', lambda model: agents)
        self.patch(type(self.env['liwan.ai.tool.registry']), '_liwan_ai_tool_definitions', lambda model: tools)
        with self.assertRaises(ValidationError) as caught:
            self.env['liwan.ai.tool.registry']._liwan_ai_tool_map()
        self.assertIn(fragment, str(caught.exception))

    def test_an_agent_key_is_its_application_id(self):
        self._rejected(({**PROBE_AGENT, 'key': 'other'},), (), 'key must match owner')
        self._rejected(({**PROBE_AGENT, 'key': 'core', 'owner': 'liwan_core'},), (), 'application id')
        self._rejected(({**PROBE_AGENT, 'instructions_en': ''},), (), 'instructions_en')
        self._rejected((PROBE_AGENT, PROBE_AGENT), (), 'duplicate agent')
        self._rejected(({**PROBE_AGENT, 'memory': True},), (), 'memory may only be declared False')

    def test_a_second_agent_of_an_application_carries_the_application_prefix(self):
        second = {**PROBE_AGENT, 'key': 'probe_extra'}
        tool = {**PROBE_TOOLS[0], 'name': 'probe_extra.list_things'}
        self.patch(type(self.env['liwan.ai.agent.registry']), '_liwan_ai_agent_definitions', lambda model: (PROBE_AGENT, second))
        self.patch(type(self.env['liwan.ai.tool.registry']), '_liwan_ai_tool_definitions', lambda model: (tool,))
        registry = self.env['liwan.ai.tool.registry']
        self.assertEqual(list(registry._liwan_ai_tool_map()), ['probe_extra.list_things'])
        self.assertEqual(registry._liwan_ai_agent_key(tool), 'probe_extra')
        self._rejected((PROBE_AGENT,), (tool,), 'registers no agent')
        self._rejected((PROBE_AGENT, {**PROBE_AGENT, 'key': 'probes'}), (), 'key must match owner')

    def test_a_tool_cannot_join_the_agent_of_another_addon(self):
        # Addon liwan_probe_x names its tool by its own application id (probe_x), which is also the key of liwan_probe's
        # second agent: the prefix rules pass both, so only the owner comparison keeps the tool out of that agent.
        agent = {**PROBE_AGENT, 'key': 'probe_x'}
        tool = {**PROBE_TOOLS[0], 'name': 'probe_x.list_things', 'owner': 'liwan_probe_x'}
        self._rejected((PROBE_AGENT, agent), (tool,), 'agent probe_x belongs to liwan_probe, not to liwan_probe_x')
        own = {**tool, 'owner': 'liwan_probe'}
        self.patch(type(self.env['liwan.ai.agent.registry']), '_liwan_ai_agent_definitions', lambda model: (PROBE_AGENT, agent))
        self.patch(type(self.env['liwan.ai.tool.registry']), '_liwan_ai_tool_definitions', lambda model: (own,))
        self.assertIn('probe_x.list_things', self.env['liwan.ai.tool.registry']._liwan_ai_tool_map())

    def test_a_tool_without_its_agent_is_refused(self):
        self._rejected((), PROBE_TOOLS, 'registers no agent')

    def test_sensitive_fields_never_reach_a_result_summary(self):
        self._rejected((PROBE_AGENT,), ({**PROBE_TOOLS[0], 'result_summary': ['items[].partner.iban']},), 'sensitive field iban')
        self._rejected((PROBE_AGENT,), ({**PROBE_TOOLS[0], 'result_summary': ['items[].secret_note']},), 'sensitive field secret_note')

    def test_every_outbound_policy_category_is_refused(self):
        # One field per blocked group of the outbound data policy (spec 2026-11-04 §6.12).
        for field in ('medical', 'fingerprint', 'genetic', 'credit_score', 'religion', 'ethnicity', 'parentage',
                      'criminal_record', 'iqama', 'national_id', 'iban', 'salary', 'mobile', 'email'):
            with self.subTest(field=field):
                self._rejected((PROBE_AGENT,), ({**PROBE_TOOLS[0], 'result_summary': [f'items[].{field}']},), f'sensitive field {field}')

    def test_health_belief_document_free_text_and_file_names_are_refused(self):
        for field in ('treatment', 'mental_health', 'political', 'political_view', 'political_affiliation', 'ideology',
                      'passport', 'passport_copy', 'id_card', 'id_document', 'file_content', 'reason', 'comment', 'comments',
                      'note', 'body', 'remarks', 'attachment', 'attachments', 'datas', 'image', 'image_1920', 'avatar',
                      'file', 'raw'):
            with self.subTest(field=field):
                self._rejected((PROBE_AGENT,), ({**PROBE_TOOLS[0], 'result_summary': [f'items[].{field}']},), f'sensitive field {field}')

    def test_a_tool_returning_a_description_loads(self):
        tool = {**PROBE_TOOLS[0], 'result_summary': ['items[].description']}
        self.patch(type(self.env['liwan.ai.tool.registry']), '_liwan_ai_tool_definitions', lambda model: (tool,))
        self.assertEqual(list(self.env['liwan.ai.tool.registry']._liwan_ai_tool_map()), [tool['name']])

    def test_a_tool_behind_a_sensitive_capability_is_refused(self):
        for declared in (READ_CAP, 'probe.things'):
            agent = {**PROBE_AGENT, 'sensitive_capabilities': [declared]}
            with self.subTest(declared=declared):
                self._rejected((agent,), (PROBE_TOOLS[0],), f'capability {READ_CAP} is sensitive')
        agent = {**PROBE_AGENT, 'sensitive_capabilities': ['probe.things']}
        for tool in PROBE_TOOLS:
            with self.subTest(kind=tool['kind']):
                self._rejected((agent,), (tool,), f"capability {tool['capability']} is sensitive")

    def test_a_sensitive_capability_binds_the_tools_of_other_agents(self):
        other = {**PROBE_AGENT, 'key': 'probe_extra', 'sensitive_capabilities': [READ_CAP]}
        self._rejected((PROBE_AGENT, other), (PROBE_TOOLS[0],), f'capability {READ_CAP} is sensitive')

    def test_a_sensitive_capability_declaration_is_capability_keys(self):
        for value in ('probe.things', ['probe'], ['Not A Key']):
            with self.subTest(value=value):
                self._rejected(({**PROBE_AGENT, 'sensitive_capabilities': value},), (), 'sensitive_capabilities')

    def test_an_accounting_credit_amount_is_not_credit_data(self):
        self.assertNotIn('credit', SENSITIVE_FIELDS)
        self.assertNotIn('debit', SENSITIVE_FIELDS)

    def test_an_external_tool_must_wait_for_a_person(self):
        self._rejected((PROBE_AGENT,), ({**PROBE_TOOLS[0], 'external': True},), 'outside party')


@tagged('post_install', '-at_install', 'liwan')
class TestAiAgentSettings(AiProbe, LiwanApiCase):

    def setUp(self):
        super().setUp()
        self._install_probe(tools=(*PROBE_TOOLS, EXTERNAL_TOOL))
        self.granted = {READ_CAP, WRITE_CAP, CREATE_CAP}
        self._grant_ai_use(self.employee)
        self.manager = new_test_user(
            self.env, login='ai_agents_admin', password='ai_agents_admin_pass_123', name='Rana',
            groups='liwan_core.group_employee,liwan_ai.group_cap_ai_use',
        )
        self._grant_ai_settings(self.manager)
        self.manager.write({'group_ids': [Command.link(self.env.ref('liwan_core.group_cap_access_roles_read').id)]})
        access = type(self.env['liwan.access.service'])
        probe_check = access._liwan_has_capability

        def has_capability(model, user, key, record=None, company=None):
            if key == 'access.roles.read':
                return user == self.manager
            return probe_check(model, user, key, record=record, company=company)

        self.patch(access, '_liwan_has_capability', has_capability)

    def _catalog(self):
        self.authenticate('api_emp', 'api_emp_pass_123')
        return self.api('GET', '/api/v1/ai/tools').json()

    def _patch(self, body, key='probe', as_user=('ai_agents_admin', 'ai_agents_admin_pass_123')):
        """Save ``body`` on the current revision unless it names one."""
        self.env.invalidate_all()
        current = self.env['liwan.ai.agent.setting'].search([('agent_key', '=', key)]).revision
        self.authenticate(*as_user)
        return self.api('PATCH', f'/api/v1/ai/agents/{key}', {'revision': current or 0, **body})

    def test_a_save_from_an_older_read_is_refused(self):
        self.assertEqual(self._patch({'tools': {'probe.list_things': 'off'}}).json()['items'][0]['revision'], 1)
        stale = self._patch({'read_only': True, 'tools': {'probe.list_things': 'on'}, 'revision': 0})
        self.assertEqual((stale.status_code, stale.json()['code']), (409, 'conflict'))
        self.assertNotIn('probe.list_things', [item['name'] for item in self._catalog()['items']])
        self.assertEqual(self._patch({'color': 'red', 'revision': 'x'}).json()['field'], 'revision')

    def test_the_catalog_carries_the_agents_and_drops_external_sends_by_default(self):
        body = self._catalog()
        self.assertEqual([item['name'] for item in body['items']], ['probe.list_things', 'probe.rename_thing', 'probe.draft_thing'])
        self.assertEqual([item['requires_approval'] for item in body['items']], [False, True, True])
        self.assertEqual(body['agents'], [{
            'key': 'probe', 'name': {'ar': 'وكيل التجربة', 'en': 'Probe agent'},
            'description': {'ar': 'يجيب عن الأشياء', 'en': 'Answers about things'},
            'instructions': {'ar': 'أجب عن الأشياء فقط.', 'en': 'Answer about things only.'}, 'pages': ['things'], 'memory': True,
        }])
        self.env['liwan.ai.settings']._liwan_current().external_send = 'approve'
        self.assertIn('probe.send_thing', [item['name'] for item in self._catalog()['items']])

    def test_settings_only_narrow_the_catalog(self):
        self.assertEqual(self._patch({'tools': {'probe.list_things': 'approval', 'probe.draft_thing': 'off'}}).status_code, 200)
        body = self._catalog()
        self.assertEqual([item['name'] for item in body['items']], ['probe.list_things', 'probe.rename_thing'])
        self.assertTrue(body['items'][0]['requires_approval'])
        self._patch({'read_only': True})
        self.assertEqual([item['name'] for item in self._catalog()['items']], ['probe.list_things'])
        self._patch({'enabled': False})
        body = self._catalog()
        self.assertEqual((body['items'], body['agents']), ([], []))
        # Turning a tool on never grants a capability the user lacks.
        self._patch({'enabled': True, 'read_only': False, 'tools': {'probe.draft_thing': 'on'}})
        self.granted = {READ_CAP}
        self.assertEqual([item['name'] for item in self._catalog()['items']], ['probe.list_things'])

    def test_an_agent_limited_to_roles_hides_all_its_tools_from_others(self):
        role = self.env['liwan.access.role'].create({'key': 'ai_probe_role', 'name_ar': 'دور', 'company_id': self.env.company.id})
        self.assertEqual(self._patch({'role_ids': [role.id]}, as_user=('api_emp', 'api_emp_pass_123')).status_code, 403)
        response = self._patch({'role_ids': [role.id]})
        self.assertEqual(response.json()['items'][0]['role_ids'], [role.id])
        self.assertEqual(self._catalog()['items'], [])
        # A managed account holds what its roles grant: the employee role for ai.use, and the role the agent asks for.
        Assignment = self.env['liwan.access.assignment']
        for granted in (self.env.ref('liwan_core.role_employee'), role):
            Assignment.create({'user_id': self.employee.id, 'role_id': granted.id, 'company_id': self.env.company.id})
        self.assertEqual(len(self._catalog()['items']), 3)
        # The role cannot be deleted while it limits the agent: that would open the agent to everyone.
        Assignment.search([('role_id', '=', role.id)]).unlink()
        with self.assertRaises(ValidationError):
            role.unlink()

    def test_the_agent_routes_belong_to_the_tenant_manager(self):
        self.authenticate('api_emp', 'api_emp_pass_123')
        self.assertEqual(self.api('GET', '/api/v1/ai/agents').status_code, 403)
        self.assertEqual(self.api('PATCH', '/api/v1/ai/agents/probe', {'enabled': False}).status_code, 403)
        self.assertEqual(self._patch({'enabled': False}, key='nope').status_code, 404)
        for body, field in (
            ({'tools': {'probe.list_things': 'maybe'}}, 'tools.probe.list_things'),
            ({'tools': {'pmo.list_projects': 'off'}}, 'tools.pmo.list_projects'),
            ({'enabled': 'no'}, 'enabled'),
            ({'role_ids': [999999]}, 'role_ids'),
            ({'color': 'red'}, 'color'),
        ):
            response = self._patch(body)
            self.assertEqual((response.status_code, response.json().get('field')), (422, field), body)
        listing = self.api('GET', '/api/v1/ai/agents').json()
        self.assertEqual([item['key'] for item in listing['items']], ['probe'])
        self.assertEqual(listing['items'][0]['tools'][3], {
            'name': 'probe.send_thing', 'kind': 'write_light', 'description': {'ar': 'يعيد تسمية شيء', 'en': 'Rename a thing'},
            'external': True, 'mode': 'on',
        })

    def test_every_change_is_written_to_the_access_audit(self):
        self._patch({'read_only': True})
        entry = self.env['liwan.access.audit'].search([('action', '=', 'ai.agent.update')], limit=1)
        self.assertEqual((entry.before['read_only'], entry.after['read_only'], entry.actor_id), (False, True, self.manager))

    def test_a_tool_audit_names_a_known_agent(self):
        Audit = self.env['liwan.ai.audit'].with_user(self.employee)
        row = {**MESSAGE, 'kind': 'read', 'tool_name': 'probe.list_things', 'result': 'ok', 'expected_billing': None}
        with self.assertRaises(ValidationError):
            Audit.create({**row, 'agent': 'ghost'})
        self.assertEqual(Audit.create({**row, 'agent': 'core'}).agent_key, 'core')
        self.assertEqual(Audit.create({**row, 'agent': 'probe'}).agent_key, 'probe')
        self.authenticate('ai_agents_admin', 'ai_agents_admin_pass_123')
        agents = self.api('GET', '/api/v1/ai/monitoring').json()['agents']
        self.assertEqual(agents['items'], [{'agent': 'core', 'calls': 1}, {'agent': 'probe', 'calls': 1}])

    def test_the_per_user_monthly_cap_narrows_the_package(self):
        self.authenticate('ai_agents_admin', 'ai_agents_admin_pass_123')
        revision = self.api('GET', '/api/v1/ai/settings').json()['revision']
        changed = self.api('PATCH', '/api/v1/ai/settings', {'messages_per_user_monthly': 1, 'revision': revision}).json()
        self.assertEqual(changed['messages_per_user_monthly'], 1)
        Audit = self.env['liwan.ai.audit'].with_user(self.employee)
        Audit.create(MESSAGE)
        with self.assertRaises(LiwanAccessRule) as caught:
            Audit.create(MESSAGE)
        self.assertEqual(caught.exception.details['limit_key'], 'ai.messages.per_user_monthly')
        # Another user keeps their own count.
        self._grant_ai_use(self.manager)
        self.env['liwan.ai.audit'].with_user(self.manager).create(MESSAGE)
