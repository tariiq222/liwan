# Part of Odoo. See LICENSE file for full copyright and licensing details.
from collections import defaultdict
from decimal import Decimal

from odoo import Command, api, fields, models

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_core.models.protected_write import marked
from odoo.addons.liwan_finance.models.posting_gate import attempt, require_balanced
from odoo.addons.liwan_hr.models.payroll_math import money
from odoo.addons.liwan_hr_finance.models.account_move import NET_CREATE_MARKER
from odoo.addons.liwan_hr_finance.models.payroll_finance_settings import account_field

# Codes of the shipped Saudi structure, not a bank layout. A line posts as its signed total: a positive total
# is a debit, a negative one a credit. NET is the exception, the pay owed to the employee, which is a credit.
RULE_ACCOUNT_ROLES = {
    'BASIC': 'basic_expense', 'ABSENCE': 'basic_expense', 'UNPAID': 'basic_expense',
    'HOUSING': 'allowance_expense', 'TRANSPORT': 'allowance_expense', 'OTHER': 'allowance_expense',
    'OVERTIME': 'variable_expense', 'BONUS': 'variable_expense', 'LEAVE_ENC': 'variable_expense',
    'EOS': 'eos_provision',
    'DEDUCTION': 'deduction', 'SETTLEMENT_DED': 'deduction', 'ADVANCE': 'advance',
    'GOSI_EE_ANN': 'gosi_payable', 'GOSI_EE_SANED': 'gosi_payable',
    'NET': 'salaries_payable',
}
# The employer share is an expense and a liability at once.
PAYROLL_CURRENCY = 'SAR'
EMPLOYER_GOSI_CODES = ('GOSI_ER_ANN', 'GOSI_ER_SANED', 'GOSI_ER_OH')
CREDIT_CODES = ('NET',)
# The advance is a receivable from one employee, so it always names the employee.
EMPLOYEE_ROLES = ('advance',)
UNMAPPED_DEPARTMENT = 'unmapped_department'
PAYMENT_JOURNAL_TYPES = ('bank', 'cash')


