# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.fields import Command
from odoo.tests import tagged

from .common import LiwanHrCase
from odoo.addons.liwan_api.tests.support_settings import (
    PASSWORD,
    SupportSettingsMixin,
    allow_support_approvals,
)

CATEGORY = 'liwan.hr.expense.category'
CATEGORIES = '/api/v1/hr/expenses/categories'


@tagged('post_install', '-at_install', 'liwan')
class TestLeaveApprovalSettings(SupportSettingsMixin, LiwanHrCase):
    """Who agrees to the cancellation of a leave belongs to the customer; the form holds nothing else."""

    settings_path = '/api/v1/hr/leave/settings'
    settings_model = 'liwan.hr.leave.settings'
    manage_capability = 'hr.leave.config'
    protected_settings = {'cancellation_policy': 'direct_employee'}

    def settings_vals(self, record, values):
        return values if record.env.su else {**values, 'revision': record.revision}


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
