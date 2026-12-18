# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.fields import Domain

CLAIM = 'liwan.hr.expense.claim'
LINE = 'liwan.hr.expense.line'
CUSTODY = 'liwan.hr.custody'
CUSTODY_RETURN = 'liwan.hr.custody.return'
EXPENSE_MODELS = (CLAIM, LINE, CUSTODY, CUSTODY_RETURN)
# A claim a reviewer or an officer never reads: a draft is the claimant's own, a cancelled claim was never submitted.
NOT_SUBMITTED = ('draft', 'cancelled')
# What the claimant may still move (submit, withdraw), what the approve holders move (they also refuse an approved
# claim), what the post holders move.
CLAIMANT_WRITABLE = ('draft', 'submitted')
POST_READABLE_EXCLUDED = ('draft', 'submitted', 'refused', 'cancelled')
POST_WRITABLE = ('approved', 'posted')


class LiwanHrExpenseIrRule(models.Model):
    _inherit = 'ir.rule'

    @api.model
    def _liwan_fresh_company_domain(self, model_name, mode):
        domain = super()._liwan_fresh_company_domain(model_name, mode)
        if model_name in EXPENSE_MODELS and not self.env.su and not self.env.user.has_group('base.group_system'):
            domain &= self._liwan_expense_fence(model_name, mode)
        return domain

    @api.model
    def _liwan_expense_companies(self, key):
        """The companies where the caller holds ``key`` now, rechecked outside the native rule cache."""
        return sorted(self.env['liwan.access.service']._liwan_operation_capability_company_ids(key))

    @api.model
    def _liwan_expense_fence(self, model_name, mode):
        """Which rows of the expense models the caller reaches, decided per owning company.

        The capability groups and the employee read ACL are unioned across companies, so the native rules alone
        would let an approver of one company read every submitted claim of another company where they only claim
        expenses. Each branch below is rechecked in the owning company.
        """
        if model_name == LINE:
            claim_fence = self._liwan_claim_fence('read') if mode == 'read' else (
                self._liwan_own_claims() & Domain('state', '=', 'draft')
            )
            return Domain('claim_id', 'any', claim_fence)
        if model_name == CUSTODY_RETURN and mode == 'read':
            return Domain('custody_id', 'any', self._liwan_custody_fence('read'))
        if model_name == CLAIM:
            return self._liwan_claim_fence(mode)
        return self._liwan_custody_fence(mode)

    @api.model
    def _liwan_own_claims(self):
        return Domain('employee_user_id', '=', self.env.uid) & Domain(
            'company_id', 'in', self._liwan_expense_companies('hr.expenses.submit'),
        )

    @api.model
    def _liwan_direct_reports(self, employee_path):
        """The rows whose employee reports to the caller, in the companies where the caller claims expenses."""
        return Domain(f'{employee_path}.parent_id.user_id', '=', self.env.uid) & Domain(
            'company_id', 'in', self._liwan_expense_companies('hr.expenses.submit'),
        )

    @api.model
    def _liwan_claim_fence(self, mode):
        own = self._liwan_own_claims()
        approve = Domain('company_id', 'in', self._liwan_expense_companies('hr.expenses.approve'))
        post = Domain('company_id', 'in', self._liwan_expense_companies('hr.expenses.post'))
        manager = self._liwan_direct_reports('employee_id')
        submitted = Domain('state', '=', 'submitted')
        if mode == 'read':
            reviewable = Domain('state', 'not in', NOT_SUBMITTED)
            custody = (Domain('company_id', 'in', self._liwan_expense_companies('hr.custody.manage'))
                       & Domain('custody_id', '!=', False) & reviewable)
            return (own | (manager & reviewable) | (approve & reviewable)
                    | (post & Domain('state', 'not in', POST_READABLE_EXCLUDED)) | custody)
        if mode == 'create':
            return own & Domain('state', '=', 'draft')
        if mode == 'write':
            return ((own & Domain('state', 'in', CLAIMANT_WRITABLE)) | ((manager | approve) & submitted)
                    | (approve & Domain('state', '=', 'approved')) | (post & Domain('state', 'in', POST_WRITABLE)))
        return Domain.FALSE

    @api.model
    def _liwan_custody_fence(self, mode):
        manage = Domain('company_id', 'in', self._liwan_expense_companies('hr.custody.manage'))
        if mode == 'read':
            own = Domain('employee_user_id', '=', self.env.uid) & Domain(
                'company_id', 'in', self._liwan_expense_companies('hr.expenses.submit'),
            )
            return (own | self._liwan_direct_reports('employee_id') | manage
                    | Domain('company_id', 'in', self._liwan_expense_companies('hr.expenses.approve'))
                    | Domain('company_id', 'in', self._liwan_expense_companies('hr.expenses.post')))
        return Domain.FALSE if mode == 'unlink' else manage
