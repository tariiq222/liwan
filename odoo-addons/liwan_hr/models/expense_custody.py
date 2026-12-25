# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import AccessError, LockError, ValidationError

from .expense_claim import RESERVING_STATES
from .expense_constants import POSTED, WRITE_CONTEXT, WRITE_TOKEN
from odoo.addons.liwan_api.controllers.common import ApiError

CREATE_FIELDS = frozenset({'employee_id', 'amount', 'purpose'})
EDIT_FIELDS = frozenset({'amount', 'purpose', 'revision'})
# A custody the employee still holds or is about to hold: it counts against the company's limit per employee.
OPEN_STATES = ('draft', 'issued')


class LiwanHrCustody(models.Model):
    """Money the company hands an employee to spend for it (an advance, a petty cash).

    HR drafts it; the finance bridge issues it, takes returns and closes it. The employee settles it with claims
    funded from the custody, and holds the balance until the claims and returns have used the whole amount.
    """

    _name = 'liwan.hr.custody'
    _inherit = ['liwan.hr.expense.revisioned']
    _description = 'LiwanOS HR custody'
    _liwan_scope = 'company'
    _order = 'id desc'

    name = fields.Char(readonly=True, copy=False, index=True)
    employee_id = fields.Many2one('hr.employee', required=True, ondelete='restrict', index=True)
    company_id = fields.Many2one(related='employee_id.company_id', store=True, index=True)
    # Stored so a record rule scopes an employee to their own custody without reading the employee record.
    employee_user_id = fields.Many2one(related='employee_id.user_id', store=True, index=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    amount = fields.Monetary(currency_field='currency_id', required=True)
    purpose = fields.Text(required=True)
    state = fields.Selection(
        [('draft', 'Draft'), ('cancelled', 'Cancelled')], required=True, default='draft', index=True, copy=False,
    )
    issued_at = fields.Datetime(readonly=True, copy=False)
    claim_ids = fields.One2many('liwan.hr.expense.claim', 'custody_id')
    return_ids = fields.One2many('liwan.hr.custody.return', 'custody_id')
    # What the employee still holds: the amount less the posted claims and the posted returns.
    balance = fields.Monetary(currency_field='currency_id', compute='_compute_balance')
    # Existence only: whether a document of this custody waits for finance, whatever the caller may read. The finance
    # bridge computes it; without it nothing ever waits.
    liwan_staged = fields.Boolean(compute='_compute_staged', compute_sudo=True)

    _amount_positive = models.Constraint('CHECK(amount > 0)', 'a custody amount must be positive')

    @api.depends('amount', 'claim_ids.state', 'claim_ids.total', 'return_ids.state', 'return_ids.amount')
    def _compute_balance(self):
        for custody in self:
            spent = sum(custody.claim_ids.filtered(lambda claim: claim.state == POSTED).mapped('total'))
            returned = sum(custody._liwan_posted_returns().mapped('amount'))
            custody.balance = custody.amount - spent - returned

    @api.depends_context('uid')
    def _compute_staged(self):
        self.liwan_staged = False

    def _liwan_has_staged(self):
        self.invalidate_recordset(['liwan_staged'])
        return self.liwan_staged

    def _liwan_held_by_claims(self, exclude=None):
        """What the submitted and approved claims on this custody still hold of it, ``exclude`` left out."""
        return sum(
            claim.total for claim in self.claim_ids if claim.state in RESERVING_STATES and claim != exclude
        )

    def _liwan_returnable(self):
        """What the employee holds and no claim is waiting on: the most a return or a close can take back."""
        self.ensure_one()
        return self.balance - self._liwan_held_by_claims()

    def _liwan_posted_returns(self):
        """The returns that moved money back, newest first."""
        return self.return_ids.filtered(lambda entry: entry.state == POSTED)

    @api.constrains('employee_id')
    def _check_employee_active(self):
        for custody in self:
            if not custody.employee_id.active:
                raise ValidationError(self.env._('Custody cannot be given to an archived employee.'))

    # --- the write gate ----------------------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.is_superuser():
            for vals in vals_list:
                employee = self.env['hr.employee'].browse(vals.get('employee_id'))
                if set(vals) - CREATE_FIELDS or not self._liwan_can('hr.custody.manage', employee.company_id):
                    raise AccessError(self.env._('Custody is drafted by its managers.'))
        for vals in vals_list:
            vals['name'] = self.env['ir.sequence'].next_by_code(self._name) or self.env._('New')
        return super().create(vals_list)

    def write(self, vals):
        if not self._liwan_open() and (
            set(vals) - EDIT_FIELDS or any(
                custody.state != 'draft' or not self._liwan_can('hr.custody.manage', custody.company_id)
                for custody in self
            )
        ):
            raise AccessError(self.env._('Only a draft custody is edited, by its managers.'))
        return super().write(vals)

    def unlink(self):
        if not self.env.is_superuser():
            raise AccessError(self.env._('Custody is cancelled, never deleted.'))
        return super().unlink()

    # --- the lifecycle HR owns: draft, edit, cancel -------------------------------------------------------
    # The finance bridge extends it (issue, return, close) through the same helpers: it locks the employee and
    # checks the limit with ``_liwan_check_limit``, and it moves the state with ``_liwan_save`` under the write token.

    @api.model
    def _liwan_exists_in(self, company, states):
        """Whether ``company`` has a custody in ``states``, whatever the caller's record rules let the caller read."""
        self.flush_model(['company_id', 'state'])
        self.env.cr.execute(
            'SELECT 1 FROM liwan_hr_custody WHERE company_id = %s AND state IN %s LIMIT 1', [company.id, tuple(states)],
        )
        return bool(self.env.cr.rowcount)

    @api.model
    def _liwan_is_on(self):
        return self.env['liwan.hr.expense.settings']._liwan_effective(self.env.company)['custody'] == 'on'

    @api.model
    def _liwan_require_on(self):
        """Custody is a company option: every custody route but the list answers 409 while the company has it off."""
        if not self._liwan_is_on():
            raise ApiError(409, 'custody_off', 'custody is not used in this company')

    @api.model
    def _liwan_check_amount(self, company, amount):
        if company.currency_id.is_zero(amount):
            raise ApiError(422, 'invalid', 'amount must be a positive amount', field='amount')

    @api.model
    def _liwan_check_limit(self, employee, amount, exclude=None):
        """Lock ``employee``, then refuse ``amount`` if it takes what they hold in open custody past the limit.

        What they hold is the balance of every open custody except ``exclude`` (the one being edited or issued).
        The lock is on the employee row, so two requests cannot both pass the check for the same employee, even
        when the employee has no custody yet. No limit set means no check.
        """
        try:
            employee.lock_for_update(allow_referencing=True)
        except LockError:
            raise ApiError(409, 'conflict', "another change to this employee's custody is in progress; try again") from None
        limit = self.env['liwan.hr.expense.settings']._liwan_effective(employee.company_id)['custody_limit_per_employee']
        if limit is None:
            return
        held = sum(self.search([
            ('employee_id', '=', employee.id), ('state', 'in', OPEN_STATES), ('id', 'not in', (exclude or self.browse()).ids),
        ]).mapped('balance'))
        if employee.company_id.currency_id.compare_amounts(held + amount, limit) > 0:
            raise ApiError(422, 'custody_limit_exceeded', 'the employee would hold more custody than the limit', field='amount')

    @api.model
    def action_create(self, vals):
        """Draft a custody for an employee, within the limit; ``vals`` holds the employee, the amount and the purpose."""
        employee = self.env['hr.employee'].browse(vals['employee_id'])
        if not self._liwan_can('hr.custody.manage', employee.company_id):
            raise AccessError(self.env._('Custody is drafted by its managers.'))
        self._liwan_check_amount(employee.company_id, vals['amount'])
        self._liwan_check_limit(employee, vals['amount'])
        return self.create(vals)

    def _liwan_require_draft(self):
        """The caller manages custody in its company and it is still a draft; anything else is not editable."""
        self.ensure_one()
        if not self._liwan_can('hr.custody.manage', self.company_id):
            raise AccessError(self.env._('Custody is managed by its managers.'))
        if self.state != 'draft':
            raise ApiError(409, 'conflict', 'only a draft custody is changed')

    def action_edit(self, revision, vals):
        """Change the amount or the purpose of a draft custody at ``revision``."""
        self._liwan_require_draft()
        if 'amount' in vals:
            self._liwan_check_amount(self.company_id, vals['amount'])
            self._liwan_check_limit(self.employee_id, vals['amount'], exclude=self)
        return self._liwan_save(revision, vals)

    def _liwan_for_decider(self):
        """The custody itself, for one step (issue, return, close, cancel) that only the customer's own people decide."""
        self.env['liwan.access.service']._liwan_require_decider()
        return self

    def _liwan_can_handle(self):
        """Whether the caller may issue, take back or close this custody: a manager of it, neither its holder nor vendor support."""
        self.ensure_one()
        return (
            self._liwan_can('hr.custody.manage', self.company_id) and self.employee_user_id != self.env.user
            and self.env['liwan.access.service']._liwan_may_decide()
        )

    def _liwan_require_other_than_holder(self):
        """The employee who holds a custody never issues, takes back or closes it, whatever else they hold."""
        if self.employee_user_id == self.env.user:
            raise AccessError(self.env._('Another user issues, takes back and closes a custody.'))

    def _liwan_book(self, revision, vals):
        """Save ``vals`` of a booking step (the state and the accounting links) at ``revision``, under the write token."""
        return self.with_context(**{WRITE_CONTEXT: WRITE_TOKEN})._liwan_save(revision, vals)

    def _liwan_book_or_touch(self, booked, revision, vals):
        """``_liwan_book`` once the booking is done, else only touch the row (see ``_liwan_save_or_touch``)."""
        return self.with_context(**{WRITE_CONTEXT: WRITE_TOKEN})._liwan_save_or_touch(booked, revision, vals)

    def _liwan_begin(self, revision, state):
        """Re-read the custody, require it at ``revision`` in ``state`` (else 409) and custody on; the company's settings."""
        self.invalidate_recordset()
        if revision != self.revision or self.state != state:
            raise ApiError(409, 'conflict', 'the custody changed; reload before saving')
        self.with_company(self.company_id)._liwan_require_on()
        return self.env['liwan.hr.expense.settings'].with_company(self.company_id)._liwan_current()

    def _liwan_return_values(self, day, amount, note):
        """The values of a return of ``amount`` on ``day``; what the employee holds free of pending claims is the most."""
        amount = self.currency_id.round(amount)
        if amount <= 0 or self.currency_id.compare_amounts(amount, self._liwan_returnable()) > 0:
            raise ApiError(422, 'custody_insufficient', 'the employee does not hold that amount free of pending claims', field='amount')
        return {'custody_id': self.id, 'date': day, 'amount': amount, 'note': note or False}

    def _liwan_draft_return(self, values):
        """The return waiting for finance, rebuilt with ``values`` (never two of them), or a new one."""
        returns = self.env['liwan.hr.custody.return'].with_context(**{WRITE_CONTEXT: WRITE_TOKEN})
        entry = returns.browse(self.return_ids.filtered(lambda row: row.state == 'draft').ids)
        if not entry:
            return returns.create(values)
        entry.write(values)
        return entry

    def _liwan_require_closable(self):
        """Refuse a close while the employee holds a balance or a claim or a return still waits on the custody."""
        if self.currency_id.compare_amounts(self.balance, 0):
            raise ApiError(422, 'invalid', 'the custody still holds a balance', field='balance')
        if self._liwan_held_by_claims():
            raise ApiError(422, 'invalid', 'a submitted or approved claim still waits on this custody', field='state')
        if self.return_ids.filtered(lambda row: row.state == 'draft'):
            raise ApiError(422, 'invalid', 'a custody return is waiting for finance', field='state')

    def action_cancel(self, revision):
        """Cancel a draft custody at ``revision``; an issued one is closed, never cancelled."""
        self._liwan_for_decider()._liwan_require_draft()
        self._liwan_lock()
        # Existence only: a draft claim is its claimant's own, so the custody manager's record rules never show it.
        self.env['liwan.hr.expense.claim'].flush_model(['custody_id', 'state'])
        self.env.cr.execute(
            "SELECT 1 FROM liwan_hr_expense_claim WHERE custody_id = %s AND state = 'draft' LIMIT 1", [self.id],
        )
        if self.env.cr.rowcount:
            raise ApiError(409, 'conflict', 'a draft claim is filed against this custody; cancel or move it first')
        if self._liwan_has_staged():
            raise ApiError(409, 'conflict', 'a payment waiting for finance is filed against this custody; finance cancels it first')
        return self._liwan_book(revision, {'state': 'cancelled'})

    # --- what the answer shows ---------------------------------------------------------------------------

    def _liwan_allowed_actions(self):
        """What the caller may do with this custody now; the finance bridge appends issue, return and close."""
        self.ensure_one()
        if self.state == 'draft' and self._liwan_can('hr.custody.manage', self.company_id):
            return ['edit', 'cancel'] if self.env['liwan.access.service']._liwan_may_decide() else ['edit']
        return []

    def _liwan_finance_view(self):
        """The accounting block of the answer: none without the finance bridge, which overrides it."""
        return
