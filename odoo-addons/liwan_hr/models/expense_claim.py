# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, LockError, ValidationError

from .expense_constants import KIND, WRITE_CONTEXT, WRITE_TOKEN
from odoo.addons.liwan_api.controllers.common import ApiError

# The fields a claimant writes on their own draft claim; everything else moves only through an action method.
CREATE_FIELDS = frozenset({'employee_id', 'date', 'funding', 'custody_id', 'line_ids'})
EDIT_FIELDS = frozenset({'date', 'funding', 'custody_id', 'line_ids', 'revision'})
# The states whose claims still hold part of their custody: a claim reserves it from submit until it posts.
RESERVING_STATES = ('submitted', 'approved')
# The states of a claim before accounting; the finance bridge adds posted and paid.
CLAIM_STATES = [
    ('draft', 'Draft'), ('submitted', 'Submitted'), ('approved', 'Approved'),
    ('refused', 'Refused'), ('cancelled', 'Cancelled'),
]


class LiwanHrExpenseClaim(models.Model):
    """One expense claim of an employee: lines with receipts, approved by their manager or a process, then posted.

    The claimant writes only their own draft. A state, a decision or an accounting link is written by an action
    method that holds the write token, so a claim is never moved behind its lifecycle.
    """

    _name = 'liwan.hr.expense.claim'
    _inherit = ['liwan.hr.expense.revisioned']
    _description = 'LiwanOS HR expense claim'
    _liwan_scope = 'company'
    _order = 'date desc, id desc'

    name = fields.Char(readonly=True, copy=False, index=True)
    employee_id = fields.Many2one('hr.employee', required=True, ondelete='restrict', index=True)
    company_id = fields.Many2one(related='employee_id.company_id', store=True, index=True)
    # Stored so a record rule scopes a claimant to their own claims without reading the employee record.
    employee_user_id = fields.Many2one(related='employee_id.user_id', store=True, index=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    date = fields.Date(required=True, default=fields.Date.context_today)
    state = fields.Selection(CLAIM_STATES, required=True, default='draft', index=True, copy=False)
    funding = fields.Selection(
        [('out_of_pocket', 'Out of pocket'), ('custody', 'Custody')], required=True, default='out_of_pocket',
    )
    custody_id = fields.Many2one('liwan.hr.custody', ondelete='restrict', index='btree_not_null')
    line_ids = fields.One2many('liwan.hr.expense.line', 'claim_id')
    line_count = fields.Integer(compute='_compute_line_count')
    total = fields.Monetary(currency_field='currency_id', compute='_compute_total', store=True)
    # How this claim was approved, fixed at submit: a later settings change never rewrites it.
    approval_mode = fields.Selection(
        [('auto', 'Automatic'), ('manager', 'Direct manager'), ('process', 'Approval process')],
        readonly=True, copy=False,
    )
    submitted_at = fields.Datetime(readonly=True, copy=False)
    decided_by_id = fields.Many2one('res.users', readonly=True, copy=False)
    decided_at = fields.Datetime(readonly=True, copy=False)
    refused_by_id = fields.Many2one('res.users', readonly=True, copy=False)
    refused_at = fields.Datetime(readonly=True, copy=False)
    refusal_reason = fields.Text(readonly=True, copy=False)
    # Existence only: whether an entry of this claim waits for finance, whatever the caller may read. The finance
    # bridge computes it; without it nothing ever waits.
    liwan_staged = fields.Boolean(compute='_compute_staged', compute_sudo=True)
    # The approval request of the published process that decides this claim; empty in the other modes.
    liwan_approval_request_id = fields.Many2one(
        'liwan.operation.request', readonly=True, copy=False, ondelete='set null', index='btree_not_null',
    )

    _custody_matches_funding = models.Constraint(
        "CHECK((funding = 'custody') = (custody_id IS NOT NULL))",
        'a custody claim names its custody and an out-of-pocket claim names none',
    )

    @api.depends('line_ids.amount')
    def _compute_total(self):
        for claim in self:
            claim.total = sum(claim.line_ids.mapped('amount'))

    @api.depends('line_ids')
    def _compute_line_count(self):
        for claim in self:
            claim.line_count = len(claim.line_ids)

    @api.constrains('employee_id')
    def _check_employee_active(self):
        for claim in self:
            if not claim.employee_id.active:
                raise ValidationError(self.env._('An archived employee cannot claim expenses.'))

    @api.constrains('custody_id', 'employee_id')
    def _check_custody_owner(self):
        for claim in self.filtered('custody_id'):
            if claim.custody_id.employee_id != claim.employee_id:
                raise ValidationError(self.env._('A claim is paid from the claimant\'s own custody.'))

    # --- the write gate ----------------------------------------------------------------------------------

    def _liwan_is_claimant(self):
        """Every claim is the caller's own and the caller may claim expenses in its company."""
        return all(
            claim.employee_user_id == self.env.user and self._liwan_can('hr.expenses.submit', claim.company_id)
            for claim in self
        )

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.is_superuser():
            for vals in vals_list:
                employee = self.env['hr.employee'].browse(vals.get('employee_id'))
                if (set(vals) - CREATE_FIELDS or employee.user_id != self.env.user
                        or not self._liwan_can('hr.expenses.submit', employee.company_id)):
                    raise AccessError(self.env._('A claim is filed by its own employee.'))
        for vals in vals_list:
            vals['name'] = self.env['ir.sequence'].next_by_code(self._name) or self.env._('New')
        return super().create(vals_list)

    def write(self, vals):
        if not self._liwan_open() and (
            set(vals) - EDIT_FIELDS or any(claim.state != 'draft' for claim in self) or not self._liwan_is_claimant()
        ):
            raise AccessError(self.env._('Only the claimant edits a draft claim.'))
        return super().write(vals)

    def unlink(self):
        if not self.env.is_superuser():
            raise AccessError(self.env._('Claims are cancelled, never deleted.'))
        return super().unlink()

    # --- the lifecycle HR owns: draft, submit, decide, withdraw, cancel -----------------------------------
    # The finance bridge adds posting and payment through the same helpers: ``_liwan_begin`` locks and checks the
    # revision, ``_liwan_save`` moves the state, and ``_liwan_allowed_actions`` / ``_liwan_finance_view`` are overridden.

    def _liwan_begin(self, revision, *states):
        """Lock the claim, re-read it and check it is at ``revision`` in one of ``states``; answers it with the write token.

        Every transition starts here, so two requests that read the same revision cannot both move it: the loser of
        the lock or of the revision answers 409.
        """
        self.ensure_one()
        try:
            self.lock_for_update(allow_referencing=True)
        except LockError:
            raise ApiError(409, 'conflict', 'another change to this claim is in progress; try again') from None
        self.invalidate_recordset()
        if revision != self.revision or self.state not in states:
            raise ApiError(409, 'conflict', 'the claim changed; reload before saving')
        return self.with_context(**{WRITE_CONTEXT: WRITE_TOKEN})

    def _liwan_require_claimant(self):
        if not self._liwan_is_claimant():
            raise AccessError(self.env._('Only the claimant does this.'))

    def _liwan_require_other_than_claimant(self):
        """The claimant never books or pays their own claim, whatever else they hold."""
        if self.employee_user_id == self.env.user:
            raise AccessError(self.env._('Another user books and pays a claim.'))

    @api.model
    def _liwan_line_commands(self, company, lines, existing=None):
        """The commands that make a claim's lines exactly ``lines``: an entry with an ``id`` updates that line, one without creates, a line left out is deleted."""
        existing = existing if existing is not None else self.env['liwan.hr.expense.line']
        currency = company.currency_id
        wanted = {line['category_id'] for line in lines}
        if self.env['liwan.hr.expense.category'].search_count([('company_id', '=', company.id), ('id', 'in', list(wanted))]) != len(wanted):
            raise ApiError(422, 'invalid', 'a line names a category that is not available', field='lines')
        kept, commands = set(), []
        for line in lines:
            vals = {
                'date': line['date'], 'category_id': line['category_id'], 'description': line['description'],
                'merchant': line.get('merchant') or False, 'amount': currency.round(line['amount']),
            }
            if currency.is_zero(vals['amount']):
                raise ApiError(422, 'invalid', 'a line amount must be a positive amount', field='lines')
            if 'id' in line:
                if line['id'] not in existing.ids or line['id'] in kept:
                    raise ApiError(422, 'invalid', 'a line id does not belong to this claim', field='lines')
                kept.add(line['id'])
                commands.append(Command.update(line['id'], vals))
            else:
                commands.append(Command.create(vals))
        commands.extend(Command.delete(line.id) for line in existing if line.id not in kept)
        return commands

    @api.model
    def _liwan_check_funding(self, employee, funding, custody_id):
        """A custody claim names a custody of its own claimant, in a company that uses custody."""
        if (funding == 'custody') != bool(custody_id):
            raise ApiError(422, 'invalid', 'a custody claim names its custody and an out-of-pocket claim names none', field='custody_id')
        if funding != 'custody':
            return
        if self.env['liwan.hr.expense.settings']._liwan_effective(employee.company_id)['custody'] != 'on':
            raise ApiError(409, 'custody_off', 'custody is not used in this company')
        if not self.env['liwan.hr.custody'].search_count([('id', '=', custody_id), ('employee_id', '=', employee.id)]):
            raise ApiError(422, 'invalid', 'custody_id is not a custody of the claimant', field='custody_id')

    @api.model
    def action_create(self, vals):
        """File a draft claim for ``vals['employee_id']`` (the caller's own employee): the day, the funding and the lines."""
        employee = self.env['hr.employee'].browse(vals['employee_id'])
        self._liwan_check_funding(employee, vals['funding'], vals.get('custody_id'))
        lines = vals.get('lines')
        return self.create({
            'employee_id': employee.id, 'date': vals['date'], 'funding': vals['funding'],
            'custody_id': vals.get('custody_id') or False,
            'line_ids': self._liwan_line_commands(employee.company_id, lines) if lines else [],
        })

    def action_edit(self, revision, vals):
        """Change the day, the funding or the lines of a draft at ``revision``; ``vals['lines']`` replaces the whole set."""
        self._liwan_require_claimant()
        claim = self._liwan_begin(revision, 'draft')
        funding = vals.get('funding', claim.funding)
        custody_id = vals.get('custody_id', claim.custody_id.id if funding == 'custody' else False)
        write = {key: vals[key] for key in ('date',) if key in vals}
        if {'funding', 'custody_id'} & set(vals):
            self._liwan_check_funding(claim.employee_id, funding, custody_id)
            write.update(funding=funding, custody_id=custody_id or False)
        if 'lines' in vals:
            # A receipt belongs to its line: the ones of a line that is dropped go with it.
            dropped = claim.line_ids.filtered(lambda line: line.id not in {entry.get('id') for entry in vals['lines']})
            self.env['ir.attachment'].search([('res_model', '=', dropped._name), ('res_id', 'in', dropped.ids)]).unlink()
            write['line_ids'] = claim._liwan_line_commands(claim.company_id, vals['lines'], claim.line_ids)
        return claim._liwan_save(revision, write)

    def action_cancel(self, revision):
        """Cancel a draft the claimant no longer wants; a claim past draft is withdrawn first."""
        self._liwan_require_claimant()
        return self._liwan_begin(revision, 'draft')._liwan_save(revision, {'state': 'cancelled'})

    def action_withdraw(self, revision):
        """Take a submitted claim back to a draft: no decision has been made on it yet."""
        self._liwan_require_claimant()
        claim = self._liwan_begin(revision, 'submitted')
        with self.env.cr.savepoint():
            if claim.liwan_approval_request_id:
                request = claim._liwan_approval_request()
                if request.state == 'pending':
                    request.with_context(**{WRITE_CONTEXT: WRITE_TOKEN}).action_withdraw(request.revision)
            return claim._liwan_save(revision, {
                'state': 'draft', 'approval_mode': False, 'submitted_at': False, 'liwan_approval_request_id': False,
            })

    def action_submit(self, revision):
        """Send a draft for approval: the receipts, the custody and the approver are checked, then it is submitted or, under the policy, approved at once."""
        self._liwan_require_claimant()
        claim = self._liwan_begin(revision, 'draft')
        policy = self.env['liwan.hr.expense.settings']._liwan_effective(claim.company_id)
        if not claim.line_ids:
            raise ApiError(422, 'invalid', 'add at least one line before submitting', field='lines')
        claim._liwan_check_receipts(policy)
        claim._liwan_check_custody_balance(policy)
        mode = claim._liwan_approval_mode(policy)
        now = fields.Datetime.now()
        vals = {'submitted_at': now, 'approval_mode': mode, 'state': 'approved' if mode == 'auto' else 'submitted'}
        if mode == 'auto':
            vals['decided_at'] = now
        with self.env.cr.savepoint():
            claim._liwan_save(revision, vals)
            if mode == 'process':
                claim._liwan_file_request(policy)
        return claim

    def _liwan_receipt_required(self, line, policy):
        """The category overrides the company policy; ``above_amount`` compares the line's own amount."""
        override = line.category_id.requires_receipt
        if override:
            return override == 'required'
        if policy['receipt_required'] == 'above_amount':
            return self.currency_id.compare_amounts(line.amount, policy['receipt_threshold'] or 0) > 0
        return policy['receipt_required'] == 'always'

    def _liwan_check_receipts(self, policy):
        self.ensure_one()
        have = {
            attachment.res_id for attachment in self.env['ir.attachment'].search([
                ('res_model', '=', 'liwan.hr.expense.line'), ('res_id', 'in', self.line_ids.ids), ('type', '=', 'binary'),
            ])
        }
        missing = self.line_ids.filtered(lambda line: line.id not in have and self._liwan_receipt_required(line, policy))
        if missing:
            raise ApiError(422, 'receipt_required', f'attach a receipt to: {missing[0].description}', field='lines')

    def _liwan_check_custody_balance(self, policy):
        """A custody claim fits what the custody still holds after the claims already waiting on it; the custody row is locked."""
        self.ensure_one()
        if self.funding != 'custody':
            return
        if policy['custody'] != 'on':
            raise ApiError(409, 'custody_off', 'custody is not used in this company')
        custody = self.custody_id
        # Touching the custody row makes a concurrent submit, return or close that read its claims before this one
        # committed fail on the lock instead of passing the balance check on a stale snapshot.
        custody._liwan_touch()
        if custody.state != 'issued' or custody.employee_id != self.employee_id:
            raise ApiError(422, 'custody_insufficient', 'the custody has not been issued to the claimant', field='custody_id')
        if self.currency_id.compare_amounts(self.total, custody.balance - custody._liwan_held_by_claims(exclude=self)) > 0:
            raise ApiError(422, 'custody_insufficient', 'the claim is more than the custody still holds', field='custody_id')

    # --- approval ----------------------------------------------------------------------------------------

    def _liwan_approval_mode(self, policy):
        """How this claim is approved: at once, by the direct manager (or the approvers), or by the published process."""
        self.ensure_one()
        threshold = policy['claim_threshold']
        if policy['claim_approval'] == 'off' or (
            threshold is not None and self.currency_id.compare_amounts(self.total, threshold) < 0
        ):
            return 'auto'
        if policy['claim_approval'] == 'manager':
            if not self._liwan_manager_deciders():
                raise ApiError(422, 'no_approver', 'no one can approve this claim: the employee has no manager and no one holds the approval permission')
            return 'manager'
        return 'process'

    def _liwan_manager_deciders(self):
        """The users who decide a claim in manager mode: the direct manager, or the approve holders when there is none.

        Vendor support decides none: an employee it is named the manager of has no manager here.
        """
        self.ensure_one()
        service = self.env['liwan.access.service']
        claimant = self.employee_user_id

        def eligible(users, *keys):
            return users.filtered(lambda user: (
                user != claimant and user.active and not user.share and not service._liwan_is_vendor_support(user)
                and any(service._liwan_has_capability(user, key, company=self.company_id) for key in keys)
            ))

        manager = eligible(self.employee_id.parent_id.user_id, 'hr.expenses.submit', 'hr.expenses.approve')
        return manager or eligible(self.env.ref('liwan_hr.group_cap_hr_expenses_approve').user_ids, 'hr.expenses.approve')

    def _liwan_approval_request(self):
        """The approval request of this claim the caller may see, or an empty recordset."""
        self.ensure_one()
        if not self.liwan_approval_request_id:
            return self.env['liwan.operation.request']
        return self.env['liwan.operation.request'].search([('id', '=', self.liwan_approval_request_id.id)], limit=1)

    def _liwan_file_request(self, policy):
        """Open the approval request of the published process for this just-submitted claim."""
        self.ensure_one()
        process = self.env['liwan.operation.process'].search([
            ('id', '=', policy['process_id'] or 0), ('company_id', '=', self.company_id.id),
            ('execution_kind', '=', KIND), ('state', '=', 'published'),
        ], limit=1)
        if not process:
            raise ApiError(422, 'approval_process_missing', 'the expense approval process is not published; ask the administrator', field='process_id')
        requests = self.env['liwan.operation.request'].with_company(self.company_id)
        record = requests.create({
            'name': self.env._('Expense claim %(name)s: %(employee)s', name=self.name, employee=self.employee_id.name)[:200],
            'process_id': process.id, 'target_id': self.id,
        })
        record.action_submit(record.revision)
        self.write({'liwan_approval_request_id': record.id})

    def _liwan_decide(self, approved, reason=False):
        """Record the decision of the caller; the callers have checked who may decide.

        The approver stays on the claim a later refusal does not overwrite: the refuser is recorded apart.
        """
        self.ensure_one()
        now = fields.Datetime.now()
        who = {'decided_by_id': self.env.uid, 'decided_at': now} if approved else {'refused_by_id': self.env.uid, 'refused_at': now}
        return self.write({
            **who, 'state': 'approved' if approved else 'refused', 'refusal_reason': False if approved else reason,
            'revision': self.revision + 1,
        })

    def _liwan_manager_decision(self, revision):
        """The claim, locked at ``revision`` and submitted, for its direct manager (or the approvers) to decide."""
        self.ensure_one()
        claim = self._liwan_begin(revision, 'submitted')
        if claim.approval_mode == 'process':
            raise ApiError(409, 'governed_by_process', 'this claim is decided through its approval process')
        if self.env.user not in claim._liwan_manager_deciders():
            raise AccessError(self.env._('This claim is decided by its manager.'))
        return claim

    def action_approve(self, revision):
        self.env['liwan.access.service']._liwan_require_decider()
        self._liwan_manager_decision(revision)._liwan_decide(True)
        return self

    @api.depends_context('uid')
    def _compute_staged(self):
        self.liwan_staged = False

    def _liwan_has_staged(self):
        self.invalidate_recordset(['liwan_staged'])
        return self.liwan_staged

    def _liwan_can_refuse_approved(self):
        """An approve holder of the customer other than the claimant may still refuse a claim that is approved and not yet posted."""
        self.ensure_one()
        return (
            self.employee_user_id != self.env.user and self.env['liwan.access.service']._liwan_may_decide()
            and self._liwan_can('hr.expenses.approve', self.company_id)
        )

    def action_refuse(self, revision, reason):
        """Refuse a submitted claim as its decider, or an approved one as an approve holder while no entry of it waits
        for finance and no approval process governs it (terminal).

        Anyone else meets the claim as it stands for the direct manager: a decided claim is a conflict.
        """
        self.env['liwan.access.service']._liwan_require_decider()
        self.ensure_one()
        if self.state == 'approved' and self._liwan_can_refuse_approved():
            claim = self._liwan_begin(revision, 'approved')
            if claim.approval_mode == 'process':
                raise ApiError(409, 'governed_by_process', 'this claim was decided through its approval process')
            if claim._liwan_has_staged():
                raise ApiError(409, 'conflict', 'an entry of this claim waits for finance; finance cancels it first')
        else:
            claim = self._liwan_manager_decision(revision)
        claim._liwan_decide(False, reason)
        return self

    def action_decide(self, revision, approved, reason=False):
        """A reviewer of the approval process decides a claim in ``process`` mode, through its approval request."""
        self.env['liwan.access.service']._liwan_require_decider()
        self.ensure_one()
        claim = self._liwan_begin(revision, 'submitted')
        request = claim._liwan_approval_request()
        if claim.approval_mode != 'process' or request.state != 'pending':
            raise ApiError(409, 'conflict', 'this claim is not waiting on an approval process')
        (request.action_approve if approved else request.action_reject)(request.revision, reason or '')
        return self

    # --- what the answer shows ---------------------------------------------------------------------------

    def _liwan_allowed_actions(self):
        """What the caller may do with this claim now; the finance bridge appends post and pay."""
        self.ensure_one()
        actions = []
        if self._liwan_is_claimant():
            if self.state == 'draft':
                actions += ['edit', 'submit', 'cancel']
            elif self.state == 'submitted':
                actions.append('withdraw')
        if self.state == 'submitted' and self.approval_mode == 'manager' and self.env.user in self._liwan_manager_deciders():
            actions += ['approve', 'refuse']
        if self.state == 'approved' and self.approval_mode != 'process' and self._liwan_can_refuse_approved() and not self._liwan_has_staged():
            actions.append('refuse')
        return actions

    def _liwan_finance_view(self):
        """The accounting block of the answer: none without the finance bridge, which overrides it."""
        return