class LiwanHrPayrollPosting(models.AbstractModel):
    """Turns an approved payroll run into one balanced journal entry in the caller's environment."""

    _name = 'liwan.hr.payroll.posting'
    _description = 'LiwanOS HR payroll posting'
    _liwan_scope = 'global'

    def _liwan_slip_amounts(self, slip):
        """``[(role, signed amount)]`` of one payslip, the amount being debit minus credit."""
        totals = defaultdict(Decimal)
        for line in slip.line_ids:
            totals[line.code] += Decimal(str(line.total))
        amounts = [
            (role, -totals[code] if code in CREDIT_CODES else totals[code])
            for code, role in RULE_ACCOUNT_ROLES.items() if code in totals
        ]
        employer = sum((totals[code] for code in EMPLOYER_GOSI_CODES), Decimal(0))
        amounts += [('gosi_expense', employer), ('gosi_payable', -employer)]
        return [(role, amount) for role, amount in amounts if amount]

    def _liwan_department_analytic(self, company, department, employee, centers, default, warnings):
        """The cost center of ``department``, else the default with a warning naming ``employee``; none while ``company`` has analytic off."""
        if not self.env['liwan.finance.settings']._liwan_module_enabled('analytic', company):
            return self.env['account.analytic.account']
        mapped = centers.get(department.id)
        if mapped:
            return mapped
        if not default:
            raise ApiError(
                422, 'missing_cost_center', 'a department has no cost center and no default cost center is set',
                field='default_analytic_account_id', details={'employee_id': employee.id},
            )
        warnings.append({'code': UNMAPPED_DEPARTMENT, 'employee': employee})
        return default

    def _liwan_department_centers(self, company, departments):
        """``{department id: analytic account}`` of ``departments``, empty while ``company`` has the analytic section switched off."""
        if not self.env['liwan.finance.settings']._liwan_module_enabled('analytic', company):
            return {}
        centers = self.env['liwan.hr.payroll.cost.center'].search([('department_id', 'in', departments.ids)])
        return {center.department_id.id: center.analytic_account_id for center in centers if center.analytic_account_id}

    def _liwan_posting_lines(self, run, settings):
        """``(lines, warnings)`` of the entry of ``run`` under ``settings``.

        A line is ``{account_id, name, debit, credit, employee_id, partner_id?, analytic_distribution?}``;
        ``employee_id`` is for the preview and is not a field of the entry line.
        """
        run.ensure_one()
        per_employee = settings.entry_detail == 'per_employee'
        centers = self._liwan_department_centers(run.company_id, run.slip_ids.liwan_department_id)
        balances = defaultdict(Decimal)
        warnings = []
        for slip in run.slip_ids.sorted(lambda slip: (slip.employee_id.name or '', slip.id)):
            analytic = None  # resolved once per payslip, and only when it books an expense
            for role, amount in self._liwan_slip_amounts(slip):
                cost_center = self.env['account.analytic.account']
                if role.endswith('_expense'):
                    analytic = analytic or self._liwan_department_analytic(
                        run.company_id, slip.liwan_department_id, slip.employee_id, centers, settings.default_analytic_account_id, warnings,
                    )
                    cost_center = analytic
                employee = slip.employee_id if per_employee or role in EMPLOYEE_ROLES else self.env['hr.employee']
                balances[role, cost_center.id, employee] += amount
        return self._liwan_lines(run, settings, balances), warnings

    def _liwan_lines(self, run, settings, balances):
        """The entry lines of ``balances``, refusing the roles the settings leave without an account."""
        missing = sorted(role for role, _cost_center, _employee in balances if not settings[account_field(role)])
        if missing:
            raise ApiError(
                422, 'settings_incomplete', 'the payroll accounts are not all set', field='accounts',
                details={'accounts': missing},
            )
        return [self._liwan_line(run, settings, key, balance) for key, balance in balances.items() if money(balance)]

    def _liwan_line(self, run, settings, key, balance):
        role, analytic_id, employee = key
        amount = money(balance)
        line = {
            'account_id': settings[account_field(role)].id, 'employee_id': employee.id if employee else None,
            'name': employee.name if employee else f"{run.name} {role.replace('_', ' ')}",
            'debit': float(amount) if amount > 0 else 0.0, 'credit': float(-amount) if amount < 0 else 0.0,
        }
        if role == 'salaries_payable':
            line['liwan_payroll_net_salary'] = True
        if employee.work_contact_id:
            line['partner_id'] = employee.work_contact_id.id
        if analytic_id:
            line['analytic_distribution'] = {str(analytic_id): 100}
        return line

    def _liwan_journal(self, settings):
        """The settings journal when it can book the entry, else the refusal the post route answers."""
        journal = settings.journal_id
        # Payroll figures are riyals (owner decision 2026-10-29): another company currency never reaches the books.
        if settings.company_id.currency_id.name != PAYROLL_CURRENCY:
            raise ApiError(422, 'currency_unsupported', 'payroll can be posted only for a company in Saudi riyals', field='journal_id')
        if not journal:
            raise ApiError(422, 'settings_incomplete', 'the payroll journal is not set', field='journal_id')
        if journal.currency_id and journal.currency_id != journal.company_id.currency_id:
            raise ApiError(422, 'invalid', 'the journal must be in the company currency', field='journal_id')
        return journal

    @api.model
    def _liwan_create_entry(self, run, journal, ref, origin, lines):
        """Create the run's entry of ``lines`` in its company on its end date and post it."""
        move = self.env['account.move'].create({
            'move_type': 'entry', 'date': run.date_end, 'journal_id': journal.id, 'ref': ref,
            'liwan_payroll_origin': origin,
            'line_ids': [
                Command.create({key: value for key, value in line.items() if key != 'employee_id'}) for line in lines
            ],
        })
        attempt(move._liwan_as_posting_kind(f'payroll_{origin}').action_post, day=run.date_end, journal=journal, company=run.company_id)
        return move

    def _liwan_preview(self, run):
        """``(settings, lines, warnings)`` of the preview, refusing what posting refuses."""
        run.ensure_one()
        settings = self.env['liwan.hr.payroll.finance.settings']._liwan_for_company(run.company_id)
        self._liwan_journal(settings)
        return settings, *self._liwan_posting_lines(run, settings)

    def _liwan_post(self, run):
        """Book the approved ``run`` and post its entry; the run becomes ``posted``."""
        run.ensure_one()
        run._liwan_require_state(('approved',), self.env._('Only an approved run can be posted.'))
        if self.env['liwan.hr.payroll.eos.provision'].search_count([('company_id', '=', run.company_id.id), ('month', '>', run.date_start)]):
            raise ApiError(422, 'provision_after_run', 'a later month already has its end-of-service provision', field='state')
        settings = self.env['liwan.hr.payroll.finance.settings']._liwan_for_company(run.company_id)
        journal = self._liwan_journal(settings)
        lines, _warnings = self._liwan_posting_lines(run, settings)
        require_balanced(lines, company=run.company_id)
        with marked(self.env, {NET_CREATE_MARKER: [self.env.uid]}):
            move = self._liwan_create_entry(run, journal, run.name, 'run', lines)
        run.write({'liwan_move_id': move.id, 'liwan_state': 'posted'})
        return move

    @api.model
    def _liwan_record_payment(self, run, journal, day):
        """Pay the salaries payable of the posted ``run`` from ``journal`` on ``day``; the run becomes ``paid``."""
        run.ensure_one()
        run._liwan_require_state(('posted',), self.env._('Only a posted run can be paid.'))
        if journal.company_id != run.company_id or journal.type not in PAYMENT_JOURNAL_TYPES:
            raise ApiError(422, 'invalid', 'the journal must be a bank or cash journal', field='journal_id')
        if journal.currency_id and journal.currency_id != run.company_id.currency_id:
            raise ApiError(422, 'invalid', 'the journal must be in the company currency', field='journal_id')
        move = run.liwan_move_id
        if not move or move.state != 'posted' or move.company_id != run.company_id or move.liwan_payroll_origin != 'run':
            raise ApiError(422, 'invalid', 'the run has no posted payroll entry', field='state')
        if fields.Date.to_date(day) < move.date:
            raise ApiError(422, 'invalid', 'the payment date is before the payroll entry', field='date')
        owed = move.line_ids.filtered('liwan_payroll_net_salary')
        payable = owed.account_id
        currency = run.company_id.currency_id
        if (not owed or len(payable) != 1 or not payable.reconcile or not payable.active
                or run.company_id not in payable.company_ids or (payable.currency_id and payable.currency_id != currency)
                or any(line.credit <= 0 or line.debit or line.currency_id != currency or line.amount_residual > 0 for line in owed)):
            raise ApiError(422, 'invalid', 'the run has invalid salary provenance', field='state')
        amount = money(-sum((Decimal(str(line.amount_residual)) for line in owed), Decimal(0)))
        if amount <= 0:
            raise ApiError(422, 'invalid', 'the run owes no salaries payable', field='state')
        owed = owed.filtered(lambda line: not line.reconciled)
        kinds = self.env['account.move']._liwan_posting_kinds()
        payment = self.env['account.payment'].create({
            'payment_type': 'outbound', 'partner_type': 'supplier', 'amount': float(amount),
            'date': day, 'journal_id': journal.id, 'memo': run.name, 'destination_account_id': payable.id,
        })
        attempt(payment.with_context(liwan_posting_kind=kinds['payroll_payment']).action_post, day=day, journal=journal, company=run.company_id)
        payment.move_id.liwan_payroll_origin = 'payment'
        (owed | payment.move_id.line_ids.filtered(lambda line: line.account_id == payable and line.debit > 0)).reconcile()
        if not all(owed.mapped('reconciled')):
            raise ApiError(422, 'invalid', 'the salaries payable of the run were not fully paid', field='state')
        run.write({'liwan_payment_id': payment.id, 'liwan_state': 'paid'})
        return payment
