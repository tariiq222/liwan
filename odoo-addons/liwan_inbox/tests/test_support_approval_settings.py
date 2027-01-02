# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest.mock import patch

from odoo.fields import Command
from odoo.tests import tagged

from .common import PASSWORD as INBOX_PASSWORD
from .common import LiwanInboxCase
from odoo.addons.liwan_api.tests.support_settings import (
    PASSWORD,
    SupportSettingsMixin,
    allow_support_approvals,
)
from odoo.addons.liwan_inbox.adapters import tiktok
from odoo.addons.liwan_inbox.models.presets import PRESETS

CHANNELS = '/api/v1/inbox/channels'
TEAMS = '/api/v1/inbox/teams'


@tagged('post_install', '-at_install', 'liwan')
class TestInboxApprovalSettings(SupportSettingsMixin, LiwanInboxCase):
    """Which conversations an agent reads belongs to the customer: the policy, and the members of a team."""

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
        names = set(self.env['liwan.inbox.team'].search([]).mapped('name'))
        before = self.stored_values(('visibility_policy', 'retention_months'))
        for key in self._presets(widening=True):
            with self.subTest(refused=key):
                self.assert_approval_refused(self.api('POST', f'{self.settings_path}/presets/{key}', {}))
                # Nothing is half saved: neither the settings nor the teams of the preset.
                self.assertEqual(self.stored_values(before), before)
                self.assertEqual(set(self.env['liwan.inbox.team'].search([]).mapped('name')), names)
        for key in self._presets(widening=False):
            with self.subTest(applied=key):
                applied = self.api('POST', f'{self.settings_path}/presets/{key}', {})
                self.assertEqual(applied.status_code, 200, applied.text)
        self.assertFalse(self.support_entries())

    def test_support_keeps_the_teams_and_never_their_members(self):
        self.authenticate(self.settings_support.login, PASSWORD)
        body = {'name': 'Complaints', 'member_ids': [], 'assignment_policy': None}
        self.assert_approval_refused(self.api('POST', TEAMS, {**body, 'member_ids': self.agent.ids}))
        created = self.api('POST', TEAMS, body)
        self.assertEqual(created.status_code, 200, created.text)
        path = f'{TEAMS}/{self.team.id}'
        renamed = self.api('PATCH', path, {'name': 'Support desk', 'member_ids': self.agent.ids})
        self.assertEqual(renamed.status_code, 200, renamed.text)
        for members in ([], (self.agent | self.agent2).ids):
            with self.subTest(members=members):
                self.assert_approval_refused(self.api('PATCH', path, {'member_ids': members}))
        self.assert_approval_refused(self.api('DELETE', path))
        # Support itself included: the only member of a team would get its conversations instead of everybody.
        for member in (self.agent2, self.settings_support):
            with self.subTest(member=member.login):
                self.assert_approval_refused_in_orm(
                    lambda: self.team.with_user(self.settings_support).sudo().write({'member_ids': [Command.link(member.id)]}),
                )
        self.env.invalidate_all()
        self.assertEqual((self.team.name, self.team.member_ids), ('Support desk', self.agent))
        self.assertEqual(self.api('DELETE', f"{TEAMS}/{created.json()['id']}").status_code, 204)
        allow_support_approvals(self.env)
        named = self.api('PATCH', path, {'member_ids': (self.agent | self.agent2).ids})
        self.assertEqual(named.status_code, 200, named.text)

    def test_support_leaves_no_team_without_an_active_member(self):
        """A team nobody is in hands its conversations to every agent."""
        support = self.settings_support
        conversation = self.make_conversation(team_id=self.team.id)
        path = f'{TEAMS}/{self.team.id}'
        as_support = self.team.with_env(self.env(user=support.id, su=True))
        leave = {'member_ids': [Command.unlink(support.id)]}
        self.team.member_ids = support
        self.env.flush_all()
        self.authenticate(support.login, PASSWORD)
        self.assert_approval_refused(self.api('PATCH', path, {'member_ids': []}))
        self.assert_approval_refused_in_orm(lambda: as_support.write(leave))
        # A disabled member takes no conversation.
        self.team.member_ids = support | self.agent2
        self.agent2.active = False
        self.env.flush_all()
        self.assert_approval_refused_in_orm(lambda: as_support.write(leave))
        self.env.invalidate_all()
        everybody = self.team.with_context(active_test=False)
        self.assertEqual(everybody.member_ids, support | self.agent2)
        # Without that context the write would leave the disabled member in, and the form below would remove them too.
        everybody.member_ids = support | self.agent
        self.env.flush_all()
        self.env.invalidate_all()
        self.assertEqual(everybody.member_ids, support | self.agent)
        left = self.api('PATCH', path, {'member_ids': self.agent.ids})
        self.assertEqual(left.status_code, 200, left.text)
        self.env.invalidate_all()
        self.assertEqual(self.team.member_ids, self.agent)
        self.assertFalse(self.support_entries())
        self.team.member_ids = support
        allow_support_approvals(self.env)
        emptied = self.api('PATCH', path, {'member_ids': []})
        self.assertEqual(emptied.status_code, 200, emptied.text)
        entry = self.support_entries()
        self.assertEqual((entry.before['values'], entry.after['values']), ({'member_ids': support.ids}, {'member_ids': []}))
        self.env.invalidate_all()
        self.assertIn(self.agent, conversation._liwan_agents())

    def test_support_deletes_no_team_a_conversation_still_names(self):
        """The conversations of a deleted team have none, so every reader sees them under the team visibility."""
        held, managed, empty = self.env['liwan.inbox.team'].create([{'name': name} for name in ('Held', 'Managed', 'Empty')])
        conversation, other = (self.make_conversation(team_id=team.id) for team in (held, managed))
        self.env.flush_all()
        self.authenticate(self.settings_support.login, PASSWORD)
        path = f'{TEAMS}/{held.id}'
        self.assert_approval_refused(self.api('DELETE', path))
        self.assert_approval_refused_in_orm(held.with_env(self.env(user=self.settings_support.id, su=True)).unlink)
        self.env.invalidate_all()
        self.assertEqual(conversation.team_id, held)
        self.assertEqual(self.api('DELETE', f'{TEAMS}/{empty.id}').status_code, 204)

        self.authenticate(self.settings_manager.login, PASSWORD)
        self.assertEqual(self.api('DELETE', f'{TEAMS}/{managed.id}').status_code, 204)
        self.assertFalse(self.support_entries())

        allow_support_approvals(self.env)
        self.authenticate(self.settings_support.login, PASSWORD)
        self.assertEqual(self.api('DELETE', path).status_code, 204)
        entry = self.support_entries()
        self.assertEqual(
            entry.before, {'model': 'liwan.inbox.team', 'record_id': held.id, 'values': {'member_ids': []}},
        )
        self.assertFalse(entry.after)
        self.env.invalidate_all()
        self.assertFalse((conversation | other).team_id)

    def test_support_neither_clears_nor_changes_the_team_of_a_channel(self):
        """A new conversation takes the team of its channel, which says who reads it."""
        self.channel.team_id = self.team
        self.env.flush_all()
        self.authenticate(self.settings_support.login, PASSWORD)
        path = f'{CHANNELS}/{self.channel.id}'
        for team in (self.env['liwan.inbox.team'], self.other_team):
            with self.subTest(team=team.name, path='route'):
                # The harmless fields of the same form are not saved either.
                self.assert_approval_refused(self.api('PATCH', path, {'name': 'Renamed', 'team_id': team.id or None}))
            for su in (False, True):
                channel = self.channel.with_env(self.env(user=self.settings_support.id, su=su))
                with self.subTest(team=team.name, path='orm', sudo=su):
                    self.assert_approval_refused_in_orm(lambda: channel.write({'team_id': team.id}))
        # The status says only that the route does not delete the channel; the refusal in the ORM below names the approval.
        self.assertEqual(self.api('DELETE', path).status_code, 403)
        # Deleted, it could be connected again without its team.
        self.assert_approval_refused_in_orm(self.channel.with_env(self.env(user=self.settings_support.id, su=True)).unlink)
        self.env.invalidate_all()
        self.assertEqual((self.channel.name, self.channel.team_id), ('Main WhatsApp', self.team))
        # The form sends the team back as it read it.
        saved = self.api('PATCH', path, {'name': 'Renamed', 'team_id': self.team.id, 'state': 'disabled'})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual((saved.json()['name'], saved.json()['state']), ('Renamed', 'disabled'))
        self.assertFalse(self.support_entries())

    def test_support_names_the_first_team_of_a_channel(self):
        self.authenticate(self.settings_support.login, PASSWORD)
        named = self.api('PATCH', f'{CHANNELS}/{self.channel.id}', {'team_id': self.team.id})
        self.assertEqual(named.status_code, 200, named.text)
        body = {'kind': 'whatsapp', 'connection_id': self.channel.connection_id.id}
        for phone_number_id, team in (('300000000001', self.team.id), ('300000000002', None)):
            with self.subTest(team=team):
                created = self.api('POST', CHANNELS, {
                    **body, 'name': 'Branch line', 'phone_number_id': phone_number_id, 'team_id': team,
                })
                self.assertEqual(created.status_code, 200, created.text)
        self.env.invalidate_all()
        # The last one has no team, so the fence does not hold its deletion.
        unnamed = self.env['liwan.inbox.channel'].browse(created.json()['id'])
        unnamed.with_env(self.env(user=self.settings_support.id, su=True)).unlink()
        self.assertFalse(unnamed.exists())
        self.assertEqual(self.channel.team_id, self.team)
        self.assertFalse(self.support_entries())

    def test_a_deletion_the_fence_refuses_never_reaches_tiktok(self):
        channel = self.make_tiktok_channel(team_id=self.team.id, tiktok_welcome_id='am-welcome', welcome_enabled=True)
        self.env.flush_all()
        with patch.object(tiktok, 'set_auto_message_status') as status:
            self.assert_approval_refused_in_orm(channel.with_env(self.env(user=self.settings_support.id, su=True)).unlink)
        status.assert_not_called()
        self.assertTrue(channel.exists())

    def test_support_changes_the_team_of_a_channel_while_the_switch_is_on(self):
        self.channel.team_id = self.team
        allow_support_approvals(self.env)
        self.authenticate(self.settings_support.login, PASSWORD)
        path = f'{CHANNELS}/{self.channel.id}'
        changed = self.api('PATCH', path, {'team_id': self.other_team.id})
        self.assertEqual(changed.status_code, 200, changed.text)
        entry = self.support_entries()
        self.assertEqual((len(entry), entry.actor_id), (1, self.settings_support))
        logged = {'model': 'liwan.inbox.channel', 'record_id': self.channel.id}
        self.assertEqual(
            (entry.before, entry.after),
            ({**logged, 'values': {'team_id': self.team.id}}, {**logged, 'values': {'team_id': self.other_team.id}}),
        )
        self.env.invalidate_all()
        self.channel.with_env(self.env(user=self.settings_support.id, su=True)).unlink()
        self.assertFalse(self.channel.exists())
        deleted = self.support_entries() - entry
        self.assertEqual(deleted.before, {**logged, 'values': {'team_id': self.other_team.id}})
        self.assertFalse(deleted.after)

    def test_the_log_names_the_company_that_owns_the_channel(self):
        """Support works in the root company and changes the channel of a branch."""
        root = self.env.company
        branch = self.env['res.company'].create({'name': 'Support branch', 'parent_id': root.id})
        self.settings_support.company_ids = [Command.link(branch.id)]
        team = self.env['liwan.inbox.team'].create({'name': 'Branch desk', 'company_id': branch.id})
        channel = self.make_channel(phone_id='300000000003', owner_company_id=branch.id, team_id=team.id)
        allow_support_approvals(self.env)
        self.authenticate(self.settings_support.login, PASSWORD)
        cleared = self.api('PATCH', f'{CHANNELS}/{channel.id}', {'team_id': None})
        self.assertEqual(cleared.status_code, 200, cleared.text)
        self.assertEqual(self.settings_support.company_id, root)
        entry = self.support_entries()
        self.assertEqual((entry.target_type, entry.target_id, entry.target_name), ('company', branch.id, branch.display_name))
        # The log itself stays the root's.
        self.assertEqual(entry.company_id, root)

    def test_the_manager_of_the_channels_is_unaffected(self):
        self.channel.team_id = self.team
        self.env.flush_all()
        self.authenticate(self.manager.login, INBOX_PASSWORD)
        path = f'{CHANNELS}/{self.channel.id}'
        for team in (self.other_team.id, None, self.team.id):
            with self.subTest(team=team):
                changed = self.api('PATCH', path, {'team_id': team})
                self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual(self.api('DELETE', path).status_code, 204)
        self.assertFalse(self.support_entries())

    def test_support_keeps_a_team_that_only_a_channel_names(self):
        self.channel.team_id = self.other_team
        self.env.flush_all()
        self.authenticate(self.settings_support.login, PASSWORD)
        path = f'{TEAMS}/{self.other_team.id}'
        self.assert_approval_refused(self.api('DELETE', path))
        self.assert_approval_refused_in_orm(self.other_team.with_env(self.env(user=self.settings_support.id, su=True)).unlink)
        self.env.invalidate_all()
        self.assertEqual(self.channel.team_id, self.other_team)
        self.assertFalse(self.support_entries())
        allow_support_approvals(self.env)
        self.assertEqual(self.api('DELETE', path).status_code, 204)
        self.assertEqual(self.support_entries().before['record_id'], self.other_team.id)
        self.env.invalidate_all()
        self.assertFalse(self.channel.team_id)

    def test_support_edits_a_team_with_a_disabled_member(self):
        """The list the form reads hides the disabled member: sending it back removes them, leaving it out does not."""
        self.team.member_ids = self.agent | self.agent2
        self.agent2.active = False
        self.authenticate(self.settings_support.login, PASSWORD)
        path = f'{TEAMS}/{self.team.id}'
        self.assert_approval_refused(self.api('PATCH', path, {'name': 'Support desk', 'member_ids': self.agent.ids}))
        renamed = self.api('PATCH', path, {'name': 'Support desk', 'assignment_policy': None})
        self.assertEqual(renamed.status_code, 200, renamed.text)
        self.assertEqual([member['id'] for member in renamed.json()['members']], self.agent.ids)
        self.env.invalidate_all()
        self.assertEqual(self.team.name, 'Support desk')
        self.assertEqual(self.team.with_context(active_test=False).member_ids, self.agent | self.agent2)
