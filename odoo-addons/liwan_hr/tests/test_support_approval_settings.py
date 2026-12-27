# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import AccessError
from odoo.fields import Command
from odoo.tests import new_test_user, tagged

from .common import LiwanHrCase, live_support_user
from .leave_approval_case import PROCESS, STAGE_OFFICERS
from odoo.addons.liwan_api.tests.support_settings import (
    PASSWORD,
    SupportApprovalAsserts,
    SupportSettingsMixin,
    allow_support_approvals,
)

CATEGORY = 'liwan.hr.expense.category'
CATEGORIES = '/api/v1/hr/expenses/categories'
EMPLOYEES = '/api/v1/hr/employees'


@tagged('post_install', '-at_install', 'liwan')
class TestLeaveApprovalSettings(SupportSettingsMixin, LiwanHrCase):
    """Who approves a leave and who agrees to its cancellation belong to the customer; the form holds nothing else."""

    settings_path = '/api/v1/hr/leave/settings'
    settings_model = 'liwan.hr.leave.settings'
    manage_capability = 'hr.leave.config'
    protected_settings = {'cancellation_policy': 'direct_employee', 'approval_mode': 'hr_only'}

    def settings_body(self, values, state):
        """The route takes the cancellation policy with every change."""
        return {'cancellation_policy': state['cancellation_policy'], **values, 'revision': state['revision']}

    def settings_vals(self, record, values):
        return values if record.env.su else self.settings_body(values, record)

    def test_the_first_save_by_support_carries_no_other_approval_mode(self):
        model = self.env[self.settings_model]
        self.assertFalse(model._liwan_current())
        self.assert_approval_refused(self.save_settings(self.settings_support, {'approval_mode': 'hr_only'}))
        self.assertFalse(model._liwan_current())
        saved = self.save_settings(self.settings_support, {'approval_mode': 'manager_then_hr'})
        self.assertEqual((saved.status_code, saved.json().get('revision')), (200, 1), saved.text)
        self.assertFalse(self.support_entries())

    def test_support_moves_the_leave_policy_to_another_company_only_while_the_switch_is_on(self):
        company, model = self.env.company, self.env[self.settings_model]
        row = self.stored_settings()
        row.write(self.protected_settings)
        other = self.env['res.company'].create({'name': 'Takes the leave policy'})
        self.env.flush_all()
        as_support = row.with_user(self.settings_support).sudo()
        self.assert_approval_refused_in_orm(lambda: as_support.write({'company_id': other.id}))
        self.env.invalidate_all()
        self.assertEqual(
            (model._liwan_effective_approval_mode(company), model._liwan_effective_policy(company)), ('hr_only', 'direct_employee'),
        )
        allow_support_approvals(self.env)
        as_support.write({'company_id': other.id})
        self.assertEqual(row.company_id, other)
        entry = self.support_entries()
        self.assertEqual((entry.before['values'], entry.after['values']), ({'company_id': company.id}, {'company_id': other.id}))


