# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install', 'liwan')
class TestHrExpenseBranchStrictness(TransactionCase):
    """A branch is closed to the expense capabilities of its parent while the HR scope is strict."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.parent = cls.env.company
        cls.branch = cls.env['res.company'].create({'name': 'Strict expense branch', 'parent_id': cls.parent.id})
        cls.admin = new_test_user(
            cls.env, login='exp_branch_admin', groups='base.group_user', company_id=cls.parent.id,
            company_ids=[Command.set((cls.parent | cls.branch).ids)])
        cls.officer = new_test_user(
            cls.env, login='exp_branch_officer', groups='base.group_user', company_id=cls.parent.id,
            company_ids=[Command.set((cls.parent | cls.branch).ids)])
        for user, xmlid in ((cls.admin, 'liwan_core.role_system_admin'), (cls.officer, 'liwan_hr.role_expense_officer'),
                            (cls.officer, 'liwan_hr.role_hr_manager')):
            cls.env['liwan.access.assignment'].create({'user_id': user.id, 'company_id': cls.parent.id, 'role_id': cls.env.ref(xmlid).id})
        cls.service = cls.env['liwan.access.service'].with_user(cls.admin).with_context(allowed_company_ids=[cls.parent.id, cls.branch.id])
        policy = cls.service._liwan_branch_policy()
        cls.service._liwan_update_branch_policy(policy['version'], 'inherited', [{'id': cls.branch.id, 'inherit': True, 'role_ids': [cls.env.ref(x).id for x in ('liwan_hr.role_expense_officer', 'liwan_hr.role_hr_manager')]}])

    def capability(self, key):
        return self.service._liwan_has_capability(self.officer, key, company=self.branch)

    def test_a_strict_hr_scope_closes_the_branch_to_the_expense_capabilities(self):
        keys = ('hr.expenses.approve', 'hr.expenses.post', 'hr.custody.manage')
        self.assertTrue(all(self.capability(key) for key in keys))
        self.service.with_user(self.officer)._liwan_set_branch_strict('hr', True)
        self.assertFalse(any(self.capability(key) for key in keys))
