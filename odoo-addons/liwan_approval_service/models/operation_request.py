# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from .common import (
    EXTERNAL_CLOSE,
    STAGE_APPROVAL_MODES,
    TOKEN,
    check_revision,
    lock_or_conflict,
    require,
    text,
    trusted,
)
from odoo.addons.base_tier_validation.models.workflow_security import (
    _DOCUMENT_WRITE_TOKEN,
)


class OperationExecutionError(UserError):
    """The decision savepoint was rolled back; HTTP may retain only its failure audit."""


class OperationRequest(models.Model):
    _name = 'liwan.operation.request'
    _inherit = ['mail.thread', 'tier.validation']
    _description = 'Operation request'
    _liwan_scope = 'company'
    _check_company_auto = True
    _order = 'id desc'
    _tier_validation_manual_config = True
    _state_from = ['draft', 'returned']
    _state_to = ['done']
    _cancel_state = 'withdrawn'

    name = fields.Char(required=True)
    description = fields.Text(default='')
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    process_id = fields.Many2one(
        'liwan.operation.process', required=True, ondelete='restrict', check_company=True, index=True,
    )
    process_name = fields.Char(readonly=True)
    process_revision = fields.Integer(readonly=True, default=0)
    purpose = fields.Selection(
        [('work', 'Work'), ('employee', 'Employee affairs')],
        default='work', required=True, readonly=True, index=True,
    )
    state = fields.Selection([(v, v.title()) for v in ('draft', 'pending', 'returned', 'rejected', 'withdrawn', 'done')], default='draft', required=True)
    revision = fields.Integer(default=0, readonly=True)
    cycle = fields.Integer(default=0, readonly=True)
    requester_id = fields.Many2one(
        'res.users', required=True, default=lambda self: self.env.user, readonly=True, index=True,
    )
    participant_ids = fields.Many2many('res.users', readonly=True)
    stage_snapshot = fields.Json(default=list, readonly=True)
    # Snapshotted with the stages at each submission, so a pending request keeps the mode it was submitted under.
    stage_approval_mode = fields.Selection(STAGE_APPROVAL_MODES, default='per_stage', required=True, readonly=True)
    execution_kind = fields.Char(default='approval', readonly=True)
    execution_count = fields.Integer(default=0, readonly=True)
    event_ids = fields.One2many('liwan.operation.event', 'request_id', readonly=True)
    target_ref = fields.Json(readonly=True)

    @api.model
    def _operations_target_values(self, process, target_id):
        if target_id:
            raise ValidationError(self.env._('This process does not accept a linked record.'))
        return {'target_ref': False}

    def _operations_prepare_submission(self, process):
        return True

    @api.model
    def _operations_published_process(self, process_id, company):
        """The published process of ``company`` the caller can see, else an empty recordset.

        A draft or archived process is hidden from an employee by record rule, so it is searched,
        never read: reading it would answer with the engine's access refusal instead of this request's.
        """
        if isinstance(process_id, bool) or not isinstance(process_id, int):
            return self.env['liwan.operation.process']
        return self.env['liwan.operation.process'].search([('id', '=', process_id), ('company_id', '=', company.id), ('state', '=', 'published')], limit=1)

    def _operations_target(self):
        return None

    def _operations_subject_users(self):
        """Users the request is about; they never review it, whatever stage names them. Bridges override it."""
        return self.env['res.users']

    @api.model
    def _operations_feature(self, execution_kind):
        return self.env['liwan.operation.process']._operations_feature(execution_kind)

    @api.model
    def _operations_creation_capability(self, execution_kind):
        """The capability that lets a user file, submit and withdraw a request of ``execution_kind``; bridges override it."""
        return 'operations.requests.create'

    def _operations_resolve_reviewers(self, key):
        """The users a resolver ``key`` names for this request; bridges override it."""
        raise ValidationError(self.env._('This reviewer resolver is not available.'))

    def _operations_eligible_reviewers(self, users, capability):
        """Only reviewers with the live stage grant and any application-specific access, never vendor support."""
        service = self.env['liwan.access.service']
        return users.filtered(lambda user: (
            not service._liwan_is_vendor_support(user) and service._liwan_has_capability(user, capability, company=self.company_id)
        ))

    def _execute_rejected(self):
        """Effect of a rejection, run inside the decision savepoint; bridges override it."""
        return True

    def _operations_stage_capability(self, sequence):
        stages = self.stage_snapshot or []
        return stages[sequence - 1]['capability'] if 0 < sequence <= len(stages) else 'operations.requests.review'

    @api.model_create_multi
    def create(self, vals_list):
        prepared = []
        for source in vals_list:
            vals = dict(source)
            if set(vals) - {'name', 'description', 'process_id', 'company_id', 'target_id'}:
                raise AccessError(self.env._('Request control fields cannot be supplied.'))
            process = self._operations_published_process(vals.get('process_id'), self.env.company)
            if not process:
                raise ValidationError(self.env._('Choose a published process from the current company.'))
            require(self.env, self._operations_creation_capability(process.execution_kind), feature=self._operations_feature(process.execution_kind))
            target = self._operations_target_values(process, vals.pop('target_id', None))
            if vals.get('company_id', self.env.company.id) != self.env.company.id:
                raise AccessError(self.env._('Use the current company.'))
            vals.update(name=text(self.env, vals.get('name'), 'name', 200, True), description=text(self.env, vals.get('description', ''), 'description', 20000), company_id=self.env.company.id, state='draft', requester_id=self.env.uid, revision=0, cycle=0, process_revision=0, participant_ids=[], stage_snapshot=[], stage_approval_mode='per_stage', execution_count=0, execution_kind=process.execution_kind, process_name=process.name, event_ids=[])
            # Classification belongs to this request, including returned/resubmitted
            # cycles; later process edits must never move its historical purpose.
            vals.update(target, purpose=process.purpose)
            prepared.append(vals)
        clean = {k: v for k, v in self.env.context.items() if not k.startswith('default_') and k not in {'_operations_write', 'skip_validation_check', '_tier_review_workflow'}}
        return super(OperationRequest, self.with_context(clean)).create(prepared).with_env(self.env)

    def write(self, vals):
        if not trusted(self.env):
            self.ensure_one()
            self.lock_for_update(allow_referencing=True)
            self.invalidate_recordset()
            self._editable()
            if set(vals) - {'name', 'description'}:
                raise AccessError(self.env._('Use an operations transition.'))
            vals = {k: text(self.env, v, k, 200 if k == 'name' else 20000, k == 'name') for k, v in vals.items()}
            vals['revision'] = self.revision + 1
            return self._ops_write(vals)
        return super().write(vals)

    def unlink(self):
        raise AccessError(self.env._('Withdraw requests to preserve their history.'))

    def _ops_write(self, vals):
        return self.with_context(_operations_write=TOKEN, skip_validation_check=_DOCUMENT_WRITE_TOKEN).write(vals)

    def _guard(self, key=None):
        self.ensure_one()
        require(self.env, key, feature=self._operations_feature(self.execution_kind))
        self.check_access('read')
        if self.company_id != self.env.company or not self.env.user.active:
            raise AccessError(self.env._('Use an active account in the current company.'))

    def _editable(self):
        self._guard(self._operations_creation_capability(self.execution_kind))
        if self.requester_id != self.env.user or self.state not in ('draft', 'returned'):
            raise AccessError(self.env._('Only the requester can edit an open draft.'))

    def _event(self, kind, comment=''):
        clean = {key: value for key, value in self.env.context.items() if not key.startswith('default_')}
        return self.env['liwan.operation.event'].with_context(clean, _operations_write=TOKEN).create({'request_id': self.id, 'company_id': self.company_id.id, 'kind': kind, 'comment': comment, 'actor_id': self.env.uid, 'cycle': self.cycle, 'evidence': {'process_revision': self.process_revision, 'stages': self.stage_snapshot or [], 'review_statuses': [{'sequence': r.sequence, 'status': r.status} for r in self.review_ids.sorted('sequence')], 'execution_count': self.execution_count}})

    def action_update(self, revision, name, description):
        self._editable()
        self.lock_for_update()
        self.invalidate_recordset()
        check_revision(self, revision)
        self.write({'name': name, 'description': description})
        return self

    def action_submit(self, revision):
        self._editable()
        with self.env.cr.savepoint():
            lock_or_conflict(self, 'write')
            check_revision(self, revision)
            process = self._operations_published_process(self.process_id.id, self.company_id)
            if not process:
                raise ValidationError(self.env._('The process must be published before submission.'))
            process.lock_for_update()
            process.invalidate_recordset()
            if process.state != 'published':
                raise ValidationError(self.env._('The process must be published before submission.'))
            self._operations_prepare_submission(process)
            definitions = self.env['tier.definition'].search([('operations_process_id', '=', process.id), ('operations_revision', '=', process.revision)], order='sequence desc')
            if not definitions:
                raise ValidationError(self.env._('The process has no approval stages.'))
            snapshot = []
            participants = self.requester_id
            subjects = self._operations_subject_users()
            for sequence, definition in enumerate(definitions, 1):
                resolver = definition.operations_reviewer_resolver or None
                entry = None
                if resolver:
                    entry = process._operations_reviewer_resolver(process.execution_kind, resolver)
                    if not entry:
                        raise ValidationError(self.env._('This reviewer resolver is not available.'))
                    capability, candidates = entry['capability'], self._operations_resolve_reviewers(resolver)
                else:
                    capability, candidates = process._operations_named_review_capability(), definition.operations_reviewer_ids
                service = self.env['liwan.access.service']
                users = candidates.filtered(lambda u: u.active and not u.share and self.company_id.id in service._liwan_membership_company_ids(u) and u != self.requester_id and u not in subjects)
                users = self._operations_eligible_reviewers(users, capability)
                skipped = not users and bool(entry and entry.get('skip_when_empty'))
                if not users and not skipped:
                    raise process._operations_missing_reviewer(definition)
                participants |= users
                snapshot.append({'sequence': sequence, 'name': definition.name, 'reviewer_ids': users.ids, 'resolver': resolver, 'capability': capability, 'skipped': skipped})
            if all(stage['skipped'] for stage in snapshot):
                raise ValidationError(self.env._('Every stage of the process has no eligible reviewer.'))
            if self.review_ids:
                super().restart_validation()
            self._ops_write({'process_revision': process.revision, 'process_name': process.name, 'execution_kind': process.execution_kind, 'participant_ids': [Command.set(participants.ids)], 'stage_snapshot': snapshot, 'stage_approval_mode': process.stage_approval_mode, 'cycle': self.cycle + 1})
            super().request_validation()
            if len(self.review_ids) != len(snapshot):
                raise ValidationError(self.env._('The configured approval stages could not be created.'))
            self._ops_write({'state': 'pending', 'revision': self.revision + 1})
            self._event('submitted')
            for stage in snapshot:
                if stage['skipped']:
                    self._event('stage_skipped', stage['name'])
        if self._operations_notify_participants():
            self._notify_current_reviewers()
        return self

    def _prepare_tier_review_vals(self, definition, sequence):
        vals = super()._prepare_tier_review_vals(definition, sequence)
        if self.stage_snapshot[sequence - 1]['skipped']:
            # A skipped stage is recorded as already approved, by nobody, so it never blocks the next stage.
            vals.update(status='approved', reviewed_date=fields.Datetime.now())
        return vals

    def _operations_notify_participants(self):
        """Owning applications without an Operations link can opt out of its notifications."""
        return True

    def _operations_open_stages(self):
        """The snapshot entries of the stages still to be decided, the current one first."""
        self.ensure_one()
        reviews = self.review_ids.filtered(lambda review: review.status in ('pending', 'waiting')).sorted('sequence')
        return [self.stage_snapshot[review.sequence - 1] for review in reviews]

    def _notify_current_reviewers(self):
        # Delivery belongs to the installed notification integration.
        return

    def _notify_requester(self):
        # Delivery belongs to the installed notification integration.
        return

    def _decidable_reviews(self):
        """The open reviews the current user may decide, from the current stage on.

        Snapshot membership and the stage's own capability are both necessary. A later stage counts
        only while every stage before it, from the current one, is authorized too. Vendor support decides none,
        even when a snapshot taken earlier names it.
        """
        service = self.env['liwan.access.service']
        decidable = self.env['tier.review']
        if not service._liwan_may_decide():
            return decidable
        for review in self._tier_eligible_reviews(self.review_ids).sorted('sequence'):
            in_snapshot = 0 < review.sequence <= len(self.stage_snapshot) and self.env.uid in self.stage_snapshot[review.sequence - 1]['reviewer_ids']
            if not (in_snapshot and service._liwan_has_capability(self.env.user, self._operations_stage_capability(review.sequence), record=self)):
                break
            decidable |= review
        return decidable

    def _compute_can_review(self):
        super()._compute_can_review()
        if not self.env['liwan.access.service']._liwan_may_decide():
            self.can_review = False

    def _is_stage_reviewer(self):
        """Whether the current user is a snapshot reviewer of a stage and holds that stage's capability."""
        service = self.env['liwan.access.service']
        return any(
            self.env.uid in stage['reviewer_ids'] and service._liwan_has_capability(self.env.user, stage['capability'], record=self)
            for stage in self.stage_snapshot or []
        )

    def _decision_guard(self, revision):
        # The stage's own capability authorizes the decision; no generic read capability is demanded on top.
        self._guard()
        lock_or_conflict(self)
        check_revision(self, revision)
        if self.state != 'pending' or self.requester_id == self.env.user:
            raise AccessError(self.env._('This request is not available for your decision.'))
        eligible = self._decidable_reviews()
        if not eligible:
            raise AccessError(self.env._('Only the current stage reviewer can decide this request.'))
        return eligible

    def _execute_approved(self):
        if self.execution_kind != 'approval':
            raise UserError(self.env._('This execution action is not available.'))
        return True

    def action_approve(self, revision, comment=''):
        self.ensure_one()
        self.env['liwan.access.service']._liwan_require_decider()
        require(self.env, feature=self._operations_feature(self.execution_kind))
        try:
            with self.env.cr.savepoint():
                reviews = self._decision_guard(revision)
                if self.stage_approval_mode == 'per_stage':
                    # Only the current stage; a reviewer of the next stage decides it separately.
                    reviews = reviews.sorted('sequence')[:1]
                super()._validate_tier(reviews)
                if not reviews.filtered(lambda review: review.status == 'approved'):
                    raise AccessError(self.env._('Only the current stage reviewer can decide this request.'))
                self.review_ids._update_review_status()
                self._event('approved', text(self.env, comment, 'comment', 4000))
                if self.validation_status == 'validated':
                    # Claim inside the same locked savepoint before invoking the private hook.
                    self._ops_write({'execution_count': self.execution_count + 1})
                    try:
                        self._execute_approved()
                    except (UserError, ValidationError, AccessError) as exc:
                        raise OperationExecutionError(str(exc)) from exc
                    self._ops_write({'state': 'done'})
                    self._event('executed')
                self._ops_write({'revision': self.revision + 1})
        except OperationExecutionError:
            self.invalidate_recordset()
            # The history row is worded by its kind; a stored sentence would be fixed in one language.
            self._event('execution_failed')
            raise
        if self._operations_notify_participants():
            if self.state == 'pending':
                self._notify_current_reviewers()
            else:
                self._notify_requester()
        return self

    def _negative_decision(self, revision, comment, state):
        try:
            with self.env.cr.savepoint():
                reviews = self._decision_guard(revision)
                note = text(self.env, comment, 'comment', 4000, True)
                super()._rejected_tier(reviews)
                if not reviews.filtered(lambda review: review.status == 'rejected'):
                    raise AccessError(self.env._('Only the current stage reviewer can decide this request.'))
                self._ops_write({'state': state, 'revision': self.revision + 1})
                self._event(state, note)
                if state == 'rejected':
                    try:
                        self._execute_rejected()
                    except (UserError, ValidationError, AccessError) as exc:
                        raise OperationExecutionError(str(exc)) from exc
        except OperationExecutionError:
            self.invalidate_recordset()
            self._event('execution_failed')
            raise
        if self._operations_notify_participants():
            self._notify_requester()
        return self

    def action_reject(self, revision, comment):
        self.env['liwan.access.service']._liwan_require_decider()
        return self._negative_decision(revision, comment, 'rejected')

    def action_return(self, revision, comment):
        self.env['liwan.access.service']._liwan_require_decider()
        return self._negative_decision(revision, comment, 'returned')

    def action_withdraw(self, revision, comment=''):
        self._guard(self._operations_creation_capability(self.execution_kind))
        with self.env.cr.savepoint():
            lock_or_conflict(self, 'write')
            check_revision(self, revision)
            if self.requester_id != self.env.user or self.state not in ('draft', 'pending', 'returned'):
                raise AccessError(self.env._('Only the requester can withdraw an open request.'))
            self._ops_write({'state': 'withdrawn', 'revision': self.revision + 1})
            self._event('withdrawn', text(self.env, comment, 'comment', 4000))
        return self

    def _operations_close_externally(self, reason):
        """Close an open request because its subject was decided outside the workflow.

        Terminal like a withdrawal but run by the bridge that owns the subject, with its context token;
        it executes nothing and leaves an audit event naming the outside decision.
        """
        self.ensure_one()
        if self.env.context.get('operations_external_close') is not EXTERNAL_CLOSE:
            raise AccessError(self.env._('Only the owning application can close a request externally.'))
        if self.state not in ('draft', 'pending', 'returned'):
            return self
        self._ops_write({'state': 'withdrawn', 'revision': self.revision + 1})
        self._event('closed_externally', text(self.env, reason, 'reason', 4000))
        return self

    # The generic engine RPC buttons cannot bypass the LiwanOS capability/revision flow.
    def request_validation(self):
        raise AccessError(self.env._('Use the operations submit action.'))

    def validate_tier(self):
        raise AccessError(self.env._('Use the operations approve action.'))

    def reject_tier(self):
        raise AccessError(self.env._('Use the operations reject action.'))

    def restart_validation(self):
        raise AccessError(self.env._('Use the operations resubmission action.'))

    def _validate_tier(self, tiers=False):
        raise AccessError(self.env._('Use the operations approve action.'))

    def _rejected_tier(self, tiers=False):
        raise AccessError(self.env._('Use the operations reject action.'))

    def _allow_to_remove_reviews(self, values):
        # OCA's documented workflow hook clears reviews on return/cancel. LiwanOS
        # keeps the current cycle's evidence until explicit resubmission; its
        # immutable event log retains every previous decision across cycles.
        return False

    def _operations_allowed_actions(self):
        self.ensure_one()
        service = self.env['liwan.access.service']
        entitlement = self.env['liwan.entitlement.service']
        feature = self._operations_feature(self.execution_kind)
        feature_writable = (
            entitlement._liwan_effective_state() == 'active' if feature is False
            else entitlement._liwan_feature_write(feature)
        )
        writable = self.company_id == self.env.company and feature_writable and self.env.user.active
        creator = writable and self.requester_id == self.env.user and service._liwan_has_capability(self.env.user, self._operations_creation_capability(self.execution_kind), record=self)
        reviewer = writable and self.state == 'pending' and self.requester_id != self.env.user and bool(self._decidable_reviews())
        editable = creator and self.state in ('draft', 'returned')
        return {'edit': bool(editable), 'submit': bool(editable), 'approve': bool(reviewer), 'reject': bool(reviewer), 'return': bool(reviewer), 'withdraw': bool(creator and self.state in ('draft', 'returned', 'pending'))}


class OperationEvent(models.Model):
    _name = 'liwan.operation.event'
    _description = 'Operation audit event'
    _liwan_scope = 'company'
    _check_company_auto = True
    _order = 'id'

    request_id = fields.Many2one(
        'liwan.operation.request', required=True, ondelete='restrict', check_company=True, index=True,
    )
    company_id = fields.Many2one('res.company', required=True, index=True)
    kind = fields.Char(required=True)
    comment = fields.Text(default='')
    actor_id = fields.Many2one('res.users', required=True, index=True)
    cycle = fields.Integer(required=True)
    evidence = fields.Json(readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        if not trusted(self.env):
            raise AccessError(self.env._('Audit evidence is server controlled.'))
        return super().create(vals_list)

    def write(self, vals):
        raise AccessError(self.env._('Audit evidence is immutable.'))

    def unlink(self):
        raise AccessError(self.env._('Audit evidence must be preserved.'))
