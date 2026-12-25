# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.fields import Command
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install', 'liwan')
class TestTaskNotificationRecipients(TransactionCase):
    """A recipient is a member of the company the request acts in, wherever the person is homed."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        root = cls.env.company
        cls.branch_a = cls.env['res.company'].create({'name': 'Recipients branch A', 'parent_id': root.id})
        cls.branch_b = cls.env['res.company'].create({'name': 'Recipients branch B', 'parent_id': root.id})
        cls.visitor = new_test_user(
            cls.env, login='recipient_visitor', groups='liwan_core.group_employee',
            company_id=cls.branch_a.id, company_ids=[Command.set([cls.branch_a.id, cls.branch_b.id])],
        )
        cls.native = new_test_user(
            cls.env, login='recipient_native', groups='liwan_core.group_employee',
            company_id=cls.branch_b.id, company_ids=[Command.set([cls.branch_b.id])],
        )
        cls.stranger = new_test_user(
            cls.env, login='recipient_stranger', groups='liwan_core.group_employee',
            company_id=cls.branch_a.id, company_ids=[Command.set([cls.branch_a.id])],
        )

    def test_a_member_of_the_request_company_homed_elsewhere_is_kept(self):
        users = self.visitor | self.native | self.stranger
        recipients = self.env['project.task'].with_company(self.branch_b)._liwan_internal_users(users)
        self.assertEqual(recipients, self.visitor | self.native)

    def _bells(self, task):
        return self.env['mail.message'].search([('liwan_task_id', '=', task.id), ('liwan_notification', '=', True)])

    def test_support_named_on_a_task_gets_no_bell(self):
        support = new_test_user(
            self.env, login='recipient_support', groups='liwan_core.group_vendor_support',
            company_id=self.env.company.id, company_ids=[Command.set([self.env.company.id, self.branch_b.id])],
        )
        # The administrator of a branch reads only the accounts homed there, so the root-homed support is hidden from them.
        admin = new_test_user(
            self.env, login='recipient_branch_admin', groups='liwan_core.group_employee',
            company_id=self.branch_b.id, company_ids=[Command.set([self.branch_b.id])],
        )
        self.env['liwan.access.assignment'].create({
            'user_id': admin.id, 'role_id': self.env.ref('liwan_core.role_system_admin').id, 'company_id': self.branch_b.id,
        })
        self.assertFalse(support.with_user(admin).with_company(self.branch_b).has_access('read'))
        project = self.env['project.project'].with_company(self.branch_b).create({
            'name': 'Branch project', 'company_id': self.branch_b.id, 'privacy_visibility': 'employees',
        })
        for actor in (self.env.user, admin):
            for named, told in ((support | self.native, self.native), (support, self.env['res.users'])):
                with self.subTest(actor=actor.login, named=named.mapped('login')):
                    task = self.env['project.task'].with_company(self.branch_b).create({
                        'name': 'Named', 'project_id': project.id, 'company_id': self.branch_b.id,
                    })
                    task.with_user(actor).with_company(self.branch_b)._liwan_emit_assignment_notifications(
                        named.with_user(actor).with_company(self.branch_b),
                    )
                    self.assertEqual(self._bells(task).partner_ids, told.partner_id)

    def test_support_among_the_assignees_or_the_mentioned_hears_no_comment(self):
        support = new_test_user(self.env, login='recipient_support_talk', groups='liwan_core.group_vendor_support')
        person = new_test_user(self.env, login='recipient_talk', groups='liwan_core.group_employee')
        project = self.env['project.project'].create({'name': 'Talk', 'privacy_visibility': 'employees'})
        task = self.env['project.task'].create({
            'name': 'Talk task', 'project_id': project.id, 'user_ids': [Command.set((support | person).ids)],
        })
        task.with_context(liwan_mention_user_ids=support.ids).message_post(body='Hello', message_type='comment')
        bells = self._bells(task)
        self.assertEqual(bells.partner_ids, person.partner_id)
        self.assertEqual(set(bells.mapped('liwan_notification_kind')), {'assignment', 'comment'})
