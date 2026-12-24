# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import LiwanHrCase
from odoo.addons.liwan_api.tests.support_settings import (
    PASSWORD,
    SupportSettingsMixin,
    allow_support_approvals,
)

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

    def test_support_overrides_no_receipt_policy_through_a_category(self):
        category = self.env['liwan.hr.expense.category'].create({
            'name': 'Always a receipt', 'company_id': self.env.company.id, 'requires_receipt': 'required',
        })
        self.env.flush_all()
        self.authenticate(self.settings_support.login, PASSWORD)
        listed = self.api('GET', CATEGORIES)
        self.assertEqual(listed.status_code, 200, listed.text)
        path = f'{CATEGORIES}/{category.id}'
        revision = next(row['revision'] for row in listed.json()['items'] if row['id'] == category.id)
        for value in (False, None):
            with self.subTest(path='change', value=value):
                self.assert_approval_refused(self.api('PATCH', path, {'requires_receipt': value, 'revision': revision}))
        for value in (False, True):
            with self.subTest(path='create', value=value):
                self.assert_approval_refused(self.api('POST', CATEGORIES, {'name': 'Own policy', 'requires_receipt': value}))
        self.env.invalidate_all()
        self.assertEqual(category.requires_receipt, 'required')
        # The rest of a category stays open, and the form sends the override back as it read it.
        renamed = self.api('PATCH', path, {'name': 'Renamed', 'requires_receipt': True, 'revision': revision})
        self.assertEqual((renamed.status_code, renamed.json().get('name')), (200, 'Renamed'), renamed.text)
        plain = self.api('POST', CATEGORIES, {'name': 'Follows the policy'})
        self.assertEqual((plain.status_code, plain.json().get('requires_receipt')), (201, None), plain.text)
        self.assertFalse(self.support_entries())
        allow_support_approvals(self.env)
        freed = self.api('PATCH', path, {'requires_receipt': False, 'revision': renamed.json()['revision']})
        self.assertEqual((freed.status_code, freed.json().get('requires_receipt')), (200, False), freed.text)
        self.assertEqual(self.support_entries().after['values'], {'requires_receipt': 'not_required'})

    def test_support_reopens_no_retired_receipt_exemption(self):
        exempt, strict, plain = self.env['liwan.hr.expense.category'].create([
            {'name': name, 'company_id': self.env.company.id, 'requires_receipt': override, 'active': False}
            for name, override in (
                ('Retired exemption', 'not_required'), ('Retired, with a receipt', 'required'), ('Retired, by the policy', False),
            )
        ])
        self.env.flush_all()

        def switch(category, active):
            self.env.invalidate_all()
            return self.api('PATCH', f'{CATEGORIES}/{category.id}', {'active': active, 'revision': category.revision})

        self.authenticate(self.settings_support.login, PASSWORD)
        self.assert_approval_refused(switch(exempt, True))
        self.env.invalidate_all()
        self.assertFalse(exempt.active)
        for category in (strict, plain):
            with self.subTest(restored=category.name):
                response = switch(category, True)
                self.assertEqual((response.status_code, response.json().get('active')), (200, True), response.text)
        # The customer's own configurator restores the exemption, and support may still retire it.
        for user, active in ((self.settings_manager, True), (self.settings_support, False)):
            with self.subTest(switched_by=user.login):
                self.authenticate(user.login, PASSWORD)
                response = switch(exempt, active)
                self.assertEqual((response.status_code, response.json().get('active')), (200, active), response.text)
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
