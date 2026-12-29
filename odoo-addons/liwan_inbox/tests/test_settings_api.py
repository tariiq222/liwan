# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import LiwanInboxCase
from odoo.addons.liwan_api.tests.common import cover_isolation_routes, set_probe_feature
from odoo.addons.liwan_inbox import hooks
from odoo.addons.liwan_inbox.models.constants import AUTOMATION_FEATURE
from odoo.addons.liwan_inbox.models.presets import PRESETS

cover_isolation_routes(('/api/v1/settings/inbox/presets/<string:key>',), source='liwan_inbox/tests/test_settings_api.py')


@tagged('post_install', '-at_install', 'liwan')
class TestSettingsApi(LiwanInboxCase):

    def test_settings_read_and_patch(self):
        self.login(self.manager)
        body = self.get('/api/v1/settings/inbox').json()
        self.assertEqual(set(body), {
            'visibility_policy', 'auto_close_hours', 'retention_months', 'assignment_policy', 'first_response_alert_minutes',
            'report_retention_months', 'agent_shifts_enabled', 'unavailable_release',
        })
        self.assertEqual(body, {
            'visibility_policy': 'department', 'auto_close_hours': 72, 'retention_months': 24,
            'assignment_policy': 'manual', 'first_response_alert_minutes': 0, 'report_retention_months': 36,
            'agent_shifts_enabled': False, 'unavailable_release': 'keep',
        })
        patched = self.api('PATCH', '/api/v1/settings/inbox', {'visibility_policy': 'all', 'auto_close_hours': 0})
        self.assertEqual((patched.status_code, patched.json()['visibility_policy'], patched.json()['auto_close_hours']), (200, 'all', 0))
        both = self.api('PATCH', '/api/v1/settings/inbox', {'assignment_policy': 'least_open', 'first_response_alert_minutes': 15})
        self.assertEqual((both.json()['assignment_policy'], both.json()['first_response_alert_minutes']), ('least_open', 15))
        for bad in (
            {'visibility_policy': 'nobody'}, {'auto_close_hours': 721}, {'retention_months': 0}, {'retention_months': True}, {'x': 1}, {},
            {'assignment_policy': 'random'}, {'first_response_alert_minutes': 1441}, {'first_response_alert_minutes': -1},
            {'first_response_alert_minutes': True}, {'report_retention_months': 11}, {'report_retention_months': 121},
            {'report_retention_months': True}, {'agent_shifts_enabled': 1}, {'agent_shifts_enabled': 'yes'},
            {'unavailable_release': 'drop'},
        ):
            self.assertError(self.api('PATCH', '/api/v1/settings/inbox', bad), 422, 'invalid')
        written = self.api('PATCH', '/api/v1/settings/inbox', {'report_retention_months': 48})
        self.assertEqual((written.status_code, written.json()['report_retention_months']), (200, 48))
        agents = self.api('PATCH', '/api/v1/settings/inbox', {'agent_shifts_enabled': True, 'unavailable_release': 'release'})
        self.assertEqual((agents.json()['agent_shifts_enabled'], agents.json()['unavailable_release']), (True, 'release'))
        self.assertEqual(self.get('/api/v1/settings/inbox').json()['unavailable_release'], 'release')

    def test_the_first_response_alert_needs_the_automation_feature(self):
        self.login(self.manager)
        url = '/api/v1/settings/inbox'
        set_probe_feature(self, key=AUTOMATION_FEATURE, enabled=False)
        refused = self.api('PATCH', url, {'first_response_alert_minutes': 30})
        self.assertError(refused, 403, 'feature_not_included')
        self.assertEqual(refused.json()['details']['feature'], AUTOMATION_FEATURE)
        self.assertEqual(self.get(url).json()['first_response_alert_minutes'], 0)
        # The other settings, those of the team module included, and the alert sent back unchanged still save.
        other = self.api('PATCH', url, {'auto_close_hours': 48, 'assignment_policy': 'round_robin', 'first_response_alert_minutes': 0})
        self.assertEqual((other.status_code, other.json()['auto_close_hours'], other.json()['assignment_policy']), (200, 48, 'round_robin'))
        set_probe_feature(self, key=AUTOMATION_FEATURE, enabled=True)
        saved = self.api('PATCH', url, {'first_response_alert_minutes': 30})
        self.assertEqual((saved.status_code, saved.json()['first_response_alert_minutes']), (200, 30))
        # A plan that lost the feature can still switch the alert off, and nothing else.
        set_probe_feature(self, key=AUTOMATION_FEATURE, enabled=False)
        self.assertError(self.api('PATCH', url, {'first_response_alert_minutes': 45}), 403, 'feature_not_included')
        off = self.api('PATCH', url, {'first_response_alert_minutes': 0})
        self.assertEqual((off.status_code, off.json()['first_response_alert_minutes']), (200, 0))

    def test_settings_need_the_settings_capability(self):
        for user in (self.agent, self.supervisor, self.outsider):
            self.login(user)
            self.assertError(self.get('/api/v1/settings/inbox'), 403, 'forbidden')
            self.assertError(self.api('PATCH', '/api/v1/settings/inbox', {'auto_close_hours': 1}), 403, 'forbidden')
            self.assertError(self.api('POST', '/api/v1/settings/inbox/presets/clinic'), 403, 'forbidden')

    def test_a_preset_applied_before_does_not_bring_back_renamed_items(self):
        self.login(self.manager)
        self.assertEqual(self.api('POST', '/api/v1/settings/inbox/presets/clinic').status_code, 200)
        department = self.env['liwan.inbox.department'].search([('name', 'in', PRESETS['clinic']['departments'])], limit=1)
        original = department.name
        department.name = 'Renamed department'
        self.assertEqual(self.api('POST', '/api/v1/settings/inbox/presets/clinic').status_code, 200)
        self.assertFalse(self.env['liwan.inbox.department'].search([('name', '=', original)]))
        self.assertEqual(self.env['liwan.inbox.settings']._get_for_company().applied_preset_ids.mapped('key'), ['clinic'])
        self.assertEqual(self.api('POST', '/api/v1/settings/inbox/presets/store').status_code, 200)
        self.assertEqual(self.env['liwan.inbox.settings']._get_for_company().applied_preset_ids.mapped('key'), ['clinic', 'store'])

    def test_presets_are_idempotent(self):
        self.login(self.manager)
        counts = []
        for _ in range(2):
            result = self.api('POST', '/api/v1/settings/inbox/presets/public_service')
            self.assertEqual(result.status_code, 200, result.text)
            counts.append(tuple(self.env[model].search_count([]) for model in (
                'liwan.inbox.department', 'liwan.inbox.tag', 'liwan.inbox.canned.reply')))
        self.assertEqual(counts[0], counts[1])
        self.assertEqual(result.json(), {
            'visibility_policy': 'assigned_only', 'auto_close_hours': 72, 'retention_months': 60,
            'assignment_policy': 'manual', 'first_response_alert_minutes': 0, 'report_retention_months': 36,
            'agent_shifts_enabled': False, 'unavailable_release': 'keep',
        })
        names = set(self.env['liwan.inbox.department'].search([]).mapped('name'))
        self.assertTrue(set(PRESETS['public_service']['departments']) <= names)
        for key in ('clinic', 'store'):
            self.assertEqual(self.api('POST', f'/api/v1/settings/inbox/presets/{key}').status_code, 200)
        self.assertError(self.api('POST', '/api/v1/settings/inbox/presets/bogus'), 404, 'not_found')

    def test_a_preset_preview_lists_what_applying_would_set_and_what_the_company_has(self):
        self.login(self.manager)
        before = self.env['liwan.inbox.department'].search_count([])
        preview = self.get('/api/v1/settings/inbox/presets/public_service').json()
        self.assertEqual(self.env['liwan.inbox.department'].search_count([]), before)
        self.assertEqual(set(preview), {
            'key', 'applied', 'departments', 'tags', 'canned_replies', 'welcome', 'away', 'rules', 'campaigns', 'settings',
        })
        self.assertEqual((preview['key'], preview['applied']), ('public_service', False))
        wanted = PRESETS['public_service']
        self.assertEqual([item['name'] for item in preview['departments']], wanted['departments'])
        self.assertEqual({item['exists'] for item in preview['departments']}, {False})
        self.assertEqual(len(preview['welcome']['buttons']), 3)
        self.assertEqual({rule['button'] for rule in preview['rules']} <= set(preview['welcome']['buttons']), True)
        self.assertEqual(preview['settings'], {'visibility_policy': 'assigned_only', 'retention_months': 60})
        self.assertIsNone(self.get('/api/v1/settings/inbox/presets/clinic').json()['settings'])
        self.assertEqual(self.api('POST', '/api/v1/settings/inbox/presets/public_service').status_code, 200)
        after = self.get('/api/v1/settings/inbox/presets/public_service').json()
        self.assertTrue(after['applied'])
        self.assertEqual({item['exists'] for item in after['departments'] + after['tags'] + after['canned_replies']}, {True})

    def test_a_preset_preview_marks_only_what_the_session_company_has(self):
        other = self.env['res.company'].create({'name': 'Another company'})
        self.env['liwan.inbox.department'].create({'name': PRESETS['clinic']['departments'][0], 'company_id': other.id})
        self.login(self.manager)
        departments = self.get('/api/v1/settings/inbox/presets/clinic').json()['departments']
        self.assertEqual({item['exists'] for item in departments}, {False})

    def test_the_clinic_preview_shows_the_hours_sentence_applying_would_write(self):
        self.login(self.manager)
        replies = {item['shortcut']: item['body'] for item in self.get('/api/v1/settings/inbox/presets/clinic').json()['canned_replies']}
        self.assertEqual(replies['hours'], 'ساعات الدوام: نستقبل رسائلكم في أي وقت.')

    def test_a_preset_preview_needs_the_settings_capability_the_feature_and_a_real_key(self):
        for user in (self.agent, self.supervisor, self.outsider):
            self.login(user)
            self.assertError(self.get('/api/v1/settings/inbox/presets/clinic'), 403, 'forbidden')
        self.login(self.manager)
        self.assertError(self.get('/api/v1/settings/inbox/presets/bogus'), 404, 'not_found')
        set_probe_feature(self, key='inbox.enabled', enabled=False)
        self.assertError(self.get('/api/v1/settings/inbox/presets/clinic'), 403, 'feature_not_included')

    def test_departments_crud(self):
        self.login(self.manager)
        missing = self.api('POST', '/api/v1/inbox/departments', {'name': 'Missing policy', 'member_ids': []})
        self.assertError(missing, 422, 'invalid')
        self.assertEqual(missing.json().get('field'), 'assignment_policy')
        created = self.api('POST', '/api/v1/inbox/departments', {
            'name': 'Billing', 'member_ids': [self.agent.id], 'assignment_policy': None,
        })
        self.assertEqual(created.status_code, 200, created.text)
        body = created.json()
        self.assertEqual(set(body), {'id', 'name', 'members', 'assignment_policy'})
        self.assertEqual((body['name'], body['members'], body['assignment_policy']), (
            'Billing', [{'id': self.agent.id, 'name': self.agent.name}], None,
        ))
        self.assertError(
            self.api('POST', '/api/v1/inbox/departments', {'name': 'Billing', 'member_ids': [], 'assignment_policy': None}),
            422, 'invalid',
        )
        self.assertError(
            self.api('POST', '/api/v1/inbox/departments', {'name': 'X', 'member_ids': [999999], 'assignment_policy': None}),
            422, 'invalid',
        )
        for bad_policy in ('random', '', 123, True, []):
            refused = self.api('POST', '/api/v1/inbox/departments', {'name': 'Bad', 'member_ids': [], 'assignment_policy': bad_policy})
            self.assertError(refused, 422, 'invalid')
            self.assertEqual(refused.json().get('field'), 'assignment_policy')
        path = f'/api/v1/inbox/departments/{body["id"]}'
        self.assertEqual(self.api('PATCH', path, {'name': 'Finance'}).json()['name'], 'Finance')
        for policy in ('manual', 'round_robin', 'least_open', None):
            patched = self.api('PATCH', path, {'assignment_policy': policy})
            self.assertEqual((patched.status_code, patched.json()['assignment_policy']), (200, policy))
        self.assertEqual(self.api('DELETE', path).status_code, 204)
        self.assertError(self.api('PATCH', path, {'name': 'Gone'}), 404, 'not_found')

    def test_a_department_assignment_policy_does_not_need_the_automation_feature(self):
        self.login(self.manager)
        set_probe_feature(self, key=AUTOMATION_FEATURE, enabled=False)
        url = '/api/v1/inbox/departments'
        saved = self.api('POST', url, {'name': 'Auto', 'member_ids': [self.agent.id], 'assignment_policy': 'round_robin'})
        self.assertEqual((saved.status_code, saved.json()['assignment_policy']), (200, 'round_robin'))
        patched = self.api('PATCH', f'{url}/{saved.json()["id"]}', {'assignment_policy': 'least_open'})
        self.assertEqual((patched.status_code, patched.json()['assignment_policy']), (200, 'least_open'))

    def test_departments_and_tags_can_be_read_by_agents_but_not_written(self):
        self.login(self.agent)
        self.assertEqual(self.get('/api/v1/inbox/departments').status_code, 200)
        self.assertEqual(self.get('/api/v1/inbox/tags').status_code, 200)
        self.assertError(
            self.api('POST', '/api/v1/inbox/departments', {'name': 'Z', 'member_ids': [], 'assignment_policy': None}),
            403, 'forbidden',
        )
        self.assertError(self.api('POST', '/api/v1/inbox/tags', {'name': 'Z'}), 403, 'forbidden')
        self.login(self.outsider)
        self.assertError(self.get('/api/v1/inbox/tags'), 403, 'forbidden')

    def test_tags_and_canned_replies_crud(self):
        self.login(self.manager)
        tag = self.api('POST', '/api/v1/inbox/tags', {'name': 'Urgent'}).json()
        self.assertEqual(tag['name'], 'Urgent')
        self.assertError(self.api('POST', '/api/v1/inbox/tags', {'name': 'Urgent'}), 422, 'invalid')
        self.assertEqual(self.api('PATCH', f'/api/v1/inbox/tags/{tag["id"]}', {'name': 'Hot'}).json()['name'], 'Hot')
        self.assertEqual(self.api('DELETE', f'/api/v1/inbox/tags/{tag["id"]}').status_code, 204)
        reply = self.api('POST', '/api/v1/inbox/canned-replies', {'shortcut': 'thanks', 'body': 'Thank you!'}).json()
        self.assertEqual((reply['shortcut'], reply['body']), ('thanks', 'Thank you!'))
        self.assertError(self.api('POST', '/api/v1/inbox/canned-replies', {'shortcut': 'thanks', 'body': 'dup'}), 422, 'invalid')
        self.assertError(self.api('POST', '/api/v1/inbox/canned-replies', {'shortcut': 'x'}), 422, 'invalid')
        path = f'/api/v1/inbox/canned-replies/{reply["id"]}'
        self.assertEqual(self.api('PATCH', path, {'body': 'Cheers'}).json()['body'], 'Cheers')
        self.assertEqual(self.api('DELETE', path).status_code, 204)

    def test_every_company_starts_with_its_settings_row(self):
        """INB-201: the install creates the rows at the stated defaults, so a read finds one."""
        Settings = self.env['liwan.inbox.settings']
        Settings.search([]).unlink()
        hooks.post_init_hook(self.env)
        companies = self.env['res.company'].search([])
        self.assertEqual(Settings.search([]).company_id, companies)
        self.assertEqual({row.visibility_policy for row in Settings.search([])}, {'department'})

    def test_reading_the_settings_of_a_company_without_a_row_writes_nothing(self):
        Settings = self.env['liwan.inbox.settings']
        Settings.search([('company_id', '=', self.env.company.id)]).unlink()
        read = Settings._liwan_read_for_company(self.env.company)
        self.assertFalse(read.id)
        self.assertEqual((read.visibility_policy, read.auto_close_hours), ('department', 72))
        self.assertFalse(Settings.search_count([('company_id', '=', self.env.company.id)]))

    def test_a_settings_only_role_lists_canned_replies(self):
        self.env['liwan.inbox.canned.reply'].create({'shortcut': 'hello', 'body': 'Hello'})
        self.login(self._capability_user('inbox_settings_canned_only', 'inbox.settings.manage'))
        result = self.api('GET', '/api/v1/inbox/canned-replies')
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual([r['shortcut'] for r in result.json()['items']], ['hello'])
        self.login(self.outsider)
        self.assertError(self.api('GET', '/api/v1/inbox/canned-replies'), 403, 'forbidden')
