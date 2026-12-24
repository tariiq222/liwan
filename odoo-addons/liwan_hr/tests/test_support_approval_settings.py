# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import LiwanHrCase
from odoo.addons.liwan_api.tests.support_settings import SupportSettingsMixin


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
