# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import AccessError, MissingError, ValidationError

from . import approval_control as control
from .finance_approval_process import (
    RESOLVER,
    REVIEW,
    can_read_kind,
    is_finance,
    posting_kind,
)
from .ir_rule_finance_approval import PREFIX, in_scope, scoped
from .purchase_tax import require_valid_move_taxes
from odoo.addons.liwan_approval_service.models.common import (
    EXTERNAL_CLOSE,
    check_revision,
    text,
)
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule


def execution(doc):
    return PREFIX + doc._liwan_posting_kind().policy


def target_field(doc):
    return 'finance_payment_id' if doc._name == 'account.payment' else 'finance_move_id'


def holds(doc, key):
    return doc.env['liwan.access.service']._liwan_has_capability(doc.env.user, key, company=doc.company_id)


def can_manage(doc):
    return holds(doc, f'finance.{doc._liwan_posting_kind().family}.manage') and doc.has_access('write')


def can_release(doc, record):
    return can_manage(doc) and (
        record.requester_id == doc.env.user or doc.env['liwan.finance.settings'].with_company(doc.company_id)._liwan_can_manage()
    )


def creator_blocked(doc):
    return control.segregation(doc) == 'create_approve_post' and (
        control.unknown_creator(doc) or doc.env.uid in control.creators(doc)
    )


def _document(doc, *, manage=False):
    doc.ensure_one()
    doc.env['liwan.entitlement.service'].require('finance.enabled')
    doc.check_access('read')
    kind = doc._liwan_posting_kind()
    if (not doc.env.user.active or not kind.policy
            or not can_read_kind(doc.env, doc.env.user, doc.company_id, kind) or (manage and not can_manage(doc))):
        raise AccessError(doc.env._('This document is unavailable for approval.'))
    doc.env['liwan.finance.settings']._liwan_require_module('approvals', doc.company_id)
    doc = control.canonical(doc).with_company(doc.company_id)
    control.lock_documents(doc)
    if doc.state != 'draft':
        msg = 'not_draft'
        raise LiwanAccessRule(msg, doc.env._('Only a draft can change approval state.'))
    return doc


