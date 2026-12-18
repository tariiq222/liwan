# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

# The fields a claimant writes on their own draft claim; everything else moves only through an action method.
CREATE_FIELDS = frozenset({'employee_id', 'date', 'funding', 'custody_id', 'line_ids'})
EDIT_FIELDS = frozenset({'date', 'funding', 'custody_id', 'line_ids', 'revision'})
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
    refusal_reason = fields.Text(readonly=True, copy=False)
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