@tagged('post_install', '-at_install', 'liwan')
class TestLeaveApprovers(SupportApprovalAsserts, LiwanHrCase):
    """Who approves a leave, through its approval process or as the employee's manager, belongs to the customer."""

    use_native_leave_policy = False

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.support = live_support_user(cls.env, 'leave_approvers_support')
        # liwan_operations links this group to vendor support; the test gives it so the ACL lets the calls through to the
        # fence in an install without that application.
        cls.support.group_ids = [Command.link(cls.env.ref('liwan_approval_service.group_cap_operations_processes_manage').id)]
        cls.env.company._hr_leave_seed_default_process()

    def setUp(self):
        super().setUp()
        self.authenticate(self.support.login, f'{self.support.login}_pass_123')

    def governing_process(self):
        self.env.invalidate_all()
        return self.env['liwan.operation.process']._hr_leave_governing_process(self.env.company)

    def edit_process(self):
        process = self.governing_process()
        return self.api('PATCH', f'{PROCESS}/editor', {
            'process_id': process.id, 'revision': process.revision, 'name': 'By support', 'steps': [STAGE_OFFICERS],
        })

    def archive_process(self):
        return self.api('DELETE', PROCESS, {'revision': self.governing_process().revision})

    def create_default_process(self):
        return self.api('POST', f'{PROCESS}/default', {})

    def test_support_changes_no_leave_approval_process_while_the_switch_is_off(self):
        def state():
            process = self.governing_process()
            return process.id, process.name, process.revision, process.step_ids.ids
        before = state()
        self.assertTrue(before[0])
        self.assertEqual(self.api('GET', PROCESS).status_code, 200)
        for change in (self.edit_process, self.archive_process):
            with self.subTest(refused=change.__name__):
                self.assert_approval_refused(change())
                self.assertEqual(state(), before)
        # Without a process of its own the company may be given the default one.
        self.governing_process().write({'state': 'archived'})
        self.env.flush_all()
        self.assert_approval_refused(self.create_default_process())
        self.assertFalse(self.governing_process())
        self.assertFalse(self.support_entries())

    def test_support_changes_the_leave_approval_process_while_the_switch_is_on(self):
        allow_support_approvals(self.env)
        whole_process = {'liwan.operation.process', 'liwan.operation.process.step', 'tier.definition'}
        for change, status, models in (
            (self.edit_process, 200, whole_process),
            (self.archive_process, 200, {'liwan.operation.process'}),
            (self.create_default_process, 201, whole_process),
        ):
            with self.subTest(allowed=change.__name__):
                known = self.support_entries()
                response = change()
                self.assertEqual(response.status_code, status, response.text)
                entries = self.support_entries() - known
                self.assertEqual(entries.actor_id, self.support)
                self.assertLessEqual(models, {(entry.after or entry.before)['model'] for entry in entries})
        self.assertTrue(self.governing_process())

    def test_support_names_its_own_employee_record_as_no_manager(self):
        """Support never decides a leave, so as somebody's manager it would leave both approvals to HR."""
        own, employee = self.env['hr.employee'].create([
            {'name': 'Vendor support', 'user_id': self.support.id, 'company_id': self.env.company.id},
            {'name': 'Managed by nobody', 'company_id': self.env.company.id},
        ])
        self.env.flush_all()
        named = {'parent_id': own.id}
        new_name = 'Added by support'
        self.assert_approval_refused(self.api('PATCH', f'{EMPLOYEES}/{employee.id}', named))
        self.assert_approval_refused(self.api('POST', EMPLOYEES, {'name': new_name, **named}))
        for su in (False, True):
            env = self.env(user=self.support.id, su=su)
            with self.subTest(path='write', sudo=su):
                self.assert_approval_refused_in_orm(lambda: employee.with_env(env).write(dict(named)))
            with self.subTest(path='create', sudo=su):
                self.assert_approval_refused_in_orm(lambda: env['hr.employee'].create({
                    'name': new_name, 'company_id': self.env.company.id, **named,
                }))
        self.env.invalidate_all()
        self.assertFalse(employee.parent_id)
        self.assertFalse(employee.leave_manager_id)
        self.assertFalse(self.env['hr.employee'].search([('name', '=', new_name)]))
        self.assertFalse(self.support_entries())

    def test_support_names_itself_as_no_time_off_approver(self):
        """Stock keeps an approver who is not the previous manager's account, so support would stand in the way of the next one."""
        company = self.env.company
        user = new_test_user(
            self.env, login='leave_next_manager', groups='liwan_core.group_employee', company_id=company.id,
            company_ids=[Command.set(company.ids)],
        )
        manager, employee = self.env['hr.employee'].create([
            {'name': 'Next manager', 'user_id': user.id, 'company_id': company.id},
            {'name': 'No approver yet', 'company_id': company.id},
        ])
        self.env.flush_all()
        for su in (False, True):
            env = self.env(user=self.support.id, su=su)
            with self.subTest(path='write', sudo=su):
                self.assert_approval_refused_in_orm(
                    lambda: employee.with_env(env).write({'leave_manager_id': self.support.id}),
                )
            with self.subTest(path='create', sudo=su):
                self.assert_approval_refused_in_orm(lambda: env['hr.employee'].create({
                    'name': 'Approved by support', 'company_id': company.id, 'leave_manager_id': self.support.id,
                }))
        self.env.invalidate_all()
        employee.write({'parent_id': manager.id})
        self.assertEqual(employee.leave_manager_id, user)
        # Where the customer named support, it may step back.
        employee.write({'leave_manager_id': self.support.id})
        employee.with_user(self.support).write({'leave_manager_id': False})
        self.assertFalse(employee.leave_manager_id)
        self.assertFalse(self.support_entries())
        allow_support_approvals(self.env)
        employee.with_user(self.support).write({'leave_manager_id': self.support.id})
        self.assertEqual(self.support_entries().after['values'], {'leave_manager_id': self.support.id})

    def test_support_moves_no_exempt_leave_type_to_other_employees(self):
        company = self.env.company
        other = self.env['res.company'].create({'name': 'Owner of the type'})
        # The test company may be in any country, so take one it is not in.
        country = self.env['res.country'].search([('id', '!=', company.country_id.id)], limit=1)
        exemption = {'leave_validation_type': 'no_validation', 'requires_allocation': False}
        exempt, foreign, plain = self.env['hr.leave.type'].create([
            {'name': 'Free elsewhere', 'company_id': other.id, **exemption},
            {'name': 'Free abroad', 'company_id': False, 'country_id': country.id, **exemption},
            {'name': 'Plain elsewhere', 'company_id': other.id},
        ])
        self.env.flush_all()
        support = self.env(user=self.support.id, su=True)
        moves = ((exempt, {'company_id': company.id}), (foreign, {'country_id': False}))
        for leave_type, vals in moves:
            with self.subTest(refused=leave_type.name):
                # Without sudo the access rights may refuse the write before the fence does.
                with self.assertRaises(AccessError):
                    leave_type.with_user(self.support).write(vals)
                self.assert_approval_refused_in_orm(lambda: leave_type.with_env(support).write(vals))
        self.env.invalidate_all()
        self.assertEqual((exempt.company_id, foreign.country_id), (other, country))
        plain.with_env(support).write({'company_id': company.id})
        self.assertEqual(plain.company_id, company)
        self.assertFalse(self.support_entries())
        allow_support_approvals(self.env)
        for leave_type, vals in moves:
            with self.subTest(allowed=leave_type.name):
                known = self.support_entries()
                leave_type.with_env(support).write(vals)
                self.assertEqual((self.support_entries() - known).before['record_id'], leave_type.id)


