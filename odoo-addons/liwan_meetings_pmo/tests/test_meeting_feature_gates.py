# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_meetings.serializers.meeting import dump_version
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT
from odoo.addons.liwan_pmo.tests.common import LiwanPmoCase


@tagged('post_install', '-at_install', 'liwan')
class TestMeetingFeatureGates(LiwanPmoCase):
    """The bell and the people picker stay open while projects or meetings are readable."""

    def _grant(self, user, *keys):
        role = self.env['liwan.access.role'].create({
            'name_ar': 'ربط الاجتماعات بالمشاريع', 'key': 'meeting_project_link_gate',
            'type': 'custom', 'permission_ids': [(6, 0, self.env['liwan.access.permission'].search([('key', 'in', keys)]).ids)],
        })
        self.env['liwan.access.assignment'].create({
            'user_id': user.id, 'company_id': self.env.company.id, 'role_id': role.id,
        })

    def test_bell_and_people_stay_open_while_any_owner_feature_is_on(self):
        profile = self.env.ref('liwan_platform.tenant_profile')
        operator = profile.with_context(**{OPERATOR_CONTEXT: True})
        # Every installed application that owns bell kinds or picks people registers its feature
        # in these two registries (projects, meetings and any further application, e.g. tasks),
        # and the gate stays open while any one of them is readable.
        owners = {
            '/api/v1/notifications': set(self.env['liwan.notify.registry']._liwan_notify_feature_keys()),
            '/api/v1/people': set(self.env['liwan.directory']._liwan_directory_feature_keys()),
        }
        self.assertTrue({'pmo.enabled', 'meetings.enabled'} <= owners['/api/v1/notifications'])
        gated = set().union(*owners.values())
        # Switching a feature off keeps its reads open through
        # retained_read_features; drop every owner key to test the closed gate.
        retained = [key for key in (profile.retained_read_features or []) if key not in gated]
        self.authenticate('api_emp', 'api_emp_pass_123')
        for path in owners:
            self.assertEqual(self.api('GET', path).status_code, 200, path)
        operator.write({'retained_read_features': retained})
        set_probe_feature(self, key='pmo.enabled', enabled=False)
        for path in owners:
            self.assertEqual(self.api('GET', path).status_code, 200, path)
        # Closing the owners one at a time leaves each route open until its last owner is off.
        # The bell also carries platform-owned kinds (an access change) that no application feature
        # gates, so it stays open once every application feature is off; each row is still filtered.
        # The people picker also stays open while a base application (documents, operations) consumes it.
        always_open = set()
        if self.env['liwan.notify.registry']._liwan_notify_has_platform_kind():
            always_open.add('/api/v1/notifications')
        if self.env['liwan.directory']._liwan_directory_has_base_consumer():
            always_open.add('/api/v1/people')
        remaining = {path: {key for key in keys if profile.features.get(key)} for path, keys in owners.items()}
        for key in sorted(gated):
            set_probe_feature(self, key=key, enabled=False)
            for path, keys in owners.items():
                remaining[path].discard(key)
                response = self.api('GET', path)
                if remaining[path] or path in always_open:
                    self.assertEqual(response.status_code, 200, (path, key))
                    continue
                self.assertEqual(response.status_code, 403, (path, key))
                self.assertEqual(response.json()['code'], 'feature_not_included', path)
                # The gate checks the keys sorted and reports the last failing one.
                self.assertEqual(
                    response.json()['details'], {'reason': 'feature', 'feature': max(keys)}, path)

    def test_linking_a_project_is_refused_while_projects_are_off(self):
        self._grant(self.employee, 'meetings.read', 'meetings.create', 'pmo.projects.read')
        self.authenticate('api_emp', 'api_emp_pass_123')
        body = {'name': 'Linked', 'meeting_date': '2026-11-20', 'project_id': self.project.id}
        created = self.api('POST', '/api/v1/meetings', body)
        self.assertEqual(created.status_code, 201, created.text)
        set_probe_feature(self, key='pmo.enabled', enabled=False)
        refused = self.api('POST', '/api/v1/meetings', body)
        self.assertEqual((refused.status_code, refused.json()['code']), (403, 'feature_not_included'), refused.text)
        patched = self.api('PATCH', f'/api/v1/meetings/{created.json()["id"]}', {'project_id': self.project.id})
        self.assertEqual((patched.status_code, patched.json()['code']), (403, 'feature_not_included'), patched.text)
        without = self.api('POST', '/api/v1/meetings', {'name': 'No project', 'meeting_date': '2026-11-20'})
        self.assertEqual(without.status_code, 201, without.text)

    def test_project_read_projections_and_topic_validation_require_pmo(self):
        links = self.env['liwan.meeting.links'].with_user(self.manager)
        self.assertEqual(links._liwan_visible_project_ref(self.project.with_user(self.manager))['id'], self.project.id)
        set_probe_feature(self, key='pmo.enabled', enabled=False)
        self.assertIsNone(links._liwan_visible_project_ref(self.project.with_user(self.manager)))
        self.assertIsNone(links._liwan_readable_task_domain())
        with self.assertRaises(LiwanAccessRule) as refused:
            links._liwan_check_topic_project(self.project.id)
        self.assertEqual(refused.exception.code, 'feature_not_included')

    def test_minutes_text_saves_while_projects_are_only_retained(self):
        self._grant(self.employee, 'meetings.read', 'meetings.create', 'pmo.projects.read')
        meeting = self.env['liwan.meeting.minute'].create({
            'name': 'Retained projects', 'organizer_id': self.employee.id, 'meeting_date': '2026-11-20',
        })
        path = f'/api/v1/meetings/{meeting.id}'
        self.authenticate('api_emp', 'api_emp_pass_123')

        def save(topics):
            return self.api('PATCH', path, {'minutes_form': {
                'opening': '', 'closing': '', 'chairperson': '', 'approver_name': '', 'approver_title': '', 'topics': topics,
            }})

        linked = save([{'key': 'plan', 'title': 'Plan', 'discussion': '', 'project_id': self.project.id, 'resolution_ids': []}])
        self.assertEqual(linked.status_code, 200, linked.text)
        set_probe_feature(self, key='pmo.enabled', enabled=False, retained=True)
        topic = self.api('GET', path).json()['minutes_form']['topics'][0]
        self.assertEqual(topic['project_id'], self.project.id)
        edited = save([{**topic, 'discussion': 'Only the text changed'}])
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(edited.json()['minutes_form']['topics'], [{**topic, 'discussion': 'Only the text changed'}])
        other = self.env['project.project'].create({'name': 'Other', 'company_id': self.env.company.id})
        for topics in ([{**topic, 'project_id': other.id}], [topic, {**topic, 'key': 'second'}]):
            refused = save(topics)
            self.assertEqual((refused.status_code, refused.json()['code']), (403, 'feature_not_included'), refused.text)
        # Without the retained read the form hides the project; a text save sends null back and must not clear the link.
        set_probe_feature(self, key='pmo.enabled', enabled=False)
        hidden = self.api('GET', path).json()['minutes_form']['topics'][0]
        self.assertIsNone(hidden['project_id'])
        saved = save([{**hidden, 'discussion': 'Edited without projects'}])
        self.assertEqual(saved.status_code, 200, saved.text)
        meeting.invalidate_recordset(['minutes_form_data'])
        stored = meeting.minutes_form_data['topics'][0]
        self.assertEqual((stored['discussion'], stored['project_id']), ('Edited without projects', self.project.id))

    def test_meeting_payloads_hide_the_project_id_while_projects_are_off(self):
        self._grant(self.employee, 'meetings.read', 'meetings.create', 'pmo.projects.read')
        meeting = self.env['liwan.meeting.minute'].create({
            'name': 'Linked meeting', 'organizer_id': self.employee.id, 'meeting_date': '2026-11-20', 'project_id': self.project.id,
        })
        self.authenticate('api_emp', 'api_emp_pass_123')

        def project_ids():
            listed = self.api('GET', '/api/v1/meetings').json()['items']
            detail = self.api('GET', f'/api/v1/meetings/{meeting.id}').json()
            return [row['project_id'] for row in listed if row['id'] == meeting.id] + [detail['project_id']]

        self.assertEqual(project_ids(), [self.project.id, self.project.id])
        set_probe_feature(self, key='pmo.enabled', enabled=False)
        self.assertEqual(project_ids(), [None, None])

    def test_minutes_completed_while_projects_are_off_keep_the_project_and_the_task(self):
        self._grant(self.manager, 'meetings.read', 'meetings.manage', 'pmo.projects.read', 'pmo.tasks.read')
        meeting = self.env['liwan.meeting.minute'].create({
            'name': 'Closed without projects', 'organizer_id': self.manager.id, 'meeting_date': '2026-11-20',
            'start_datetime': '2026-11-20 07:00:00', 'end_datetime': '2026-11-20 08:00:00', 'minutes': '<p>Minutes</p>',
        })
        resolution = self.env['liwan.meeting.resolution'].create({
            'meeting_id': meeting.id, 'name': 'Follow up', 'responsible_id': self.manager.id,
            'deadline': '2026-11-30', 'project_id': self.project.id,
        })
        resolution.action_convert_to_task(self.project.id).write({'state': '1_done'})
        self.assertNotEqual(resolution.state, 'done')
        set_probe_feature(self, key='pmo.enabled', enabled=False)
        meeting = meeting.with_user(self.manager)
        meeting.action_confirm()
        meeting.action_done()
        version = self.env['liwan.meeting.minutes.version'].with_user(self.manager).search([('meeting_id', '=', meeting.id)])

        def frozen_rows():
            self.env.invalidate_all()
            return [snapshot['resolutions'][0] for snapshot in (meeting.minutes_snapshot, dump_version(version)['snapshot'])]

        for row in frozen_rows():
            self.assertEqual((row['project'], row['state']), (None, resolution.state))
        set_probe_feature(self, key='pmo.enabled', enabled=True)
        for row in frozen_rows():
            self.assertEqual((row['project'], row['state']), ({'id': self.project.id, 'name': self.project.name}, 'done'))
