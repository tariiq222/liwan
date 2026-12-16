# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models
from odoo.exceptions import AccessError

APPROVAL_KEYS = {'liwan_state', 'liwan_approved_by_id', 'liwan_approved_at'}


class HrPayslipRun(models.Model):
    """The accounting side of a payroll run: the states after approval and the entry that books it."""

    _inherit = 'hr.payslip.run'

    liwan_state = fields.Selection(
        selection_add=[('posted', 'Posted'), ('paid', 'Paid')],
        ondelete={
            'posted': lambda runs: runs.write({'liwan_state': 'approved'}),
            'paid': lambda runs: runs.write({'liwan_state': 'approved'}),
        },
    )
    liwan_move_id = fields.Many2one(
        'account.move', string='Journal entry', copy=False, readonly=True, index='btree_not_null',
        ondelete='restrict',
    )
    liwan_payment_id = fields.Many2one(
        'account.payment', string='Salary payment', copy=False, readonly=True, index='btree_not_null',
        ondelete='restrict',
    )

    def _liwan_linkable(self, model, value):
        """Only this run's protected source relation may complete an accounting step."""
        return self.env[model].search([('id', '=', value), ('liwan_payroll_run_id', '=', self.id),
                                       ('company_id', '=', self.company_id.id)]) if len(self) == 1 and type(value) is int else self.env[model]

    def _liwan_run_step(self, vals, approver):
        """Only an approver may close and stamp. Accounting steps need this run's own posted records."""
        keys = set(vals)
        if keys == {'liwan_state', 'liwan_move_id'} and vals['liwan_state'] == 'posted':
            move = self._liwan_linkable('account.move', vals['liwan_move_id'])
            if move.liwan_payroll_origin == 'run' and move.state == 'posted':
                return ('approved', 'posted')
        if keys == {'liwan_state', 'liwan_payment_id'} and vals['liwan_state'] == 'paid':
            payment = self._liwan_linkable('account.payment', vals['liwan_payment_id'])
            if payment.move_id.liwan_payroll_origin == 'payment' and payment.move_id.state == 'posted':
                return ('posted', 'paid')
        # The engine close comes after the payslips are done, so it is refused on a run whose payslips are not.
        if approver and keys == {'state'} and vals['state'] == 'close' and self._liwan_slips_done():
            return ('computed', 'computed')
        if (
            approver and keys == APPROVAL_KEYS and vals['liwan_state'] == 'approved'
            and vals['liwan_approved_by_id'] == self.env.user.id and vals['liwan_approved_at']
        ):
            return ('computed', 'approved')
        return None

    def _liwan_slips_done(self):
        return all(slip.state == 'done' for run in self for slip in run.slip_ids)

    def write(self, vals):
        """Payroll managers write freely; everyone else only moves a run along its approval and accounting steps."""
        if not self.env.su:
            access = self.env['liwan.access.service']
            if not access._liwan_has_capability(self.env.user, 'hr.payroll.manage'):
                approver = access._liwan_has_capability(self.env.user, 'hr.payroll.approve')
                step = self._liwan_run_step(vals, approver)
                if not step or any(run.liwan_state != step[0] for run in self):
                    raise AccessError(self.env._('Only the approval, the posting and the payment of a payroll run can be written without payroll management.'))
        return super().write(vals)