@tagged('post_install', '-at_install', 'liwan')
class TestExpenseApprovalSettings(SupportSettingsMixin, LiwanHrCase):
    """Who approves a claim, when it needs a receipt and how much an employee may hold belong to the customer."""

    settings_path = '/api/v1/hr/expenses/settings'
    settings_model = 'liwan.hr.expense.settings'
    manage_capability = 'hr.expenses.config'
    protected_settings = {
        'claim_approval': 'off', 'claim_threshold': 100.0, 'receipt_required': 'off', 'receipt_threshold': 50.0,
        'custody_limit_per_employee': 1000.0,
    }
    open_settings = {'custody': 'off'}

    def settings_body(self, values, state):
        """An amount nobody set is zero in the column and null on the wire."""
        return {**{name: value or None for name, value in values.items()}, 'revision': state['revision']}

    # --- the categories, which override the receipt policy -------------------------------------------------

    def make_categories(self):
        """One category that carries a receipt rule, one that follows the policy, and an archived one that does too."""
        categories = self.env[CATEGORY].create([
            {'name': name, 'company_id': self.env.company.id, 'requires_receipt': rule, 'active': active}
            for name, rule, active in (
                ('Always a receipt', 'required', True), ('Follows the policy', False, True), ('Retired', False, False),
            )
        ])
        self.env.flush_all()
        return categories

    def stored_categories(self):
        self.env.invalidate_all()
        rows = self.env[CATEGORY].with_context(active_test=False).search([('company_id', '=', self.env.company.id)])
        return {row.id: (row.name, row.active, row.requires_receipt) for row in rows}

    def as_user(self, user, records):
        """RECORDS as a method that runs under sudo() for USER sees them."""
        return records.with_env(self.env(user=user.id, su=True))

    def patch_category(self, category, **values):
        self.env.invalidate_all()
        return self.api('PATCH', f'{CATEGORIES}/{category.id}', {**values, 'revision': category.revision})

    def category_changes(self, ruled, plain, retired):
        """Every change of a category the page makes, ``(label, call, before, after)``, with what the access log keeps."""
        return (
            ('create', lambda: self.api('POST', CATEGORIES, {'name': 'Another'}), None, {'name': 'Another'}),
            ('create with a rule', lambda: self.api('POST', CATEGORIES, {'name': 'Exempt', 'requires_receipt': False}),
             None, {'name': 'Exempt', 'requires_receipt': 'not_required'}),
            ('rename', lambda: self.patch_category(plain, name='Renamed', sequence=5),
             {'name': 'Follows the policy'}, {'name': 'Renamed'}),
            ('archive', lambda: self.patch_category(plain, active=False), {'active': True}, {'active': False}),
            ('restore', lambda: self.patch_category(retired, active=True), {'active': False}, {'active': True}),
            ('give a rule', lambda: self.patch_category(plain, requires_receipt=False),
             {'requires_receipt': False}, {'requires_receipt': 'not_required'}),
            ('rename the ruled one', lambda: self.patch_category(ruled, name='Parked'),
             {'name': 'Always a receipt'}, {'name': 'Parked'}),
            ('drop the rule', lambda: self.patch_category(ruled, requires_receipt=None),
             {'requires_receipt': 'required'}, {'requires_receipt': False}),
        )

    def test_support_overrides_no_receipt_policy_through_a_category(self):
        category = self.env[CATEGORY].create({
            'name': 'Always a receipt', 'company_id': self.env.company.id, 'requires_receipt': 'required',
        })
        self.env.flush_all()
        self.authenticate(self.settings_support.login, PASSWORD)
        listed = self.api('GET', CATEGORIES)
        self.assertEqual(listed.status_code, 200, listed.text)
        read = next(row for row in listed.json()['items'] if row['id'] == category.id)
        for value in (False, None):
            with self.subTest(value=value):
                self.assert_approval_refused(self.patch_category(category, requires_receipt=value))
        # The rest of a category stays open, and the form sends the name and the rule back as it read them.
        moved = self.patch_category(category, name=read['name'], requires_receipt=read['requires_receipt'], sequence=5)
        self.assertEqual((moved.status_code, moved.json().get('sequence')), (200, 5), moved.text)
        self.assertEqual(self.stored_categories()[category.id], ('Always a receipt', True, 'required'))
        self.assertFalse(self.support_entries())

    def test_support_changes_no_category_beside_a_receipt_rule(self):
        """The rule of an archived category counts too: archiving it would otherwise open the way round it."""
        categories = self.make_categories()
        ruled = categories[0]
        self.authenticate(self.settings_support.login, PASSWORD)
        for active in (True, False):
            ruled.active = active
            before = self.stored_categories()
            for label, call, *_logged in self.category_changes(*categories):
                with self.subTest(refused=label, ruled_active=active):
                    self.assert_approval_refused(call(), label)
            with self.subTest(refused='archive or restore the ruled one', ruled_active=active):
                self.assert_approval_refused(self.patch_category(ruled, active=not active))
            for category in categories:
                with self.subTest(deleted=category.name, ruled_active=active):
                    self.assert_approval_refused_in_orm(self.as_user(self.settings_support, category).unlink)
            self.assertEqual(self.stored_categories(), before)
        self.assertFalse(self.support_entries())

    def test_support_swaps_no_names_with_a_ruled_category(self):
        ruled, plain, _retired = categories = self.make_categories()
        before = self.stored_categories()
        self.authenticate(self.settings_support.login, PASSWORD)
        for category, name in ((ruled, 'Parked'), (plain, ruled.name), (ruled, plain.name)):
            with self.subTest(renamed=category.name, to=name):
                self.assert_approval_refused(self.patch_category(category, name=name))
                as_support = self.as_user(self.settings_support, category)
                self.assert_approval_refused_in_orm(lambda: as_support.write({'name': name}))
        self.assertEqual(self.stored_categories(), before)
        # One write may name several rows: the fence reads them all before any is written.
        self.assert_approval_refused_in_orm(
            lambda: self.as_user(self.settings_support, categories).write({'requires_receipt': False}),
        )
        self.assertEqual(self.stored_categories(), before)

    def test_support_moves_no_category_beside_a_receipt_rule_of_another_company(self):
        other = self.env['res.company'].create({'name': 'Without a receipt rule'})
        moved, earlier = self.env[CATEGORY].create([{'name': name, 'company_id': other.id} for name in ('Moved in', 'Moved before')])
        self.as_user(self.settings_support, earlier).write({'company_id': self.env.company.id})
        self.assertEqual(earlier.company_id, self.env.company)
        ruled = self.make_categories()[0]
        for category, company in ((moved, self.env.company), (ruled, other)):
            with self.subTest(moved=category.name):
                self.assert_approval_refused_in_orm(
                    lambda: self.as_user(self.settings_support, category).write({'company_id': company.id}),
                )
        self.assertFalse(self.support_entries())

    def test_support_keeps_the_categories_while_none_carries_a_receipt_rule(self):
        self.authenticate(self.settings_support.login, PASSWORD)
        created = self.api('POST', CATEGORIES, {'name': 'Gifts'})
        self.assertEqual((created.status_code, created.json().get('requires_receipt')), (201, None), created.text)
        category = self.env[CATEGORY].browse(created.json()['id'])
        for values in ({'name': 'Presents'}, {'active': False}, {'active': True}, {'sequence': 5}):
            with self.subTest(values=values):
                saved = self.patch_category(category, **values)
                self.assertEqual(saved.status_code, 200, saved.text)
        self.assert_approval_refused(self.patch_category(category, requires_receipt=True))
        self.assertEqual(self.stored_categories()[category.id], ('Presents', True, False))
        self.assertFalse(self.support_entries())

    def test_support_changes_a_category_beside_a_rule_while_the_switch_is_on(self):
        categories = self.make_categories()
        allow_support_approvals(self.env)
        self.authenticate(self.settings_support.login, PASSWORD)

        def logged(known):
            entry = self.support_entries() - known
            self.assertEqual((len(entry), entry.actor_id), (1, self.settings_support))
            return tuple(side and side['values'] for side in (entry.before or None, entry.after or None))

        for label, call, before, after in self.category_changes(*categories):
            with self.subTest(allowed=label):
                known = self.support_entries()
                response = call()
                self.assertIn(response.status_code, (200, 201), response.text)
                self.assertEqual(logged(known), (before, after))
        known = self.support_entries()
        self.as_user(self.settings_support, categories[1]).unlink()
        self.assertEqual(logged(known), ({'name': 'Renamed', 'active': False, 'requires_receipt': 'not_required'}, None))

    def test_the_manager_changes_a_category_beside_a_rule(self):
        categories = self.make_categories()
        self.authenticate(self.settings_manager.login, PASSWORD)
        for label, call, *_logged in self.category_changes(*categories):
            with self.subTest(allowed=label):
                response = call()
                self.assertIn(response.status_code, (200, 201), response.text)
        self.assertFalse(self.support_entries())

    def test_only_the_support_account_is_asked_about_a_category(self):
        """The superuser, which also seeds the categories, the manager, and an account that left the support group."""
        self.make_categories()
        self.settings_support.write({'group_ids': [
            Command.unlink(self.env.ref('liwan_core.group_vendor_support').id),
            Command.link(self.env.ref('liwan_core.group_employee').id),
        ]})
        for user in (self.env.user, self.settings_manager, self.settings_support):
            with self.subTest(user=user.login):
                category = self.as_user(user, self.env[CATEGORY]).create({'name': 'Gifts', 'company_id': self.env.company.id})
                for vals in ({'name': 'Presents'}, {'active': False}, {'active': True}, {'requires_receipt': 'not_required'}):
                    category.write(vals)
                category.unlink()
                self.assertFalse(category.exists())
        seeded = [('company_id', '=', self.env.company.id), ('code', '=', 'meals')]
        self.env[CATEGORY].search(seeded).unlink()
        self.env[CATEGORY]._liwan_seed(self.env.company)
        self.assertEqual(self.env[CATEGORY].search_count(seeded), 1)
        self.assertFalse(self.support_entries())


@tagged('post_install', '-at_install', 'liwan')
class TestWarningApprovalSettings(SupportSettingsMixin, LiwanHrCase):
    """Whether a direct manager may issue a warning belongs to the customer."""

    settings_path = '/api/v1/hr/warnings/settings'
    settings_model = 'liwan.hr.warning.settings'
    manage_capability = 'hr.warnings.manage'
    protected_settings = {'warnings_issued_by': 'manager_and_hr'}
    open_settings = {'warnings_employee_acknowledgement': 'required', 'warnings_escalation_window_months': 6}

    def settings_body(self, values, state):
        """The route takes the whole policy."""
        policy = {name: state[name] for name in (*self.protected_settings, *self.open_settings)}
        return {**policy, **values, 'revision': state['revision']}