class FinanceApprovalRequest(models.Model):
    _inherit = 'liwan.operation.request'

    finance_move_id = fields.Many2one('account.move', ondelete='set null', check_company=True, copy=False, readonly=True, index='btree_not_null')
    finance_payment_id = fields.Many2one('account.payment', ondelete='set null', check_company=True, copy=False, readonly=True, index='btree_not_null')
    finance_digest = fields.Char(readonly=True, copy=False)
    _finance_single_target = models.Constraint(
        'CHECK(finance_move_id IS NULL OR finance_payment_id IS NULL)', 'Only one document can be approved at a time.',
    )

    def _liwan_finance_scope(self, doc):
        return scoped(self.with_company(doc.company_id), execution(doc)).with_context(_finance_target=(target_field(doc), doc.id))

    @api.model
    def _liwan_finance_history(self, doc):
        """The latest cycle for a visible document; an unbound done cycle is not a posting stamp."""
        return self._liwan_finance_scope(doc).search([
            ('company_id', '=', doc.company_id.id), ('execution_kind', '=', execution(doc)), (target_field(doc), '=', doc.id),
        ], order='id desc', limit=1)

    def _liwan_finance_approvers(self):
        self.ensure_one()
        return set(self.event_ids.filtered(lambda event: event.kind == 'approved' and event.cycle == self.cycle).actor_id.ids)

    @api.model
    def _operations_creation_capability(self, execution_kind):
        if not is_finance(execution_kind):
            return super()._operations_creation_capability(execution_kind)
        if not in_scope(self.env, execution_kind):
            raise AccessError(self.env._('Use the document approval actions in Finance.'))
        return f'finance.{posting_kind(self.env, execution_kind).family}.manage'

    @api.model
    def _operations_target_values(self, process, target_id):
        if not is_finance(process.execution_kind):
            return super()._operations_target_values(process, target_id)
        doc = self.env.context.get('_finance_submission')
        if not in_scope(self.env, process.execution_kind) or not doc or doc.id != target_id or execution(doc) != process.execution_kind:
            raise AccessError(self.env._('Use the document approval actions in Finance.'))
        return {target_field(doc): doc.id, 'finance_digest': control.digest(doc)}

    def _finance_target(self):
        self.ensure_one()
        if not in_scope(self.env, self.execution_kind):
            raise AccessError(self.env._('Use the document approval actions in Finance.'))
        doc = self.finance_move_id or self.finance_payment_id
        if not doc or doc.company_id != self.company_id or execution(doc) != self.execution_kind:
            raise MissingError(self.env._('The approval target is unavailable.'))
        return doc

    def _operations_prepare_submission(self, process):
        if not is_finance(self.execution_kind):
            return super()._operations_prepare_submission(process)
        doc = self._finance_target()
        if (doc.liwan_approval_request_id or doc.state != 'draft' or not control.required(doc)
                or process != control.policy(doc).process_id._liwan_local_process(doc.company_id)
                or control.digest(doc) != self.finance_digest or not can_manage(doc)):
            raise AccessError(self.env._('The document is no longer available for submission.'))
        return True

    def _operations_notify_participants(self):
        return not is_finance(self.execution_kind) and super()._operations_notify_participants()

    def _operations_eligible_reviewers(self, users, capability):
        users = super()._operations_eligible_reviewers(users, capability)
        if not is_finance(self.execution_kind):
            return users
        doc = self._finance_target()
        kind = doc._liwan_posting_kind()
        return users.filtered(lambda user: can_read_kind(self.env, user, self.company_id, kind)
                              and doc.with_user(user).with_context(allowed_company_ids=[self.company_id.id],
                                                                 liwan_capability_scope=None).has_access('read'))

    def _operations_resolve_reviewers(self, key):
        if key == RESOLVER and is_finance(self.execution_kind):
            return self.env['liwan.access.service']._liwan_users_with_capability(self.company_id, REVIEW)
        return super()._operations_resolve_reviewers(key)

    def _operations_subject_users(self):
        if not is_finance(self.execution_kind):
            return super()._operations_subject_users()
        doc = self._finance_target()
        if control.segregation(doc) == 'create_approve_post':
            return self.env['res.users'].browse(list(control.creators(doc)))
        return self.env['res.users']

    @api.model
    def _liwan_submit_finance(self, doc, document_revision):
        """Create and submit one cycle. A refused stage must leave no orphan request or binding."""
        with self.env.cr.savepoint():
            doc = _document(doc, manage=True)
            if type(document_revision) is not int or document_revision != doc.liwan_control_revision:
                msg = 'conflict'
                raise LiwanAccessRule(msg, self.env._('This document changed. Refresh and try again.'), status=409)
            if doc.liwan_approval_request_id:
                msg = 'approval_frozen'
                raise LiwanAccessRule(msg, self.env._('This document already has an approval request.'))
            if doc._name == 'account.move':
                require_valid_move_taxes(doc)
            control.check_conversion(doc)
            if not control.required(doc):
                raise ValidationError(self.env._('This document does not require approval.'))
            process = control.policy(doc).process_id._liwan_local_process(doc.company_id)
            requests = self.with_env(doc.env)._liwan_finance_scope(doc)
            record = requests.with_context(_finance_submission=doc).create({
                'name': self.env._('Finance approval'), 'process_id': process.id, 'target_id': doc.id,
            }).with_env(requests.env)
            record.action_submit(record.revision)
            control.bind(doc, record)
            record._finance_audit(doc, 'approval_submitted')
            return record

    def _finance_audit(self, doc, action):
        self.env['liwan.finance.audit.event']._liwan_log(action, doc, outcome=f'{self.id}:{self.revision}')

    def _liwan_finance_decide(self, doc, action, revision, comment):
        doc = _document(doc, manage=action == 'withdraw')
        record = self.with_env(doc.env)._liwan_finance_scope(doc)
        if doc.liwan_approval_request_id != record:
            raise MissingError(self.env._('The approval request is unavailable.'))
        control.lock(record)
        if record._finance_target() != doc or record.state not in ('pending', 'done'):
            raise MissingError(self.env._('The approval request is unavailable.'))
        check_revision(record, revision)
        if action == 'withdraw':
            if not can_release(doc, record):
                raise AccessError(self.env._('Only the requester or a Finance setup manager may withdraw this approval.'))
            record._finance_release(doc, text(self.env, comment, 'reason', 4000, True))
            return
        if record.state != 'pending' or record.requester_id == self.env.user or not holds(doc, REVIEW):
            raise AccessError(self.env._('Only the current reviewer may decide this request.'))
        if action == 'approve':
            if creator_blocked(doc):
                msg = 'segregation_violation'
                raise LiwanAccessRule(msg, self.env._('The creator cannot approve this document.'), status=403)
            if control.digest(doc) != record.finance_digest:
                msg = 'approval_stale'
                raise LiwanAccessRule(msg, self.env._('The document changed after submission. Withdraw and resubmit it.'))
            record.action_approve(revision, comment)
            if record.state == 'pending':
                control.bind(doc, record)
        elif action == 'reject':
            record.action_reject(revision, comment)
        else:
            raise ValidationError(self.env._('Invalid approval action.'))

    def _decision_guard(self, revision):
        if is_finance(self.execution_kind):
            doc = self._finance_target()
            if doc.liwan_approval_request_id != self or doc.state != 'draft':
                raise AccessError(self.env._('This request is not the current approval for the draft.'))
        return super()._decision_guard(revision)

    def action_return(self, revision, comment):
        if is_finance(self.execution_kind):
            raise AccessError(self.env._('Finance requests cannot be returned.'))
        return super().action_return(revision, comment)

    def _execute_approved(self):
        if not is_finance(self.execution_kind):
            return super()._execute_approved()
        doc = self._finance_target()
        if doc.liwan_approval_request_id != self or control.digest(doc) != self.finance_digest:
            raise ValidationError(self.env._('The document has changed since it was submitted.'))
        # The only effect of final approval is an audit stamp; F1 remains the sole posting authority.
        control.bind(doc, self)
        self._finance_audit(doc, 'approval_approved')
        return True

    def _execute_rejected(self):
        if not is_finance(self.execution_kind):
            return super()._execute_rejected()
        doc = self._finance_target()
        control.bind(doc, False)
        self._finance_audit(doc, 'approval_rejected')
        return True

    def _finance_release(self, doc, reason):
        if self.state == 'pending':
            if not self.env.su and self.requester_id == self.env.user:
                self.action_withdraw(self.revision, reason)
            else:
                self.with_context(operations_external_close=EXTERNAL_CLOSE)._operations_close_externally(reason)
        else:
            self._ops_write({'revision': self.revision + 1})
            self._event('approval_released', reason)
        control.bind(doc, False)
        self._finance_audit(doc, 'approval_released')

    def _liwan_release_disabled(self, reason):
        if not self.env.su:
            raise AccessError(self.env._('Only the settings transaction can release approvals.'))
        for request in self:
            record = scoped(request, request.execution_kind)
            doc = record._finance_target()
            if doc.state == 'draft' and doc.liwan_approval_request_id == record and record.state in ('pending', 'done'):
                control.lock(record)
                record._finance_release(doc, reason)
