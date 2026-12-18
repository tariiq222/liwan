# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .expense_constants import POSTED

CREATE_FIELDS = frozenset({'employee_id', 'amount', 'purpose'})
EDIT_FIELDS = frozenset({'amount', 'purpose', 'revision'})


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

    _amount_positive = models.Constraint('CHECK(amount > 0)', 'a custody amount must be positive')

    @api.depends('amount', 'claim_ids.state', 'claim_ids.total', 'return_ids.state', 'return_ids.amount')
    def _compute_balance(self):
        for custody in self:
            spent = sum(custody.claim_ids.filtered(lambda claim: claim.state == POSTED).mapped('total'))
            returned = sum(custody.return_ids.filtered(lambda entry: entry.state == POSTED).mapped('amount'))
            custody.balance = custody.amount - spent - returned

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
