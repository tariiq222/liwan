# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo.fields import Command
from odoo.tests import new_test_user, tagged

from .common import LiwanQueueRouteCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_queue.models.access_service import SETTINGS_MANAGE

KEYS = {
    'revision', 'timezone', 'default_point_word', 'point_word_custom_ar', 'point_word_custom_en', 'recall_limit',
    'transfer_position', 'closing_policy', 'numbering_reset', 'numbering_reset_from', 'display_identity',
    'show_estimated_wait', 'kiosk_walk_in', 'mobile_issuing', 'announcement_language', 'ticket_heading_ar',
    'ticket_heading_en', 'ticket_footer_ar', 'ticket_footer_en', 'ticket_paper', 'ticket_output', 'mobile_entry',
}


@tagged('post_install', '-at_install', 'liwan')
class TestQueueSettingsRoutes(LiwanQueueRouteCase):

    def test_get_settings_before_the_first_save_answers_the_defaults(self):
        self.sign_in(self.manager)
        body = self.send('GET', 'settings')
        self.assertEqual(set(body), KEYS)
        self.assertEqual(
            (body['revision'], body['default_point_word'], body['recall_limit'], body['ticket_paper']),
            (0, 'window', 3, '80mm'),
        )
        self.assertIsNone(body['mobile_entry'])
        self.assertIsNone(body['numbering_reset_from'])
        self.assertIsNone(body['ticket_heading_ar'])
        self.assertEqual(body['timezone'], self.env['liwan.queue.settings']._liwan_timezone(self.env.company))

    def test_first_patch_creates_the_row_with_a_branch_token(self):
        self.sign_in(self.manager)
        body = self.send('PATCH', 'settings', {'revision': 0, 'recall_limit': 2, 'ticket_heading_ar': 'أهلًا'})
        self.assertEqual(set(body), KEYS)
        self.assertEqual((body['revision'], body['recall_limit'], body['ticket_heading_ar']), (1, 2, 'أهلًا'))
        self.assertEqual(body['mobile_entry']['branch_id'], self.env.company.id)
        self.assertTrue(body['mobile_entry']['token'])
        self.assertEqual(self.send('GET', 'settings'), body)

    def test_stale_revision_is_409(self):
        self.sign_in(self.manager)
        self.send('PATCH', 'settings', {'revision': 0})
        self.send('PATCH', 'settings', {'revision': 1, 'recall_limit': 4})
        self.send('PATCH', 'settings', {'revision': 1, 'recall_limit': 5}, status=409)
        self.assertEqual(self.send('GET', 'settings')['recall_limit'], 4)

    def test_numbering_reset_change_reports_the_day_it_applies(self):
        self.sign_in(self.manager)
        body = self.send('PATCH', 'settings', {'revision': 0, 'numbering_reset': 'never'})
        tomorrow = self.env['liwan.queue.settings']._liwan_today(self.env.company) + timedelta(days=1)
        self.assertEqual(body['numbering_reset_from'], tomorrow.isoformat())

    def test_an_unknown_key_or_a_bad_value_is_422_on_the_field(self):
        self.sign_in(self.manager)
        for field, value in (
            ('nope', 1), ('numbering_reset_from', None), ('public_token', 'x'), ('recall_limit', 6),
            ('timezone', 'Mars/Olympus'), ('timezone', None), ('closing_policy', 'later'), ('mobile_issuing', 1),
            # Files of the time zone database that name no zone of a place.
            ('timezone', 'Factory'), ('timezone', 'localtime'), ('timezone', 'posixrules'),
        ):
            self.assertEqual(self.send('PATCH', 'settings', {'revision': 0, field: value}, status=422)['field'], field)
        self.assertEqual(self.send('PATCH', 'settings', {'recall_limit': 2}, status=422)['field'], 'revision')
        self.assertFalse(self.env['liwan.queue.settings']._liwan_for(self.env.company))

    def test_agent_never_sees_the_branch_token(self):
        self.env['liwan.queue.settings'].create({})
        self.sign_in(self.agent)
        self.assertNotIn('mobile_entry', self.send('GET', 'settings', status=403))
        self.send('PATCH', 'settings', {'revision': 1}, status=403)

    def test_outsider_is_refused(self):
        self.sign_in(self.outsider)
        self.send('GET', 'settings', status=403)
        self.send('PATCH', 'settings', {'revision': 0}, status=403)

    def test_a_grant_in_a_branch_does_not_open_the_settings_of_the_parent(self):
        company = self.env.company
        branch = self.env['res.company'].create({'name': 'Queue child branch', 'parent_id': company.id})
        user = new_test_user(
            self.env, login='queue_branch_manager', password='queue_branch_manager_pass_123',
            groups='liwan_core.group_employee', company_id=company.id,
            company_ids=[Command.set((company | branch).ids)],
        )
        self.env['liwan.access.assignment'].create({
            'user_id': user.id, 'role_id': self.env.ref('liwan_queue.role_queue_manager').id, 'company_id': branch.id,
        })
        self.assertTrue(self.env['liwan.access.service']._liwan_has_capability(user, SETTINGS_MANAGE, company=branch))
        self.sign_in(user)
        self.send('GET', 'settings', status=403)
        self.send('PATCH', 'settings', {'revision': 0}, status=403)

    def test_a_closed_feature_refuses_read_and_write(self):
        set_probe_feature(self, 'queue.enabled', enabled=False)
        self.sign_in(self.manager)
        self.send('GET', 'settings', status=403)
        self.send('PATCH', 'settings', {'revision': 0}, status=403)

    def test_the_row_of_another_company_is_never_read_or_written(self):
        other = self.env['liwan.queue.settings'].create({'company_id': self.other_company.id, 'recall_limit': 5})
        self.sign_in(self.manager)
        self.assertEqual(self.send('GET', 'settings')['revision'], 0)
        self.send('PATCH', 'settings', {'revision': 0, 'recall_limit': 2})
        self.assertEqual((other.revision, other.recall_limit), (1, 5))
