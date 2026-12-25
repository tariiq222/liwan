# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.tests import tagged

from .common import LiwanHelpdeskCase
from odoo.addons.liwan_api.tests.support_settings import (
    PASSWORD,
    SupportSettingsMixin,
)


@tagged('post_install', '-at_install', 'liwan')
class TestHelpdeskApprovalSettings(SupportSettingsMixin, LiwanHelpdeskCase):
    """Who sees which ticket, and who works in and leads a team, belong to the customer."""

    settings_path = '/api/v1/helpdesk/settings'
    settings_model = 'liwan.helpdesk.settings'
    manage_capability = 'helpdesk.settings.manage'
    protected_settings = {'visibility': 'all'}
    open_settings = {'reopen_days': 9, 'resolution_hours': 48}

    def test_support_applies_a_preset_without_the_visibility_it_sets(self):
        visibility = self.stored_settings().visibility
        self.assert_approval_refused(self.save_settings(self.settings_support, {'preset': 'public_sector'}))
        response = self.save_settings(self.settings_support, {'preset': 'public_sector', 'visibility': visibility})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.stored_values(['preset', 'visibility', 'resolution_hours']), {
            'preset': 'public_sector', 'visibility': visibility, 'resolution_hours': 120,
        })

    def save_team(self, user, **values):
        self.authenticate(user.login, PASSWORD)
        return self.api('POST', '/api/v1/helpdesk/settings/teams', {'id': self.team.id, 'name': self.team.name, **values})

    def as_support(self):
        return self.team.with_user(self.settings_support).sudo()

    def test_support_changes_no_team_member(self):
        members = self.team.user_ids
        self.assert_approval_refused(self.save_team(self.settings_support, member_ids=self.agent.ids))
        self.assert_approval_refused_in_orm(lambda: self.as_support().write({'user_ids': [Command.set(self.agent.ids)]}))
        self.env.invalidate_all()
        self.assertEqual(self.team.user_ids, members)

    def test_support_names_no_team_leader(self):
        self.assert_approval_refused(self.save_team(self.settings_support, leader_id=self.agent.id))
        self.assert_approval_refused_in_orm(lambda: self.as_support().write({'user_id': self.agent.id}))
        self.env.invalidate_all()
        self.assertFalse(self.team.user_id)

    def test_support_archives_no_team(self):
        # The default team is refused to everyone, for another reason.
        team = self.env['helpdesk.ticket.team'].create({'name': 'Second line', 'company_id': self.team.company_id.id})
        self.assert_approval_refused(self.save_team(self.settings_support, id=team.id, name=team.name, active=False))
        self.assert_approval_refused_in_orm(lambda: team.with_user(self.settings_support).sudo().write({'active': False}))
        self.env.invalidate_all()
        self.assertTrue(team.active)
        archived = self.save_team(self.settings_manager, id=team.id, name=team.name, active=False)
        self.assertEqual((archived.status_code, archived.json()['active']), (200, False), archived.text)

    def test_support_renames_a_team_and_the_manager_staffs_it(self):
        renamed = self.save_team(self.settings_support, name='First line')
        self.assertEqual((renamed.status_code, renamed.json()['name']), (200, 'First line'), renamed.text)
        # The form of a new team sends the people it does not offer support as nobody.
        added = self.api('POST', '/api/v1/helpdesk/settings/teams', {'name': 'Second line', 'member_ids': [], 'leader_id': None})
        self.assertEqual((added.status_code, added.json()['member_ids']), (200, []), added.text)
        staffed = self.save_team(self.settings_manager, member_ids=self.agent.ids, leader_id=self.agent.id)
        self.assertEqual((staffed.status_code, staffed.json()['leader_id']), (200, self.agent.id), staffed.text)
