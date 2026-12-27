# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.fields import Command
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestSupportSeats(TransactionCase):
    """Vendor support moves no seat of a person or a branch; the settle still does, whoever's request made it run."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.support = new_test_user(cls.env, login='seats_support', groups='liwan_core.group_vendor_support')
        cls.person = new_test_user(cls.env, login='seats_person', groups='base.group_user')
        # A second access administrator: the seat check must not answer for the person before the fence does.
        administrator = new_test_user(cls.env, login='seats_admin', groups='base.group_user')
        cls.env['liwan.access.assignment'].create({
            'user_id': administrator.id, 'role_id': cls.env.ref('liwan_core.role_system_admin').id,
            'company_id': cls.env.company.id,
        })
        cls.company = cls.env['res.company'].create({'name': 'Seats branch', 'parent_id': cls.env.company.id})
        cls.branch = cls.env['liwan.tenant.branch'].create({
            'branch_uid': 'seats-branch', 'company_id': cls.company.id, 'operation_id': 'seats-test',
        })
        # Support reaches the branch, so the fence and not a record rule is what refuses it, sudo or not.
        cls.support.company_ids = [Command.link(cls.company.id)]

    def assert_refused(self, call):
        with self.assertRaises(LiwanAccessRule) as caught:
            call()
        self.assertEqual((caught.exception.code, caught.exception.status), ('forbidden', 403))

    def seats(self):
        return (
            self.branch.read_only, self.branch.seat_choice, self.branch.restore_priority,
            self.person.liwan_read_only, self.person.liwan_seat_priority,
        )

    def test_support_writes_no_seat(self):
        # Whatever it carries: the seat service's own administrator check would otherwise answer the same refusal.
        self.patch(type(self.env['liwan.access.service']), '_liwan_has_capability', lambda *args, **kwargs: True)
        before = self.seats()
        for su in (False, True):
            env = self.env(user=self.support.id, su=su)
            branch, person = self.branch.with_env(env), self.person.with_env(env)
            for call in (
                lambda: branch.write({'read_only': True}),
                lambda: branch.write({'seat_choice': 'customer'}),
                lambda: branch.write({'restore_priority': 3}),
                lambda: person.write({'liwan_read_only': True}),
                lambda: person.write({'liwan_seat_priority': 3}),
                lambda: env['liwan.entitlement.service']._liwan_set_branch_seat(self.company.id, read_only=True),
            ):
                with self.subTest(sudo=su):
                    self.assert_refused(call)
                    self.assertEqual(self.seats(), before)
        customer = self.env(user=self.person.id, su=True)
        self.branch.with_env(customer).write({'read_only': True, 'restore_priority': 3})
        self.assertEqual((self.branch.read_only, self.branch.restore_priority), (True, 3))

    def test_the_settle_moves_seats_inside_a_support_request(self):
        service = self.env['liwan.entitlement.service'].with_user(self.support)
        service._liwan_apply_flags(self.branch, {'read_only': True, 'seat_choice': 'customer'})
        service._liwan_apply_flags(self.person, {'liwan_read_only': True, 'liwan_seat_choice': 'customer'})
        self.assertTrue(self.branch.read_only and self.person.liwan_read_only)

    def test_support_adds_a_branch(self):
        company = self.env['res.company'].create({'name': 'Seats new branch', 'parent_id': self.env.company.id})
        branch = self.env['liwan.tenant.branch'].with_user(self.support).sudo().create({
            'branch_uid': 'seats-new', 'company_id': company.id, 'operation_id': 'seats-test',
        })
        self.assertFalse(branch.read_only)
