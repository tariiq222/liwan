# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.tests import tagged

from .common import LiwanHelpdeskCase
from odoo.addons.liwan_api.tests.support_settings import (
    PASSWORD,
    SupportSettingsMixin,
    allow_support_approvals,
)

INTAKES = '/api/v1/helpdesk/intakes'
REQUEST_TYPE = '/api/v1/helpdesk/request-types/issue'


@tagged('post_install', '-at_install', 'liwan')
class TestHelpdeskApprovalSettings(SupportSettingsMixin, LiwanHelpdeskCase):
    """Who sees which ticket, who works in and leads a team, and which team a new ticket goes to belong to the customer."""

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

    def second_team(self):
        return self.env['helpdesk.ticket.team'].create({'name': 'Second line', 'company_id': self.team.company_id.id})

    def assert_team_kept(self, record, name, save, other):
        """Support neither changes nor clears the team RECORD holds in NAME, by ``save(team_id)`` or the ORM."""
        held = record[name]
        self.authenticate(self.settings_support.login, PASSWORD)
        for team in (other, other.browse()):
            with self.subTest(model=record._name, team=team.name):
                self.assert_approval_refused(save(team.id or None))
                self.assert_approval_refused_in_orm(
                    lambda: record.with_user(self.settings_support).sudo().write({name: team.id}),
                )
        self.env.invalidate_all()
        self.assertEqual(record[name], held)
        sent_back = save(held.id)
        self.assertEqual(sent_back.status_code, 200, sent_back.text)
        self.assertFalse(self.support_entries())
        allow_support_approvals(self.env)
        changed = save(other.id)
        self.assertEqual(changed.status_code, 200, changed.text)
        self.env.invalidate_all()
        self.assertEqual((record[name], self.support_entries().after['values']), (other, {name: other.id}))

    def test_support_changes_no_default_team(self):
        settings = self.stored_settings()
        settings.default_team_id = self.team

        def save(team_id):
            return self.api('PATCH', self.settings_path, {'revision': self.settings_state()['revision'], 'default_team_id': team_id})
        self.assert_team_kept(settings, 'default_team_id', save, self.second_team())

    def test_support_names_the_first_default_team_and_no_visibility_beside_it(self):
        self.stored_settings().default_team_id = False
        self.assert_approval_refused(self.save_settings(self.settings_support, {'default_team_id': self.team.id, 'visibility': 'all'}))
        named = self.save_settings(self.settings_support, {'default_team_id': self.team.id})
        self.assertEqual((named.status_code, named.json()['default_team_id']), (200, self.team.id), named.text)
        self.assertFalse(self.support_entries())

    def test_support_changes_no_team_of_an_intake(self):
        intake = self.env['liwan.helpdesk.intake'].create({'name': 'Web', 'team_id': self.team.id})
        path = f'{INTAKES}/{intake.id}'
        self.assert_approval_refused_in_orm(intake.with_user(self.settings_support).sudo().unlink)
        self.assert_team_kept(intake, 'team_id', lambda team_id: self.api('PATCH', path, {'team_id': team_id}), self.second_team())

    def test_support_sets_an_intake_up(self):
        self.authenticate(self.settings_support.login, PASSWORD)
        created = self.api('POST', INTAKES, {'name': 'Web', 'team_id': self.team.id})
        self.assertEqual(created.status_code, 201, created.text)
        disabled = self.api('PATCH', f"{INTAKES}/{created.json()['id']}", {'name': 'Web form', 'enabled': False})
        self.assertEqual((disabled.status_code, disabled.json()['enabled']), (200, False), disabled.text)
        self.assertFalse(self.support_entries())

    def test_support_changes_no_team_of_a_request_type(self):
        self.authenticate(self.settings_support.login, PASSWORD)
        first = self.api('PATCH', REQUEST_TYPE, {'team_id': self.team.id, 'next_step_en': 'We will call you.'})
        self.assertEqual((first.status_code, first.json()['team']['id']), (200, self.team.id), first.text)
        request_type = self.env['liwan.helpdesk.request.type']._liwan_for(self.team.company_id, 'issue')
        self.assert_approval_refused_in_orm(request_type.with_user(self.settings_support).sudo().unlink)
        self.assert_team_kept(
            request_type, 'team_id', lambda team_id: self.api('PATCH', REQUEST_TYPE, {'team_id': team_id}), self.second_team(),
        )
