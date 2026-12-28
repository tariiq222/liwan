# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

from .common import LiwanHrCase, set_hr_feature
from odoo.addons.liwan_hr.models.audit_event import NON_PAYROLL_MODELS

SETTINGS = '/api/v1/hr/expenses/settings'
CATEGORIES = '/api/v1/hr/expenses/categories'
SETTINGS_KEYS = {
    'claim_approval', 'claim_threshold', 'process', 'receipt_required', 'receipt_threshold', 'custody',
    'custody_limit_per_employee', 'currency', 'revision',
}
CATEGORY_KEYS = {'id', 'name', 'active', 'sequence', 'requires_receipt', 'finance', 'revision'}
EXPENSE_KEYS = ('hr.expenses.submit', 'hr.expenses.approve', 'hr.expenses.post', 'hr.expenses.config', 'hr.custody.manage')
ROUTES = (
    ('GET', SETTINGS), ('PATCH', SETTINGS), ('GET', CATEGORIES), ('POST', CATEGORIES), ('PATCH', f'{CATEGORIES}/1'),
)


@tagged('post_install', '-at_install', 'liwan')
class TestHrExpenseFoundation(LiwanHrCase):
    """Expense settings and categories: who may read and change them, the switch rules, the audit and the feature lock."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.worker = cls._user('exp_worker', ['liwan_core.role_employee'])
        cls.hr = cls._user('exp_hr', ['liwan_core.role_employee', 'liwan_hr.role_hr_manager'])
        cls.officer = cls._user('exp_officer', ['liwan_core.role_employee', 'liwan_hr.role_expense_officer'])
        cls.nothing = new_test_user(cls.env, login='exp_nothing', password='exp_nothing_pass_123', groups='base.group_user')

    @classmethod
    def _user(cls, login, roles):
        user = new_test_user(cls.env, login=login, password=f'{login}_pass_123', name=login, groups='base.group_user')
        cls.env['liwan.access.service']._liwan_replace_assignments(user, [
            {'role_id': cls.env.ref(role).id, 'company_id': cls.company.id} for role in roles
        ])
        return user

    def call(self, user, method, path, body=None):
        self.authenticate(user.login, f'{user.login}_pass_123')
        return self.api(method, path, json=body)

    def assert_status(self, res, status, code=None):
        self.assertEqual(res.status_code, status, res.text)
        if code:
            self.assertEqual(res.json()['code'], code, res.text)
        return res

    def holds(self, user, key):
        return self.env['liwan.access.service']._liwan_has_capability(user, key, company=self.company)

    def settings_row(self):
        return self.env['liwan.hr.expense.settings'].search([('company_id', '=', self.company.id)])

    def patch_settings(self, user=None, **fields):
        return self.call(user or self.hr, 'PATCH', SETTINGS, {**fields, 'revision': self.settings_row().revision or 0})

    # --- capabilities -----------------------------------------------------------------------------------

    def test_the_built_in_roles_hold_the_expense_capabilities_they_are_meant_to(self):
        self.assertEqual([self.holds(self.worker, key) for key in EXPENSE_KEYS], [True, False, False, False, False])
        self.assertEqual([self.holds(self.hr, key) for key in EXPENSE_KEYS], [True, True, False, True, False])
        self.assertEqual([self.holds(self.officer, key) for key in EXPENSE_KEYS], [True, False, True, False, True])
        self.assertEqual([self.holds(self.nothing, key) for key in EXPENSE_KEYS], [False] * 5)
        support = new_test_user(self.env, login='exp_support', groups='liwan_core.group_vendor_support')
        self.assertEqual([self.holds(support, key) for key in EXPENSE_KEYS], [False, True, True, True, True])

    def test_every_expense_capability_has_a_group_that_implies_nothing(self):
        for key in EXPENSE_KEYS:
            permission = self.env['liwan.access.permission'].search([('key', '=', key)])
            group = self.env.ref(permission.group_xmlid)
            self.assertFalse(group.implied_ids, key)
            self.assertEqual(permission.dependency_ids.mapped('key'), ['hr.employees.read'], key)

    # --- settings ----------------------------------------------------------------------------------------

    def test_the_company_starts_with_the_default_policy_and_the_seeded_categories(self):
        body = self.assert_status(self.call(self.worker, 'GET', SETTINGS), 200).json()
        self.assertEqual(set(body), SETTINGS_KEYS)
        self.assertEqual(
            {name: body[name] for name in ('claim_approval', 'receipt_required', 'custody', 'claim_threshold', 'process')},
            {'claim_approval': 'manager', 'receipt_required': 'always', 'custody': 'off', 'claim_threshold': None, 'process': None},
        )
        self.assertEqual(body['revision'], 1)
        self.assertEqual(body['currency'], self.company.currency_id.name)
        categories = self.env['liwan.hr.expense.category'].search([('company_id', '=', self.company.id)])
        self.assertEqual(set(categories.mapped('code')), {
            'travel', 'accommodation', 'meals', 'transport', 'fuel', 'supplies', 'communications', 'other',
        })

    def test_only_expense_users_read_the_policy_and_only_the_config_holder_changes_it(self):
        self.assert_status(self.call(self.officer, 'GET', SETTINGS), 200)
        self.assert_status(self.call(self.nothing, 'GET', SETTINGS), 403, 'forbidden')
        self.assert_status(self.patch_settings(self.worker, receipt_required='off'), 403, 'forbidden')
        self.assert_status(self.patch_settings(self.officer, receipt_required='off'), 403, 'forbidden')
        saved = self.assert_status(self.patch_settings(receipt_required='off', claim_threshold=12500.75), 200).json()
        self.assertEqual((saved['receipt_required'], saved['claim_threshold'], saved['revision']), ('off', 12500.75, 2))
        self.assertEqual(self.settings_row().claim_threshold, 12500.75)
        self.assertEqual(self.assert_status(self.call(self.worker, 'GET', SETTINGS), 200).json(), saved)

    def test_a_save_carries_the_revision_it_read(self):
        current = self.assert_status(self.call(self.hr, 'GET', SETTINGS), 200).json()
        body = {'receipt_required': 'off', 'revision': current['revision']}
        self.assert_status(self.call(self.hr, 'PATCH', SETTINGS, body), 200)
        self.assert_status(self.call(self.hr, 'PATCH', SETTINGS, body), 409, 'conflict')

    def test_a_company_without_a_row_reads_revision_zero_and_the_first_save_creates_it(self):
        self.settings_row().unlink()
        body = self.assert_status(self.call(self.hr, 'GET', SETTINGS), 200).json()
        self.assertEqual((body['revision'], body['claim_approval']), (0, 'manager'))
        saved = self.assert_status(self.call(self.hr, 'PATCH', SETTINGS, {'claim_approval': 'off', 'revision': 0}), 200).json()
        self.assertEqual((saved['revision'], saved['claim_approval']), (1, 'off'))
        self.assertEqual(len(self.settings_row()), 1)

    def test_the_policy_values_are_validated(self):
        for body in (
            {'claim_approval': 'sometimes'}, {'receipt_required': 'maybe'}, {'custody': 'yes'},
            {'claim_threshold': -1}, {'claim_threshold': 0}, {'custody_limit_per_employee': '10'},
            {'process_id': 'x'}, {'unknown': 1}, {},
        ):
            with self.subTest(body=body):
                self.assert_status(self.patch_settings(**body), 422, 'invalid')
        self.assert_status(self.call(self.hr, 'PATCH', SETTINGS, {'receipt_required': 'off', 'revision': -1}), 422, 'invalid')

    def test_a_receipt_policy_above_an_amount_needs_the_amount(self):
        self.assert_status(self.patch_settings(receipt_required='above_amount'), 422, 'invalid')
        saved = self.assert_status(self.patch_settings(receipt_required='above_amount', receipt_threshold=100), 200).json()
        self.assertEqual((saved['receipt_required'], saved['receipt_threshold']), ('above_amount', 100))
        self.assert_status(self.patch_settings(receipt_threshold=None), 422, 'invalid')

    def test_a_threshold_set_to_null_clears_it(self):
        self.assert_status(self.patch_settings(claim_threshold=500, custody_limit_per_employee=900), 200)
        saved = self.assert_status(self.patch_settings(claim_threshold=None), 200).json()
        self.assertEqual((saved['claim_threshold'], saved['custody_limit_per_employee']), (None, 900))

    def test_the_process_mode_needs_a_published_process_of_this_company(self):
        self.assert_status(self.patch_settings(claim_approval='process'), 422, 'process_required')
        self.assert_status(self.patch_settings(claim_approval='process', process_id=999999), 422, 'process_required')
        process = self.env['liwan.operation.process'].create({
            'name': 'Expense approval', 'execution_kind': 'hr_expense_claim', 'company_id': self.company.id,
        })
        process.write({'state': 'published'})
        saved = self.assert_status(self.patch_settings(claim_approval='process', process_id=process.id), 200).json()
        self.assertEqual(saved['process'], {'id': process.id, 'name': 'Expense approval'})
        other_kind = self.env['liwan.operation.process'].create({
            'name': 'Leave look-alike', 'execution_kind': 'hr_leave', 'company_id': self.company.id,
        })
        other_kind.write({'state': 'published'})
        self.assert_status(self.patch_settings(claim_approval='process', process_id=other_kind.id), 422, 'process_required')

    def test_custody_needs_the_finance_application_and_cannot_close_over_open_custody(self):
        service = self.env['liwan.entitlement.service']
        set_hr_feature(self, 'hr.expenses', True)
        if service._liwan_feature_registered('finance.enabled'):
            set_hr_feature(self, 'finance.enabled', False)
        self.assert_status(self.patch_settings(custody='on'), 422, 'finance_required')
        if not service._liwan_feature_registered('finance.enabled'):
            self.settings_row().write({'custody': 'on'})
        else:
            set_hr_feature(self, 'finance.enabled', True)
            self.assert_status(self.patch_settings(custody='on', custody_limit_per_employee=1000), 200)
        employee = self.env['hr.employee'].create({'name': 'Custody holder', 'company_id': self.company.id})
        custody = self.env['liwan.hr.custody'].create({'employee_id': employee.id, 'amount': 100, 'purpose': 'Trip'})
        self.assert_status(self.patch_settings(custody='off'), 409, 'custody_open')
        custody.write({'state': 'cancelled'})
        self.assert_status(self.patch_settings(custody='off'), 200)

    def test_the_custody_switch_counts_open_custody_the_caller_cannot_read(self):
        self.settings_row().write({'custody': 'on'})
        employee = self.env['hr.employee'].create({'name': 'Custody of a colleague', 'company_id': self.company.id})
        custody = self.env['liwan.hr.custody'].create({'employee_id': employee.id, 'amount': 100, 'purpose': 'Trip'})
        role = self.env['liwan.access.role'].with_company(self.company).create({
            'key': 'exp_config_submit', 'name_ar': 'exp_config_submit', 'name_en': 'exp_config_submit', 'type': 'custom',
            'permission_ids': [Command.set(self.env['liwan.access.permission'].search([
                ('key', 'in', ['hr.employees.read', 'hr.expenses.submit', 'hr.expenses.config']),
            ]).ids)],
        })
        user = new_test_user(self.env, login='exp_config_submit', password='exp_config_submit_pass_123', groups='base.group_user')
        self.env['liwan.access.service']._liwan_replace_assignments(user, [{'role_id': role.id, 'company_id': self.company.id}])
        self.assertFalse(self.env['liwan.hr.custody'].with_user(user).search_count([('id', '=', custody.id)]))
        self.assert_status(self.patch_settings(user, custody='off'), 409, 'custody_open')
        self.assertEqual(self.settings_row().custody, 'on')
        custody.write({'state': 'cancelled'})
        self.assert_status(self.patch_settings(user, custody='off'), 200)

    def test_custody_settings_are_refused_when_the_tenant_does_not_hold_expenses(self):
        set_hr_feature(self, 'hr.expenses', False)
        self.assert_status(self.patch_settings(custody='on'), 403, 'feature_not_included')

    def test_a_policy_change_is_audited_for_its_owner_only(self):
        self.assert_status(self.patch_settings(receipt_required='off'), 200)
        events = self.env['liwan.hr.audit.event'].search([
            ('company_id', '=', self.company.id), ('action', '=', 'expense_settings_changed'),
        ])
        self.assertEqual(len(events), 1)
        self.assertEqual(events.change_ids.mapped('field_name'), ['receipt_required'])
        self.assertEqual((events.change_ids.old_value, events.change_ids.new_value), ('always', 'off'))
        self.assertIn('liwan.hr.expense.settings', NON_PAYROLL_MODELS)
        self.assertIn('liwan.hr.expense.category', NON_PAYROLL_MODELS)

    def test_a_new_branch_copies_the_parent_policy_but_not_its_process(self):
        self.settings_row().write({'claim_approval': 'process', 'receipt_required': 'off', 'claim_threshold': 300})
        branch = self.env['res.company'].create({'name': 'Expense branch', 'parent_id': self.company.id})
        row = self.env['liwan.hr.expense.settings'].search([('company_id', '=', branch.id)])
        self.assertEqual(
            (row.claim_approval, row.receipt_required, row.claim_threshold, row.process_id.id),
            ('manager', 'off', 300, False),
        )
        self.assertEqual(
            set(self.env['liwan.hr.expense.category'].search([('company_id', '=', branch.id)]).mapped('code')),
            set(self.env['liwan.hr.expense.category'].search([('company_id', '=', self.company.id)]).mapped('code')),
        )

    def test_provisioning_never_duplicates_a_row_or_a_category(self):
        self.company._liwan_ensure_expenses()
        self.assertEqual(len(self.settings_row()), 1)
        categories = self.env['liwan.hr.expense.category'].search([('company_id', '=', self.company.id)])
        self.assertEqual(len(categories), len(set(categories.mapped('code'))))

    # --- categories --------------------------------------------------------------------------------------

    def test_every_expense_user_lists_the_categories_and_the_config_holder_manages_them(self):
        for user in (self.worker, self.hr, self.officer):
            body = self.assert_status(self.call(user, 'GET', CATEGORIES), 200).json()
            self.assertEqual(set(body), {'items', 'total'})
            self.assertEqual(body['total'], len(body['items']))
            self.assertEqual(set(body['items'][0]), CATEGORY_KEYS)
        self.assert_status(self.call(self.nothing, 'GET', CATEGORIES), 403, 'forbidden')
        self.assert_status(self.call(self.worker, 'POST', CATEGORIES, {'name': 'Gifts'}), 403, 'forbidden')
        created = self.assert_status(self.call(self.hr, 'POST', CATEGORIES, {'name': ' Gifts ', 'requires_receipt': True}), 201).json()
        self.assertEqual((created['name'], created['requires_receipt'], created['revision']), ('Gifts', True, 1))
        # Only the finance bridge shows the accounts, and a new category has none.
        self.assertIn(created['finance'], (None, {'account': None, 'analytic_account': None}))
        self.assert_status(self.call(self.hr, 'POST', CATEGORIES, {'name': 'Gifts'}), 409, 'conflict')
        self.assert_status(self.call(self.hr, 'POST', CATEGORIES, {'name': ''}), 422, 'invalid')
        self.assert_status(self.call(self.hr, 'POST', CATEGORIES, {'name': 'Bad', 'code': 'x'}), 422, 'invalid')

    def test_a_category_is_renamed_overridden_and_archived_at_its_revision(self):
        created = self.assert_status(self.call(self.hr, 'POST', CATEGORIES, {'name': 'Parking'}), 201).json()
        path = f"{CATEGORIES}/{created['id']}"
        self.assert_status(self.call(self.worker, 'PATCH', path, {'name': 'x', 'revision': 1}), 403, 'forbidden')
        renamed = self.assert_status(self.call(self.hr, 'PATCH', path, {'name': 'Parking fees', 'requires_receipt': False, 'revision': 1}), 200).json()
        self.assertEqual((renamed['name'], renamed['requires_receipt'], renamed['revision']), ('Parking fees', False, 2))
        self.assert_status(self.call(self.hr, 'PATCH', path, {'name': 'Stale', 'revision': 1}), 409, 'conflict')
        cleared = self.assert_status(self.call(self.hr, 'PATCH', path, {'requires_receipt': None, 'revision': 2}), 200).json()
        self.assertIsNone(cleared['requires_receipt'])
        self.assert_status(self.call(self.hr, 'PATCH', path, {'active': False, 'revision': 3}), 200)
        listed = self.assert_status(self.call(self.worker, 'GET', CATEGORIES), 200).json()
        self.assertNotIn(created['id'], [item['id'] for item in listed['items']])
        everything = self.assert_status(self.call(self.hr, 'GET', f'{CATEGORIES}?active=all'), 200).json()
        self.assertIn(created['id'], [item['id'] for item in everything['items']])
        self.assert_status(self.call(self.hr, 'PATCH', f'{CATEGORIES}/999999', {'name': 'x', 'revision': 1}), 404, 'not_found')
        self.assert_status(self.call(self.hr, 'PATCH', path, {'revision': 4}), 422, 'invalid')

    def test_a_category_change_is_audited(self):
        created = self.assert_status(self.call(self.hr, 'POST', CATEGORIES, {'name': 'Audited'}), 201).json()
        self.assert_status(self.call(self.hr, 'PATCH', f"{CATEGORIES}/{created['id']}", {'name': 'Audited 2', 'revision': 1}), 200)
        actions = self.env['liwan.hr.audit.event'].search([('res_model', '=', 'liwan.hr.expense.category'), ('res_id', '=', created['id'])]).mapped('action')
        self.assertCountEqual(actions, ['expense_category_created', 'expense_category_changed'])

    def test_a_seeded_category_keeps_its_code_and_is_never_deleted(self):
        seeded = self.env['liwan.hr.expense.category'].search([('company_id', '=', self.company.id), ('code', '=', 'meals')])
        self.assertTrue(seeded)
        category = seeded.with_user(self.hr).with_context(allowed_company_ids=[self.company.id])
        with self.assertRaises(AccessError):
            category.write({'code': 'renamed'})
        with self.assertRaises(AccessError):
            category.unlink()

    # --- the feature lock --------------------------------------------------------------------------------

    def test_every_route_is_refused_when_the_tenant_does_not_hold_expenses(self):
        for key in ('hr.expenses', 'hr.enabled'):
            set_hr_feature(self, key, False)
            for method, path in ROUTES:
                with self.subTest(key=key, route=f'{method} {path}'):
                    res = self.call(self.hr, method, path, {} if method != 'GET' else None)
                    self.assert_status(res, 403, 'feature_not_included')
            set_hr_feature(self, 'hr.expenses', True)
