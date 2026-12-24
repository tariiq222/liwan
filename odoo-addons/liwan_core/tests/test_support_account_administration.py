# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import AccessError
from odoo.fields import Command
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_core.models.access_service import (
    ACCOUNT_ADMINISTRATION_PERMISSIONS,
    SUPPORT_ROLE,
    LiwanAccessRule,
)

REFUSAL = ('support_cannot_manage_accounts', 403)


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestSupportAccountAdministration(TransactionCase):
    """Vendor support reads the customer's users and roles; it adds no person and changes no account or role."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.service = cls.env['liwan.access.service']
        cls.support = new_test_user(cls.env, login='accounts_support', groups='liwan_core.group_vendor_support')
        cls.person = new_test_user(cls.env, login='accounts_person', groups='base.group_user')
        cls.role = cls.env['liwan.access.role'].create({'name_ar': 'دور لا يغيّره الدعم', 'company_id': cls.company.id})
        cls.assignment = cls.env['liwan.access.assignment'].create({
            'user_id': cls.person.id, 'role_id': cls.role.id, 'company_id': cls.company.id,
        })

    def assert_refused(self, call, label=None):
        with self.assertRaises(LiwanAccessRule) as caught:
            call()
        self.assertEqual((caught.exception.code, caught.exception.status), REFUSAL, label)
        self.assertNotEqual(caught.exception.message, caught.exception.code)

    def test_the_support_role_reads_and_holds_no_account_administration(self):
        keys = self.service._liwan_builtin_role_grants()[SUPPORT_ROLE]
        self.assertFalse(keys & ACCOUNT_ADMINISTRATION_PERMISSIONS)
        self.assertLessEqual({'access.users.read', 'access.roles.read', 'access.audit.read'}, keys)
        stored = set(self.env.ref(SUPPORT_ROLE).permission_ids.mapped('key'))
        self.assertFalse(stored & ACCOUNT_ADMINISTRATION_PERMISSIONS)

    def test_every_account_operation_refuses_support_whatever_it_carries_even_in_sudo(self):
        self.patch(type(self.service), '_liwan_has_capability', lambda *args, **kwargs: True)
        assignments = [{'role_id': self.role.id, 'company_id': self.company.id}]
        version = self.service._liwan_user_version(self.person)
        policy = self.service._liwan_branch_policy_version()
        operations = {
            '_liwan_invite_account': ('Invitee', 'invitee@example.com', assignments),
            '_liwan_resend_invitation': (self.person, version),
            '_liwan_change_invitation_login': (self.person, 'other@example.com', version),
            '_liwan_cancel_invitation': (self.person, version),
            '_liwan_replace_assignments': (self.person, assignments, version),
            '_liwan_send_reset_link': (self.person, version),
            '_liwan_reset_second_step': (self.person, version),
            '_liwan_forget_devices': (self.person,),
            '_liwan_disable_user': (self.person, version),
            '_liwan_reactivate_user': (self.person, version),
            '_liwan_add_membership': (self.person.login, []),
            '_liwan_replace_membership_roles': (self.person.id, assignments, 'x'),
            '_liwan_remove_membership': (self.person.id,),
            '_liwan_update_user_branch_access': (self.person, 'x', []),
            '_liwan_update_branch_policy': (policy, 'isolated', []),
            '_liwan_apply_branch_preset': (policy, 'group_of_companies'),
            '_liwan_set_self_grant_policy': ('x', 'allowed'),
            '_liwan_set_branch_strict': ('sensitive_probe', True),
        }
        support = self.service.with_user(self.support)
        for service in (support, support.sudo()):
            for name, arguments in operations.items():
                with self.subTest(operation=name, sudo=service.env.su):
                    self.assert_refused(lambda: getattr(service, name)(*arguments), name)

    def test_the_generic_orm_refuses_support_on_roles_and_assignments(self):
        Role = self.env['liwan.access.role'].with_user(self.support)
        Assignment = self.env['liwan.access.assignment'].with_user(self.support)
        employee = self.env.ref('liwan_core.role_employee')
        for call in (
            lambda: Role.create({'name_ar': 'دور جديد'}),
            lambda: self.role.with_user(self.support).write({'description': 'Changed'}),
            lambda: employee.with_user(self.support).write({'description': 'Changed'}),
            lambda: self.role.with_user(self.support).unlink(),
            lambda: Assignment.create({
                'user_id': self.person.id, 'role_id': employee.id, 'company_id': self.company.id,
            }),
            lambda: self.assignment.with_user(self.support).write({'role_id': employee.id}),
            lambda: self.assignment.with_user(self.support).unlink(),
            lambda: self.company.with_user(self.support).write({'user_ids': [Command.link(self.person.id)]}),
        ):
            self.assert_refused(call)

    def test_the_generic_orm_refuses_support_on_accounts_other_than_its_own(self):
        person = self.person.with_user(self.support)
        group = self.env.ref('liwan_core.group_access_admin')
        for call in (
            lambda: self.env['res.users'].with_user(self.support).create({'name': 'New', 'login': 'new@example.com'}),
            lambda: person.write({'active': False}),
            lambda: person.write({'password': 'another_password_123'}),
            lambda: person.write({'group_ids': [Command.link(group.id)]}),
            lambda: person.write({'company_ids': [Command.set(self.company.ids)]}),
            person.unlink,
        ):
            with self.assertRaisesRegex(AccessError, 'use_protected_liwan_access_operation'):
                call()
        self.assert_refused(lambda: person._liwan_access_write({'name': 'Changed'}, 'access.users.grant'))
        own = self.support.with_user(self.support)
        own.write({'tz': 'Asia/Riyadh'})
        self.assertEqual(own.tz, 'Asia/Riyadh')
        with self.assertRaisesRegex(AccessError, 'use_protected_liwan_access_operation'):
            own.write({'group_ids': [Command.link(group.id)]})

    def test_support_changes_no_sign_in_email_through_the_contact(self):
        self.person.partner_id.email = 'accounts_person@example.com'
        contact = self.env['res.partner'].create({'name': 'Contact', 'email': 'contact@example.com'})
        partner = self.person.partner_id.with_user(self.support)
        for target in (partner, partner.sudo()):
            for email in ('redirected@example.com', False):
                with self.subTest(sudo=target.env.su, email=email):
                    self.assert_refused(lambda: target.write({'email': email}))
        # An unchanged address, a contact without an account and the support account's own contact pass.
        partner.sudo().write({'email': 'accounts_person@example.com'})
        contact.with_user(self.support).sudo().write({'email': 'moved@example.com'})
        self.support.partner_id.with_user(self.support).sudo().write({'email': 'support@example.com'})
        self.assertEqual((contact.email, self.support.email), ('moved@example.com', 'support@example.com'))
        administrator = new_test_user(self.env, login='accounts_admin', groups='base.group_user')
        self.env['liwan.access.assignment'].create({
            'user_id': administrator.id, 'role_id': self.env.ref('liwan_core.role_system_admin').id,
            'company_id': self.company.id,
        })
        self.person.partner_id.with_user(administrator).sudo().write({'email': 'changed@example.com'})
        self.assertEqual(self.person.email, 'changed@example.com')

    def test_support_creates_a_company_and_its_machine_accounts_follow(self):
        machine_group = self.env['res.groups'].create({'name': 'Support test machine'})
        machine = self.env['res.users'].create({
            'name': 'Machine', 'login': 'accounts_machine', 'group_ids': [Command.set(machine_group.ids)],
        })
        company = self.env['res.company'].with_user(self.support).create({'name': 'Created by support'})
        machine.with_user(self.support).write({'company_ids': [Command.link(company.id)]})
        self.assertIn(company.id, machine.company_ids.ids)
        with self.assertRaisesRegex(AccessError, 'use_protected_liwan_access_operation'):
            machine.with_user(self.support).write({'group_ids': [Command.link(self.env.ref('base.group_user').id)]})

    def test_the_system_and_the_people_of_the_customer_pass(self):
        for service in (self.service, self.service.with_user(self.person)):
            service._liwan_require_account_administrator()
        # Support still forgets the remembered devices of its own account.
        self.service.with_user(self.support)._liwan_forget_devices(self.support)
        administrator = new_test_user(self.env, login='accounts_odoo_admin', groups='base.group_system')
        self.person.with_user(administrator).write({'name': 'Renamed by an Odoo administrator'})
        self.assertEqual(self.person.name, 'Renamed by an Odoo administrator')
