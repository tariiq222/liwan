# Part of Odoo. See LICENSE file for full copyright and licensing details.
from contextlib import closing
from datetime import timedelta

from odoo.fields import Command
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_core.models.protected_write import marked

KIND = 'support.approval_settings_changed'
ACCOUNT_KIND = 'employee.archived_access_kept'
UNOWNED_KIND = 'support.work_unowned'
PROBE = 'ir.filters'


@tagged('post_install', '-at_install', 'liwan')
class TestSupportApprovalNotification(TransactionCase):
    """A stock model plays the approval setting that support changes while the customer allows it."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.ref('liwan_platform.tenant_profile').root_company_id
        cls.branch = cls.env['res.company'].create({'name': 'Support bell branch', 'parent_id': cls.company.id})
        cls.system_role = cls.env.ref('liwan_core.role_system_admin')
        cls.employee_role = cls.env.ref('liwan_core.role_employee')
        cls.admin = cls._user('support_bell_admin', cls.system_role)
        cls.second_admin = cls._user('support_bell_second', cls.system_role)
        cls.employee = cls._user('support_bell_employee', cls.employee_role)
        # Homed in the branch: one administers access in the root, the other only in the branch.
        cls.guest_admin = cls._user('support_bell_guest', cls.system_role, home=cls.branch)
        cls.branch_admin = cls._user('support_bell_branch', cls.system_role, home=cls.branch, company=cls.branch)
        cls.support = new_test_user(
            cls.env, login='support_bell_vendor', groups='liwan_core.group_vendor_support',
            company_id=cls.company.id, company_ids=[Command.set((cls.company | cls.branch).ids)],
        )
        cls.administrators = cls.admin | cls.second_admin | cls.guest_admin
        cls.setting = cls.env[PROBE].create({'name': 'Limit', 'model_id': 'res.partner'})
        cls.company.liwan_support_approval_settings = True

    @classmethod
    def _user(cls, login, role, home=None, company=None):
        user = new_test_user(
            cls.env, login=login, groups='liwan_core.group_employee', company_id=(home or cls.company).id,
            company_ids=[Command.set((cls.company | cls.branch).ids)],
        )
        cls.env['liwan.access.assignment'].create({
            'user_id': user.id, 'role_id': role.id, 'company_id': (company or cls.company).id,
        })
        return user

    def setUp(self):
        super().setUp()
        self.patch(type(self.env[PROBE]), '_liwan_approval_fields', frozenset({'name', 'is_default'}))

    def _change(self, vals, user=None, su=True, company=None):
        env = self.env(user=(user or self.support).id, su=su, context={'allowed_company_ids': (company or self.company).ids})
        self.setting.with_env(env).write(vals)

    def _new_request(self):
        """The next change belongs to another request: the cursor's clock stands still for a whole transaction."""
        self.patch(self.env.cr, '_now', self.env.cr.now() + timedelta(seconds=1))

    def _bell(self, user, kind=KIND):
        items = self.env['liwan.notify.service'].with_user(user)._liwan_list(50)['items']
        return [item for item in items if item['kind'] == kind]

    def test_each_administrator_gets_one_bell_per_request(self):
        self._change({'name': 'Raised', 'is_default': True})
        self._change({'name': 'Raised again'})
        for user in self.administrators:
            with self.subTest(user=user.login):
                items = self._bell(user)
                self.assertEqual(len(items), 1)
                self.assertIn('سجل الوصول', items[0]['title'])
                self.assertFalse(items[0]['is_read'])
        self._new_request()
        self._change({'name': 'Later'})
        self.assertEqual([len(self._bell(user)) for user in self.administrators], [2, 2, 2])

    def test_the_administrators_hear_of_work_nobody_took_over(self):
        self.env['liwan.access.service']._liwan_tell_root_administrators(UNOWNED_KIND, 'Two leads wait')
        for user in self.administrators:
            self.assertEqual([item['title'] for item in self._bell(user, UNOWNED_KIND)], ['Two leads wait'], user.login)
        for user in (self.employee, self.branch_admin, self.support):
            self.assertFalse(self._bell(user, UNOWNED_KIND), user.login)

    def test_no_bell_for_support_or_an_ordinary_user(self):
        self._change({'name': 'Raised'})
        for user in (self.support, self.employee, self.branch_admin):
            with self.subTest(user=user.login):
                self.assertEqual(self._bell(user), [])
        rows = self.env['mail.message'].search([('liwan_notification_kind', '=', KIND)])
        self.assertEqual(rows.notified_partner_ids, self.administrators.partner_id)

    def test_a_change_from_a_branch_reaches_the_root_administrators(self):
        for su in (False, True):
            with self.subTest(sudo=su):
                self._new_request()
                self._change({'name': f'From the branch {su}'}, su=su, company=self.branch)
        self.assertEqual([len(self._bell(user)) for user in self.administrators], [2, 2, 2])
        self.assertEqual(self._bell(self.branch_admin), [])

    def test_an_account_support_leaves_open_rings_the_same_administrators(self):
        for su in (False, True):
            with self.subTest(sudo=su):
                self._new_request()
                env = self.env(user=self.support.id, su=su, context={'allowed_company_ids': self.branch.ids})
                # Two employees archived in one request ring once.
                for user in (self.employee, self.branch_admin):
                    env['liwan.access.service']._liwan_support_kept_account(user.with_env(env))
        for user in self.administrators:
            items = self._bell(user, ACCOUNT_KIND)
            self.assertEqual(len(items), 2)
            self.assertIn('سجل الوصول', items[0]['title'])
        for user in (self.support, self.employee, self.branch_admin):
            self.assertEqual(self._bell(user, ACCOUNT_KIND), [])
        self.assertEqual(self._bell(self.admin), [])

    def test_the_customers_own_change_rings_nobody(self):
        self._change({'name': 'By the administrator'}, user=self.admin)
        self.assertEqual(self._bell(self.second_admin), [])

    def test_an_archived_administrator_is_not_told_and_a_former_one_no_longer_sees_the_row(self):
        self.second_admin.active = False
        self._change({'name': 'Raised'})
        self.assertEqual(len(self._bell(self.admin)), 1)
        rows = self.env['mail.message'].search([('liwan_notification_kind', '=', KIND)])
        self.assertNotIn(self.second_admin.partner_id, rows.notified_partner_ids)
        self.env['liwan.access.service']._liwan_replace_assignments(
            self.admin, [{'role_id': self.employee_role.id, 'company_id': self.company.id}],
        )
        self.assertEqual(self._bell(self.admin), [])

    def test_a_bell_taken_back_with_its_change_rings_again_and_keeps_the_marks_of_the_caller(self):
        with closing(self.env.cr.savepoint()):
            self._change({'name': 'Taken back'})
        self.env.invalidate_all()
        self.assertEqual(self._bell(self.admin), [])
        with marked(self.env, {'support_bell.marker': {1}}):
            self._change({'name': 'Kept'})
            self.assertEqual(self.env.cr.precommit.data.get('support_bell.marker'), {1})
        self.assertEqual(len(self._bell(self.admin)), 1)
