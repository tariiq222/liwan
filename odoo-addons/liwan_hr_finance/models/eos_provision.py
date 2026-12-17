# Part of Odoo. See LICENSE file for full copyright and licensing details.
from collections import defaultdict
from decimal import Decimal

from odoo import api, fields, models

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_finance.models.posting_gate import (
    is_period_locked,
    period_locked,
)
from odoo.addons.liwan_finance.models.posting_source import lock_source


class LiwanHrPayrollEosProvision(models.Model):
    """The end-of-service provision entry of one company month."""

    _name = 'liwan.hr.payroll.eos.provision'
    _description = 'LiwanOS HR end-of-service provision'
    _liwan_scope = 'company'
    _order = 'month desc'

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade')
    month = fields.Date(required=True)
    move_id = fields.Many2one('account.move', required=True, ondelete='restrict', index=True)

    _month_unique = models.Constraint('UNIQUE(company_id, month)', 'the provision of a month is posted once')

    @api.model
    def _liwan_provision_lines(self, run, settings, rows):
        """The entry lines of ``rows``: expense debit and provision credit for a positive delta, reversed otherwise."""
        posting = self.env['liwan.hr.payroll.posting']
        per_employee = settings.entry_detail == 'per_employee'
        last_slips = self._liwan_last_slips(run, [employee for employee, slip, _delta, _target in rows if not slip])
        departments = run.slip_ids.liwan_department_id | self.env['hr.payslip'].concat(
            *last_slips.values(),
        ).liwan_department_id
        centers = posting._liwan_department_centers(run.company_id, departments)
        balances = defaultdict(Decimal)
        for employee, slip, delta, _target in rows:
            if not delta:
                continue
            source = slip or last_slips.get(employee, self.env['hr.payslip'])
            department = source.liwan_department_id
            analytic = posting._liwan_department_analytic(
                run.company_id, department, employee, centers, settings.default_analytic_account_id, [],
            )
            booked = employee if per_employee else self.env['hr.employee']
            balances['eos_expense', analytic.id, booked] += delta
            balances['eos_provision', False, booked] -= delta
        return posting._liwan_lines(run, settings, balances)

    @api.model
    def _liwan_last_slips(self, run, employees):
        """``{employee: their latest payslip of an earlier run of the company}``.

        An employee with no payslip this month (a leaver) is booked to the department snapshot of their last
        payslip, which payroll users read; the live department sits on the contract version they may not read.
        """
        slips = self.env['hr.payslip'].search([
            ('employee_id', 'in', [employee.id for employee in employees]),
            ('payslip_run_id.company_id', '=', run.company_id.id),
            ('payslip_run_id.date_start', '<', run.date_start),
        ], order='date_from desc, id desc')
        latest = {}
        for slip in slips:
            latest.setdefault(slip.employee_id, slip)
        return latest

    @api.model
    def _liwan_post_provision(self, company, month_start):
        """Book the end-of-service provision of ``month_start`` and return its posted entry."""
        run = self.env['hr.payslip.run'].search([
            ('company_id', '=', company.id), ('date_start', '=', month_start), ('liwan_state', 'in', ('posted', 'paid')),
        ], limit=1)
        if not run:
            raise ApiError(403, 'transition_forbidden', 'the payroll run of the month must be posted first', field='month')
        lock_source(run)
        if self.env['account.move'].search_count([('company_id', '=', company.id), ('liwan_payroll_origin', '=', 'eos_provision'),
                                                  ('state', '=', 'draft'), ('date', '<', month_start)]):
            raise ApiError(422, 'earlier_run_unposted', 'post the earlier provision first', field='month')
        if self.search_count([('company_id', '=', company.id), ('month', '>=', month_start)]):
            raise ApiError(422, 'duplicate', 'the provision of this month or a later one is already posted', field='month')
        if self.env['hr.payslip.run'].search_count([('company_id', '=', company.id), ('date_start', '<', month_start), ('liwan_state', 'in', ('draft', 'computed', 'approved'))]):
            raise ApiError(422, 'earlier_run_unposted', 'post every earlier payroll run before this provision', field='month')
        settings = self.env['liwan.hr.payroll.finance.settings']._liwan_for_company(company)
        journal = self.env['liwan.hr.payroll.posting']._liwan_journal(settings)
        if is_period_locked(run.date_end, journal, company=company):  # the provision's company owns the lock
            raise period_locked(field='month')
        rows = self.env['liwan.hr.payroll.eos.accrual']._liwan_deltas(run)
        lines = self._liwan_provision_lines(run, settings, rows)
        if not lines:
            raise ApiError(422, 'invalid', 'there is no end-of-service provision to post for this month', field='month')
        move = self.env['liwan.hr.payroll.posting']._liwan_create_entry(
            run, journal, f'{run.name} EOS', 'eos_provision', lines,
            [(employee.id, slip.id if slip else None, delta, target) for employee, slip, delta, target in rows],
        )
        if move.state == 'draft':
            return self.new({'month': month_start, 'move_id': move.id})
        self.env['liwan.hr.payroll.eos.accrual']._liwan_remember(rows, month_start)
        return self.create({'company_id': company.id, 'month': month_start, 'move_id': move.id})
