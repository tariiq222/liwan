# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import ValidationError

from .access_service import ORDERS_APPROVE, SETTINGS_MANAGE
from .purchase_approval_constants import APPROVERS, KIND
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

FEATURE = 'purchase.enabled'


class PurchaseOperationsProcess(models.Model):
    """The approval process that governs purchase orders: the execution kind, its reviewers and its one-per-company rule.

    A company has at most one published ``purchase_order`` process, a ``work`` process whose stages are the holders of
    ``purchase.orders.approve``, named or resolved. The settings manager configures it; nobody else changes it.
    """

    _inherit = 'liwan.operation.process'

    @api.model
    def _operations_feature(self, execution_kind):
        if execution_kind == KIND:
            return FEATURE
        return super()._operations_feature(execution_kind)

    @api.model
    def _operations_manage_capability(self, execution_kind):
        if execution_kind == KIND:
            return SETTINGS_MANAGE
        return super()._operations_manage_capability(execution_kind)

    @api.model
    def _operations_execution_kinds(self):
        kinds = super()._operations_execution_kinds()
        if self.env['liwan.entitlement.service']._liwan_feature_write(FEATURE):
            return (*kinds, {'key': KIND, 'label': self.env._('Purchase order')})
        return kinds

    @api.model
    def _operations_application_kinds(self):
        return (*super()._operations_application_kinds(), KIND)

    @api.model
    def _operations_reviewer_resolvers(self, execution_kind):
        resolvers = super()._operations_reviewer_resolvers(execution_kind)
        if execution_kind != KIND:
            return resolvers
        return (*resolvers, {'key': APPROVERS, 'label': self.env._('Purchase approvers'), 'capability': ORDERS_APPROVE})

    def _operations_named_review_capability(self):
        return ORDERS_APPROVE if self.execution_kind == KIND else super()._operations_named_review_capability()

    def _operations_missing_reviewer(self, definition):
        if self.execution_kind != KIND:
            return super()._operations_missing_reviewer(definition)
        # An order nobody may approve is not a broken form: say which permission is missing so it can be granted.
        code = 'approval_process_missing'
        return LiwanAccessRule(code, self.env._('No one can approve purchase orders at this stage yet. Ask a Purchasing manager to assign the order approval permission.'), status=422)

    @api.model
    def _purchase_governing_process(self, company):
        """The company's one published purchase approval process, else an empty recordset."""
        return self.search([('company_id', '=', company.id), ('execution_kind', '=', KIND), ('state', '=', 'published')], limit=1)

    @api.model
    def _purchase_default_process(self):
        """Values and stages of the default process: a first review, then the final approval, both by the approvers."""
        values = {'name': self.env._('Purchase order approval'), 'description': '', 'execution_kind': KIND, 'purpose': 'work'}
        steps = [
            {'name': self.env._('Purchase review'), 'reviewer_ids': [], 'resolver': APPROVERS},
            {'name': self.env._('Final approval'), 'reviewer_ids': [], 'resolver': APPROVERS},
        ]
        return values, steps

    def _purchase_ready(self):
        """Whether every stage names someone who may decide it now, so an order sent to it is not stuck."""
        self.ensure_one()
        return self._purchase_decided_by(self.env['liwan.access.service']._liwan_users_with_capability(self.company_id, ORDERS_APPROVE))

    def _purchase_decided_by(self, approvers):
        """Whether every stage names one of ``approvers``, the users who may approve the company's orders."""
        self.ensure_one()
        return bool(self.step_ids) and all(
            (approvers if step.reviewer_resolver else step.reviewer_ids & approvers) for step in self.step_ids
        )

    def _purchase_in_use(self):
        """Whether archiving the process would strand something: the policy sends orders to it, or one is waiting on it."""
        self.ensure_one()
        waiting = self.env['purchase.order'].search_count([
            ('company_id', '=', self.company_id.id), ('liwan_approval_state', '=', 'pending'),
        ])
        return bool(waiting) or self.env['liwan.purchase.settings']._liwan_current().order_approval != 'off'

    def _configure(self, revision, name, description, execution_kind, steps, *, purpose=None, stage_approval_mode=None):
        mode = self.stage_approval_mode if stage_approval_mode is None else stage_approval_mode
        if execution_kind == KIND and mode != 'per_stage':
            raise ValidationError(self.env._('A purchase order approval needs a separate reviewer per stage.'))
        return super()._configure(revision, name, description, execution_kind, steps, purpose=purpose, stage_approval_mode=stage_approval_mode)

    def _publish(self, revision):
        if self.execution_kind == KIND and self.step_ids:
            # One published purchase process per company even when two publishes race: the second waits for the
            # company row, then sees the first in the count below.
            self.company_id.lock_for_update()
            self._purchase_check_publishable()
        return super()._publish(revision)

    def _purchase_check_publishable(self):
        if self.purpose != 'work':
            raise ValidationError(self.env._('A purchase order approval process is a work process.'))
        if self.stage_approval_mode != 'per_stage':
            raise ValidationError(self.env._('A purchase order approval needs a separate reviewer per stage.'))
        if self.search_count([('company_id', '=', self.company_id.id), ('execution_kind', '=', KIND), ('state', '=', 'published'), ('id', '!=', self.id)]):
            raise ValidationError(self.env._('The company already has a published purchase order approval process. Archive it first.'))

    def action_archive(self, revision):
        if self.execution_kind == KIND:
            self.ensure_one()
            self._guard()
            if self._purchase_in_use():
                code = 'process_in_use'
                raise LiwanAccessRule(code, self.env._('The purchase approval process is in use: switch order approval off and settle the orders waiting on it first.'), status=422)
        return super().action_archive(revision)
