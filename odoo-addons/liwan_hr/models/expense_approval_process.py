# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import ValidationError

from .expense_constants import KIND
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

MANAGER = 'hr_expense_manager'
APPROVERS = 'hr_expense_approvers'
FEATURE = 'hr.expenses'
EXPENSE_APPROVE = 'hr.expenses.approve'
EXPENSE_CONFIG = 'hr.expenses.config'


class HrExpenseOperationsProcess(models.Model):
    """The approval process that governs expense claims in ``process`` mode: the execution kind and its reviewers."""

    _inherit = 'liwan.operation.process'

    @api.model
    def _operations_feature(self, execution_kind):
        if execution_kind == KIND:
            return FEATURE
        return super()._operations_feature(execution_kind)

    @api.model
    def _operations_manage_capability(self, execution_kind):
        if execution_kind == KIND and self.env['liwan.access.service']._liwan_has_capability(self.env.user, EXPENSE_CONFIG):
            return EXPENSE_CONFIG
        return super()._operations_manage_capability(execution_kind)

    @api.model
    def _operations_execution_kinds(self):
        kinds = super()._operations_execution_kinds()
        if self.env['liwan.entitlement.service']._liwan_feature_write(FEATURE):
            return (*kinds, {'key': KIND, 'label': self.env._('Expense claim')})
        return kinds

    @api.model
    def _operations_application_kinds(self):
        return (*super()._operations_application_kinds(), KIND)

    @api.model
    def _operations_reviewer_resolvers(self, execution_kind):
        resolvers = super()._operations_reviewer_resolvers(execution_kind)
        if execution_kind != KIND:
            return resolvers
        return (
            *resolvers,
            {'key': MANAGER, 'label': self.env._('Direct manager'), 'capability': 'hr.expenses.submit', 'skip_when_empty': True},
            {'key': APPROVERS, 'label': self.env._('Expense approvers'), 'capability': EXPENSE_APPROVE},
        )

    def _operations_named_review_capability(self):
        return EXPENSE_APPROVE if self.execution_kind == KIND else super()._operations_named_review_capability()

    def _operations_missing_reviewer(self, definition):
        if self.execution_kind != KIND:
            return super()._operations_missing_reviewer(definition)
        return LiwanAccessRule('no_approver', self.env._('No one can approve expense claims at this stage yet. Ask an HR administrator to assign the expense approval permission.'))

    def _operations_check_publishable(self):
        super()._operations_check_publishable()
        if self.execution_kind == KIND and self.purpose != 'employee':
            raise ValidationError(self.env._('An expense approval process is an employee affairs process.'))
