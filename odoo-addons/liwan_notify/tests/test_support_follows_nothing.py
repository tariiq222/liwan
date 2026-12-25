# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.fields import Command
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestSupportFollowsNothing(TransactionCase):
    """The rule of ``models/mail_thread.py`` on the contact, whose tracked field ``user_id`` names its salesperson."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.support = new_test_user(cls.env, login='follow_support', groups='liwan_core.group_vendor_support')
        cls.person = new_test_user(cls.env, login='follow_person', groups='base.group_user,base.group_partner_manager')
        cls.other = new_test_user(cls.env, login='follow_other', groups='base.group_user')
        cls.bystander = new_test_user(cls.env, login='follow_bystander', groups='base.group_user')
        cls.Partner = cls.env['res.partner']

    def _comment(self, record, user):
        record.with_user(user).sudo().message_post(body='Seen', message_type='comment', subtype_xmlid='mail.mt_comment')

    def test_support_does_not_follow_what_it_creates(self):
        for user, follows in ((self.support, False), (self.person, True)):
            with self.subTest(user=user.login):
                contacts = self.Partner.with_user(user).sudo().create([{'name': 'One'}, {'name': 'Two'}])
                self.assertNotIn('mail_create_nosubscribe', contacts.env.context)
                for contact in contacts:
                    self.assertEqual(user.partner_id in contact.message_partner_ids, follows)

    def test_support_does_not_follow_what_names_it(self):
        for user, follows in ((self.support, False), (self.person, True)):
            with self.subTest(user=user.login):
                created = self.Partner.create({'name': 'Created', 'user_id': user.id})
                by_default = self.Partner.with_context(default_user_id=user.id).create({'name': 'By default'})
                written = self.Partner.create({'name': 'Written'})
                written.user_id = user
                for contact in (created, by_default, written):
                    self.assertEqual(contact.user_id, user)
                    self.assertEqual(user.partner_id in contact.message_partner_ids, follows)
                    told = self.env['mail.message'].search([('model', '=', contact._name), ('res_id', '=', contact.id)]).partner_ids
                    self.assertEqual(user.partner_id in told, follows)

    def test_support_does_not_follow_what_it_comments_on(self):
        contact = self.Partner.create({'name': 'Commented'})
        self._comment(contact, self.support)
        self.assertNotIn(self.support.partner_id, contact.message_partner_ids)
        self._comment(contact, self.person)
        self.assertIn(self.person.partner_id, contact.message_partner_ids)

    def test_support_subscribes_the_people_it_names(self):
        contact = self.Partner.with_user(self.support).sudo().create({'name': 'Handed out', 'user_id': self.person.id})
        contact.message_subscribe(partner_ids=(self.support | self.other).partner_id.ids)
        self.assertEqual(contact.message_partner_ids, (self.person | self.other).partner_id)

    def test_nobody_subscribes_the_team_account_by_contact(self):
        tenant = self.env['liwan.tenant.profile'].with_context(**{OPERATOR_CONTEXT: True})
        team = tenant._liwan_ensure_support_account('Team', 'follow_team').partner_id
        contact = self.Partner.create({'name': 'By contact'})
        contact.with_user(self.person).message_subscribe(partner_ids=(team | self.other.partner_id).ids)
        self.assertEqual(contact.message_partner_ids & (team | self.other.partner_id), self.other.partner_id)
        alone = self.Partner.create({'name': 'Alone'})
        before = alone.message_partner_ids
        alone.message_subscribe(partner_ids=team.ids)
        self.assertEqual(alone.message_partner_ids, before)

    def test_support_is_unsubscribed_once_it_is_no_longer_named(self):
        for user, follows in ((self.support, False), (self.person, True)):
            with self.subTest(user=user.login):
                contacts = self.Partner.create([{'name': 'One', 'user_id': user.id}, {'name': 'Two', 'user_id': user.id}])
                contacts.message_subscribe(partner_ids=(user | self.bystander).partner_id.ids)
                contacts.write({'name': 'Renamed', 'user_id': user.id})
                for contact in contacts:
                    self.assertIn(user.partner_id, contact.message_partner_ids)
                contacts.write({'user_id': self.other.id})
                for contact in contacts:
                    self.assertEqual(user.partner_id in contact.message_partner_ids, follows)
                    self.assertLessEqual((self.bystander | self.other).partner_id, contact.message_partner_ids)

    def test_support_does_not_follow_a_record_whose_activity_it_is_given(self):
        for user, follows in ((self.support, False), (self.person, True)):
            with self.subTest(user=user.login):
                created, reassigned = self.Partner.create([{'name': 'Created'}, {'name': 'Reassigned'}])
                activity = created.activity_schedule('mail.mail_activity_data_todo', user_id=user.id)
                self.assertEqual(activity.user_id, user)
                self.assertEqual(user.partner_id in created.message_partner_ids, follows)
                activity = reassigned.activity_schedule('mail.mail_activity_data_todo', user_id=self.other.id)
                activity.user_id = user
                self.assertEqual(user.partner_id in reassigned.message_partner_ids, follows)
                self.assertIn(self.other.partner_id, reassigned.message_partner_ids)
        # An activity of no record, which stock allows, names nothing to unfollow.
        self.assertTrue(self.env['mail.activity'].create({'summary': 'Free', 'user_id': self.support.id}))

    def test_support_does_not_follow_a_record_it_plans_its_own_activity_on(self):
        contact = self.Partner.create({'name': 'Own activity'})
        contact.with_user(self.support).sudo().activity_schedule('mail.mail_activity_data_todo', user_id=self.support.id)
        self.assertNotIn(self.support.partner_id, contact.message_partner_ids)

    def test_a_branch_administrator_unsubscribes_the_support_account_they_cannot_read(self):
        root = self.env.company
        branch = self.env['res.company'].create({'name': 'Follow branch', 'parent_id': root.id})
        self.support.company_ids = [Command.link(branch.id)]
        admin = new_test_user(
            self.env, login='follow_branch', groups='liwan_core.group_employee,base.group_partner_manager',
            company_id=branch.id, company_ids=[Command.set(branch.ids)],
        )
        self.env['liwan.access.assignment'].create({
            'user_id': admin.id, 'role_id': self.env.ref('liwan_core.role_system_admin').id, 'company_id': branch.id,
        })
        contact = self.Partner.create({'name': 'Branch contact', 'company_id': branch.id, 'user_id': self.support.id})
        contact.message_subscribe(partner_ids=self.support.partner_id.ids)
        self.env.flush_all()
        self.env.invalidate_all()
        self.env.registry.clear_cache()
        seen = contact.with_user(admin).with_company(branch)
        unread = self.support.with_env(seen.env)
        self.assertFalse(unread.has_access('read'))
        # Not through ``write``: ``liwan_core`` keeps this field of a contact from an account administrator.
        self.assertEqual(seen._liwan_dropped_support({'user_id': admin.id}), unread)
        seen._liwan_unfollow_support(unread)
        self.assertNotIn(self.support.partner_id, contact.message_partner_ids)
        seen._message_auto_subscribe({'user_id': self.support.id})
        self.assertNotIn(self.support.partner_id, contact.message_partner_ids)
