# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.fields import Command
from odoo.tests import tagged

from .common import LiwanInboxCase
from odoo.addons.liwan_api.tests.support_settings import (
    PASSWORD,
    SupportSettingsMixin,
    allow_support_approvals,
)
from odoo.addons.liwan_inbox.models.presets import PRESETS

DEPARTMENTS = '/api/v1/inbox/departments'


@tagged('post_install', '-at_install', 'liwan')
class TestInboxApprovalSettings(SupportSettingsMixin, LiwanInboxCase):
    """Which conversations an agent reads belongs to the customer: the policy, and the members of a department."""

    settings_path = '/api/v1/settings/inbox'
    settings_model = 'liwan.inbox.settings'
    manage_capability = 'inbox.settings.manage'
    protected_settings = {'visibility_policy': 'all'}
    open_settings = {'auto_close_hours': 24, 'retention_months': 36}

    def stored_settings(self):
        self.env.invalidate_all()
        return self.env[self.settings_model]._get_for_company()

    def settings_body(self, values, state):
        return values

    def _presets(self, widening):
        return [key for key, preset in PRESETS.items() if ('visibility_policy' in preset.get('settings', {})) == widening]

    def test_a_preset_is_applied_unless_it_changes_who_reads_the_conversations(self):
        self.authenticate(self.settings_support.login, PASSWORD)
        names = set(self.env['liwan.inbox.department'].search([]).mapped('name'))
        before = self.stored_values(('visibility_policy', 'retention_months'))
        for key in self._presets(widening=True):
            with self.subTest(refused=key):
                self.assert_approval_refused(self.api('POST', f'{self.settings_path}/presets/{key}', {}))
                # Nothing is half saved: neither the settings nor the departments of the preset.
                self.assertEqual(self.stored_values(before), before)
                self.assertEqual(set(self.env['liwan.inbox.department'].search([]).mapped('name')), names)
        for key in self._presets(widening=False):
            with self.subTest(applied=key):
                applied = self.api('POST', f'{self.settings_path}/presets/{key}', {})
                self.assertEqual(applied.status_code, 200, applied.text)
        self.assertFalse(self.support_entries())

    def test_support_keeps_the_departments_and_never_their_members(self):
        self.authenticate(self.settings_support.login, PASSWORD)
        body = {'name': 'Complaints', 'member_ids': [], 'assignment_policy': None}
        self.assert_approval_refused(self.api('POST', DEPARTMENTS, {**body, 'member_ids': self.agent.ids}))
        created = self.api('POST', DEPARTMENTS, body)
        self.assertEqual(created.status_code, 200, created.text)
        path = f'{DEPARTMENTS}/{self.department.id}'
        renamed = self.api('PATCH', path, {'name': 'Support desk', 'member_ids': self.agent.ids})
        self.assertEqual(renamed.status_code, 200, renamed.text)
        for members in ([], (self.agent | self.agent2).ids):
            with self.subTest(members=members):
                self.assert_approval_refused(self.api('PATCH', path, {'member_ids': members}))
        self.assert_approval_refused(self.api('DELETE', path))
        self.assert_approval_refused_in_orm(
            lambda: self.department.with_user(self.settings_support).sudo().write({'member_ids': [Command.link(self.agent2.id)]}),
        )
        self.env.invalidate_all()
        self.assertEqual((self.department.name, self.department.member_ids), ('Support desk', self.agent))
        self.assertEqual(self.api('DELETE', f"{DEPARTMENTS}/{created.json()['id']}").status_code, 204)
        allow_support_approvals(self.env)
        named = self.api('PATCH', path, {'member_ids': (self.agent | self.agent2).ids})
        self.assertEqual(named.status_code, 200, named.text)

    def test_support_deletes_no_department_a_conversation_still_names(self):
        """The conversations of a deleted department have none, so every reader sees them under the department visibility."""
        held, managed, empty = self.env['liwan.inbox.department'].create([{'name': name} for name in ('Held', 'Managed', 'Empty')])
        conversation, other = (self.make_conversation(department_id=department.id) for department in (held, managed))
        self.env.flush_all()
        self.authenticate(self.settings_support.login, PASSWORD)
        path = f'{DEPARTMENTS}/{held.id}'
        self.assert_approval_refused(self.api('DELETE', path))
        self.assert_approval_refused_in_orm(held.with_env(self.env(user=self.settings_support.id, su=True)).unlink)
        self.env.invalidate_all()
        self.assertEqual(conversation.department_id, held)
        self.assertEqual(self.api('DELETE', f'{DEPARTMENTS}/{empty.id}').status_code, 204)

        self.authenticate(self.settings_manager.login, PASSWORD)
        self.assertEqual(self.api('DELETE', f'{DEPARTMENTS}/{managed.id}').status_code, 204)
        self.assertFalse(self.support_entries())

        allow_support_approvals(self.env)
        self.authenticate(self.settings_support.login, PASSWORD)
        self.assertEqual(self.api('DELETE', path).status_code, 204)
        entry = self.support_entries()
        self.assertEqual(
            entry.before, {'model': 'liwan.inbox.department', 'record_id': held.id, 'values': {'member_ids': []}},
        )
        self.assertFalse(entry.after)
        self.env.invalidate_all()
        self.assertFalse((conversation | other).department_id)

    def test_support_edits_a_department_with_a_disabled_member(self):
        """The list the form reads hides the disabled member: sending it back removes them, leaving it out does not."""
        self.department.member_ids = self.agent | self.agent2
        self.agent2.active = False
        self.authenticate(self.settings_support.login, PASSWORD)
        path = f'{DEPARTMENTS}/{self.department.id}'
        self.assert_approval_refused(self.api('PATCH', path, {'name': 'Support desk', 'member_ids': self.agent.ids}))
        renamed = self.api('PATCH', path, {'name': 'Support desk', 'assignment_policy': None})
        self.assertEqual(renamed.status_code, 200, renamed.text)
        self.assertEqual([member['id'] for member in renamed.json()['members']], self.agent.ids)
        self.env.invalidate_all()
        self.assertEqual(self.department.name, 'Support desk')
        self.assertEqual(self.department.with_context(active_test=False).member_ids, self.agent | self.agent2)
