# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import RUNS, PayrollFinanceCase
from .test_payroll_posting import race_request
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_hr.models.payroll_math import eos_award, money

PAYROLL_READ = ('hr.payroll.read', 'hr.employees.read')
POSTING = ('finance.entries.read', 'finance.entries.manage', 'finance.entries.post')
PROVISIONS = '/api/v1/hr/payroll/eos-provisions'
ITEM_KEYS = {'month', 'entry_id', 'entry_name', 'amount'}


@tagged('post_install', '-at_install', 'liwan')
class TestPayrollEosProvision(PayrollFinanceCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.dept = cls.make_department('Provision A')
        cls.env['liwan.hr.payroll.cost.center'].create({
            'company_id': cls.company.id, 'department_id': cls.dept.id, 'analytic_account_id': cls.riyadh.id,
        })
        cls.employee = cls.make_employee('Provision E1', cls.dept)
        cls.employee.version_id.contract_date_start = date(2021, 12, 1)
        cls.settings = cls.full_settings()
        cls.poster = cls.user_with('pe_poster', [*PAYROLL_READ, *POSTING])

    def _posted_run(self, month, employees=None):
        run = self._approved_run([self.employee] if employees is None else employees, month)
        self.login_as(self.poster)
        res = self.api('POST', f"{RUNS}/{run['id']}/post")
        self.assertEqual(res.status_code, 200, res.text)
        return run

    def _provision(self, month):
        self.login_as(self.poster)
        return self.api('POST', PROVISIONS, json={'month': month})

    def _accrual(self):
        return self.env['liwan.hr.payroll.eos.accrual'].search([('employee_id', '=', self.employee.id)])

    def _second_leaver(self, departure):
        """A second employee who leaves on ``departure`` in the no-award case.

        The run of that month still holds a payslip for them, so it can be posted, while the provision has
        nothing to book for them: their target and their award are zero.
        """
        employee = self.make_employee('Provision E2', self.dept)
        employee.departure_date = departure
        self.env['liwan.hr.payroll.eos.settlement'].create({
            'employee_id': employee.id, 'departure_date': departure, 'case': 'no_award',
            'award': 0, 'total': 0, 'state': 'confirmed',
        })
        return employee

    def _provision_account_totals(self):
        """``(credited, debited)`` of the company's provision account, as Decimals.

        The end-of-service lines are the only ones that post there: the provision of the month and, through
        the payroll entry, the settlement award that entry pays out of it.
        """
        lines = self.env['account.move.line'].search([
            ('account_id', '=', self.accounts['eos_provision'].id),
            ('company_id', '=', self.company.id),
        ])
        return (
            money(sum((Decimal(str(line.credit)) for line in lines), Decimal(0))),
            money(sum((Decimal(str(line.debit)) for line in lines), Decimal(0))),
        )

    def test_provision_counts_a_leap_service_year_like_the_settlement(self):
        self.employee.version_id.contract_date_start = date(2022, 3, 2)
        compensation = self.env['liwan.hr.compensation'].search([('employee_id', '=', self.employee.id)])
        target = self.env['liwan.hr.payroll.eos.accrual']._liwan_target(
            self.employee, compensation, date(2024, 2, 1), date(2024, 2, 29),
        )
        # Half of the 13500 wage per year over 1 year and 365 of the 366 days of the second one.
        self.assertEqual(target, Decimal('13481.56'))

    def test_provision_deducts_validated_unpaid_leave_and_approved_absence_like_settlement(self):
        unpaid = self.env.ref('hr_holidays.leave_type_unpaid')
        approved_leave = self.env['hr.leave'].with_company(self.company).create({
            'employee_id': self.employee.id,
            'holiday_status_id': unpaid.id,
            'request_date_from': date(2026, 6, 1),
            'request_date_to': date(2026, 6, 10),
        })
        approved_leave.action_approve()
        self.assertEqual(approved_leave.state, 'validate')
        refused_leave = self.env['hr.leave'].with_company(self.company).create({
            'employee_id': self.employee.id,
            'holiday_status_id': unpaid.id,
            'request_date_from': date(2026, 7, 1),
            'request_date_to': date(2026, 7, 5),
        })
        refused_leave.action_refuse()
        self.assertEqual(refused_leave.state, 'refuse')

        self.login_as(self.payroll_officer)
        created = self.api('POST', RUNS, json={'month': '2026-11'})
        self.assertEqual(created.status_code, 201, created.text)
        run_id = created.json()['id']
        slip = self.env['hr.payslip'].search([
            ('payslip_run_id', '=', run_id), ('employee_id', '=', self.employee.id),
        ])
        self.assertEqual(
            self.api('PATCH', f'{RUNS}/{run_id}/payslips/{slip.id}/inputs', json={'absence_days': 5}).status_code, 200,
        )
        self.assertEqual(self.api('POST', f'{RUNS}/{run_id}/compute').status_code, 200)
        self.login_as(self.payroll_approver)
        self.assertEqual(self.api('POST', f'{RUNS}/{run_id}/approve').status_code, 200)
        self.login_as(self.poster)
        self.assertEqual(self.api('POST', f'{RUNS}/{run_id}/post').status_code, 200)

        res = self._provision('2026-11')
        self.assertEqual(res.status_code, 201, res.text)
        # 5 exact years (2021-12-01..2026-11-30) less 10 validated unpaid leave days and 5 approved absence days.
        expected = eos_award(Decimal(13500), 4 + Decimal(350) / Decimal(365), 'termination')
        self.assertEqual(res.json()['amount'], float(expected))
        self.assertEqual(self._accrual().amount, float(expected))
        estimate = self.api('GET', f'/api/v1/hr/payroll/eos/{self.employee.id}/estimate?date=2026-11-30&case=termination')
        self.assertEqual(estimate.status_code, 200, estimate.text)
        self.assertEqual(estimate.json()['award'], float(expected))

    def test_first_provision_posts_full_accrual(self):
        self._posted_run('2026-11')
        res = self._provision('2026-11')
        self.assertEqual(res.status_code, 201, res.text)
        body = res.json()
        self.assertEqual(set(body), ITEM_KEYS)
        self.assertEqual((body['month'], body['amount']), ('2026-11', 33750.00))
        move = self.env['account.move'].browse(body['entry_id'])
        self.assertEqual(move.liwan_payroll_origin, 'eos_provision')
        self.assertEqual(move.state, 'posted')
        debit = move.line_ids.filtered(lambda line: line.debit)
        self.assertEqual(debit.account_id, self.accounts['eos_expense'])
        self.assertEqual(debit.analytic_distribution, {str(self.riyadh.id): 100})
        self.assertEqual(move.line_ids.filtered(lambda line: line.credit).account_id, self.accounts['eos_provision'])
        self.assertEqual(self._accrual().amount, 33750.00)
        listed = self.api('GET', PROVISIONS).json()
        self.assertEqual((listed['total'], listed['items'][0]), (1, body))

    def test_next_month_posts_only_the_delta(self):
        self._posted_run('2026-11')
        self.assertEqual(self._provision('2026-11').status_code, 201)
        self._posted_run('2026-12')
        res = self._provision('2026-12')
        self.assertEqual(res.status_code, 201, res.text)
        self.assertEqual(res.json()['amount'], 1146.58)
        self.assertEqual(self._accrual().amount, 34896.58)

    def test_future_rehire_does_not_reverse_historical_provision(self):
        self.employee.version_id.write({
            'contract_date_start': date(2024, 1, 1), 'contract_date_end': date(2026, 11, 30),
        })
        self.env['liwan.hr.compensation'].search([('employee_id', '=', self.employee.id)]).write({
            'basic_wage': 6000, 'housing_allowance': 0, 'transport_allowance': 0,
        })
        self._posted_run('2026-10')
        october = self._provision('2026-10')
        self.assertEqual(october.status_code, 201, october.text)
        self.assertEqual((october.json()['amount'], self._accrual().amount), (8498.63, 8498.63))
        self._posted_run('2026-11')
        self.env['hr.version'].create({
            'employee_id': self.employee.id, 'date_version': date(2027, 1, 1),
            'contract_date_start': date(2027, 1, 1),
        })
        november = self._provision('2026-11')
        self.assertEqual(november.status_code, 201, november.text)
        self.assertEqual((november.json()['amount'], self._accrual().amount), (246.58, 8745.21))
        move = self.env['account.move'].browse(november.json()['entry_id'])
        self.assertEqual(move.line_ids.filtered(lambda line: line.credit).account_id, self.accounts['eos_provision'])

    def test_service_gap_boundaries_before_cutoff_ignore_later_contract(self):
        old = self.employee.version_id
        old.contract_date_start = date(2024, 1, 1)
        old.contract_date_end = date(2026, 11, 27)
        self.env['hr.version'].create({
            'employee_id': self.employee.id, 'date_version': date(2026, 11, 30),
            'contract_date_start': date(2026, 11, 30), 'contract_date_end': date(2026, 11, 30),
        })
        self.env['hr.version'].create({
            'employee_id': self.employee.id, 'date_version': date(2027, 1, 1),
            'contract_date_start': date(2027, 1, 1),
        })
        compensation = self.env['liwan.hr.compensation'].search([('employee_id', '=', self.employee.id)])
        compensation.write({'basic_wage': 6000, 'housing_allowance': 0, 'transport_allowance': 0})
        accrual = self.env['liwan.hr.payroll.eos.accrual']
        for end, expected in ((date(2026, 11, 27), '8745.21'), (date(2026, 11, 26), '8.22')):
            with self.subTest(end=end):
                old.contract_date_end = end
                target = accrual._liwan_target(self.employee, compensation, date(2026, 11, 1), date(2026, 11, 30))
                self.assertEqual(target, Decimal(expected))

    def test_prior_payout_is_netted_with_future_rehire(self):
        self._posted_run('2026-11')
        self.assertEqual(self._provision('2026-11').status_code, 201)
        self.employee.version_id.contract_date_end = date(2027, 1, 31)
        self.employee.departure_date = date(2027, 1, 31)
        self.env['liwan.hr.payroll.eos.settlement'].create({
            'employee_id': self.employee.id, 'departure_date': date(2027, 1, 31), 'case': 'termination',
            'award': 30000.00, 'total': 30000.00, 'state': 'confirmed',
        })
        self._posted_run('2027-01')
        self.env['hr.version'].create({
            'employee_id': self.employee.id, 'date_version': date(2027, 4, 1),
            'contract_date_start': date(2027, 4, 1),
        })
        second = self._second_leaver(date(2027, 2, 28))
        self._posted_run('2027-02', [second])
        res = self._provision('2027-02')
        self.assertEqual(res.status_code, 201, res.text)
        self.assertEqual(res.json()['amount'], 3750.00)
        self.assertEqual(self._provision_account_totals(), (Decimal('33750.00'), Decimal('33750.00')))
        self.assertEqual(self._accrual().amount, 0)

    def test_posted_provision_is_not_recalculated_after_future_rehire(self):
        self.employee.version_id.contract_date_end = date(2026, 11, 30)
        self._posted_run('2026-11')
        first = self._provision('2026-11')
        self.assertEqual(first.status_code, 201, first.text)
        accrual = self._accrual()
        before = (accrual.amount, accrual.month, self._provision_account_totals())
        move = self.env['account.move'].browse(first.json()['entry_id'])
        self.env['hr.version'].create({
            'employee_id': self.employee.id, 'date_version': date(2027, 1, 1),
            'contract_date_start': date(2027, 1, 1),
        })
        again = self._provision('2026-11')
        self.assertEqual((again.status_code, again.json()['code']), (422, 'duplicate'))
        self.assertEqual((accrual.amount, accrual.month, self._provision_account_totals()), before)
        self.assertEqual(move.state, 'posted')
        self.assertEqual(self.env['liwan.hr.payroll.eos.provision'].search_count([
            ('company_id', '=', self.company.id), ('month', '=', date(2026, 11, 1)),
        ]), 1)

    def test_settlement_month_reverses_the_unpaid_part(self):
        self._posted_run('2026-11')
        self.assertEqual(self._provision('2026-11').status_code, 201)
        self._posted_run('2026-12')
        self.assertEqual(self._provision('2026-12').status_code, 201)
        self.employee.departure_date = date(2027, 1, 31)
        self.env['liwan.hr.payroll.eos.settlement'].create({
            'employee_id': self.employee.id, 'departure_date': date(2027, 1, 31), 'case': 'termination',
            'award': 30000.00, 'total': 30000.00, 'state': 'confirmed',
        })
        self._posted_run('2027-01')
        res = self._provision('2027-01')
        self.assertEqual(res.status_code, 201, res.text)
        self.assertEqual(res.json()['amount'], 4896.58)
        move = self.env['account.move'].browse(res.json()['entry_id'])
        self.assertEqual(move.line_ids.filtered(lambda line: line.debit).account_id, self.accounts['eos_provision'])
        self.assertEqual(move.line_ids.filtered(lambda line: line.credit).account_id, self.accounts['eos_expense'])
        self.assertEqual(self._accrual().amount, 0)
        self.assertEqual(self._provision_account_totals(), (Decimal('34896.58'), Decimal('34896.58')))

    def test_settlement_equal_to_the_accrual_releases_nothing_in_the_next_month(self):
        """A leaver whose award equals their accrual: the settlement month books nothing, and the month
        after it never releases the provision a second time."""
        self._posted_run('2026-11')
        self.assertEqual(self._provision('2026-11').status_code, 201)
        self.employee.departure_date = date(2027, 1, 31)
        self.env['liwan.hr.payroll.eos.settlement'].create({
            'employee_id': self.employee.id, 'departure_date': date(2027, 1, 31), 'case': 'termination',
            'award': 33750.00, 'total': 33750.00, 'state': 'confirmed',
        })
        self._posted_run('2027-01')
        # The award the payroll entry pays out of the provision equals the accrual: the account is at zero.
        self.assertEqual(self._provision_account_totals(), (Decimal('33750.00'), Decimal('33750.00')))
        res = self._provision('2027-01')
        self.assertEqual((res.status_code, res.json()['code']), (422, 'invalid'))
        self.assertFalse(self.env['liwan.hr.payroll.eos.provision'].search([
            ('company_id', '=', self.company.id), ('month', '=', date(2027, 1, 1)),
        ]))
        # The month after: the payout is netted against the accrual, so it is not released a second time.
        second = self._second_leaver(date(2027, 2, 28))
        self._posted_run('2027-02', [second])
        res = self._provision('2027-02')
        self.assertEqual((res.status_code, res.json()['code']), (422, 'invalid'))
        self.assertEqual(self._provision_account_totals(), (Decimal('33750.00'), Decimal('33750.00')))

    def test_settlement_in_an_unposted_month_releases_only_the_unpaid_part(self):
        """A leaver settled in a month whose provision was never posted: the next month books only the part
        their payout did not cover, so the provision account is never debited more than it was credited."""
        self._posted_run('2026-11')
        self.assertEqual(self._provision('2026-11').status_code, 201)
        self.employee.departure_date = date(2027, 1, 31)
        self.env['liwan.hr.payroll.eos.settlement'].create({
            'employee_id': self.employee.id, 'departure_date': date(2027, 1, 31), 'case': 'termination',
            'award': 30000.00, 'total': 30000.00, 'state': 'confirmed',
        })
        self._posted_run('2027-01')
        self.assertEqual(self._provision_account_totals(), (Decimal('33750.00'), Decimal('30000.00')))
        second = self._second_leaver(date(2027, 2, 28))
        self._posted_run('2027-02', [second])
        res = self._provision('2027-02')
        self.assertEqual(res.status_code, 201, res.text)
        self.assertEqual(res.json()['amount'], 3750.00)
        self.assertEqual(self._provision_account_totals(), (Decimal('33750.00'), Decimal('33750.00')))
        self.assertEqual(self._accrual().amount, 0)

    def test_one_provision_per_month(self):
        self._posted_run('2026-11')
        self.assertEqual(self._provision('2026-11').status_code, 201)
        res = self._provision('2026-11')
        self.assertEqual((res.status_code, res.json()['code']), (422, 'duplicate'))

    def test_provision_needs_a_posted_run(self):
        self._approved_run([self.employee], '2026-11')
        res = self._provision('2026-11')
        self.assertEqual((res.status_code, res.json()['code']), (403, 'transition_forbidden'))

    def test_provision_refuses_locked_period(self):
        self._posted_run('2026-11')
        self.company.hard_lock_date = date(2026, 11, 30)
        res = self._provision('2026-11')
        self.assertEqual(res.status_code, 422, res.text)
        self.assertFalse(self.env['liwan.hr.payroll.eos.provision'].search([('company_id', '=', self.company.id)]))
        self.assertFalse(self._accrual())

    def test_provision_reads_the_lock_of_its_company_while_working_elsewhere(self):
        """The lock of the provision's company refuses it, not the one of the session's working company."""
        self._posted_run('2026-11')
        self.company.hard_lock_date = date(2026, 11, 30)
        env = self.env(context={'allowed_company_ids': [self.other_company.id, self.company.id]})
        with race_request() as request_stub:
            request_stub.env = env
            with self.assertRaises(ApiError) as refusal:
                env['liwan.hr.payroll.eos.provision']._liwan_post_provision(self.company, date(2026, 11, 1))
        self.assertEqual((refusal.exception.status, refusal.exception.code), (422, 'period_locked'))
        self.assertEqual(refusal.exception.field, 'month')
        self.assertFalse(self.env['liwan.hr.payroll.eos.provision'].search([('company_id', '=', self.company.id)]))
        self.assertFalse(self._accrual())

    def test_provision_ignores_a_locked_period_of_the_working_company(self):
        """The provision's company is open, so a session whose own company locked the month still posts it."""
        self._posted_run('2026-11')
        self.other_company.hard_lock_date = date(2026, 11, 30)
        env = self.env(context={'allowed_company_ids': [self.other_company.id, self.company.id]})
        with race_request() as request_stub:
            request_stub.env = env
            provision = env['liwan.hr.payroll.eos.provision']._liwan_post_provision(
                self.company, date(2026, 11, 1),
            )
        self.assertEqual((provision.company_id, provision.move_id.state), (self.company, 'posted'))

    def test_provision_refusal_keeps_its_company_when_the_working_company_is_locked(self):
        """A failure that is not a lock answers its own code, not the working company's period_locked."""
        self._posted_run('2026-11')
        self.other_company.hard_lock_date = date(2026, 11, 30)
        env = self.env(context={'allowed_company_ids': [self.other_company.id, self.company.id]})
        refused = UserError('the analytic distribution is not valid')
        with race_request() as request_stub, patch.object(
            self.env.registry['account.move'], 'action_post', side_effect=refused,
        ):
            request_stub.env = env
            with self.assertRaises(ApiError) as refusal:
                env['liwan.hr.payroll.eos.provision']._liwan_post_provision(self.company, date(2026, 11, 1))
        self.assertEqual((refusal.exception.status, refusal.exception.code), (422, 'invalid'))
        self.assertEqual(str(refusal.exception), str(refused))
        self.assertFalse(self.env['liwan.hr.payroll.eos.provision'].search([('company_id', '=', self.company.id)]))
        self.assertFalse(self._accrual())

    def test_provision_move_cannot_be_reset(self):
        self._posted_run('2026-11')
        move = self.env['account.move'].browse(self._provision('2026-11').json()['entry_id'])
        with self.assertRaises(UserError):
            move.button_draft()

    def test_finance_actions_offer_the_provision(self):
        run = self._posted_run('2026-11')
        self.login_as(self.poster)
        self.assertIn('eos_provision', self.api('GET', f'{RUNS}/{run["id"]}').json()['allowed_actions'])

    def test_provision_waits_for_every_earlier_run_to_be_posted(self):
        self._approved_run([self.employee], '2026-10')
        self._posted_run('2026-11')
        res = self._provision('2026-11')
        self.assertEqual((res.status_code, res.json()['code']), (422, 'earlier_run_unposted'), res.text)
        self.assertFalse(self.env['liwan.hr.payroll.eos.provision'].search_count([('company_id', '=', self.company.id)]))

    def test_an_earlier_run_cannot_be_posted_after_a_later_provision(self):
        self._posted_run('2026-11')
        self.assertEqual(self._provision('2026-11').status_code, 201)
        late = self._approved_run([self.employee], '2026-10')
        self.login_as(self.poster)
        res = self.api('POST', f"{RUNS}/{late['id']}/post")
        self.assertEqual((res.status_code, res.json()['code']), (422, 'provision_after_run'), res.text)
        self.assertEqual(self.env['hr.payslip.run'].browse(late['id']).liwan_state, 'approved')

    def test_provision_refuses_a_journal_made_foreign_after_the_save(self):
        self._posted_run('2026-11')
        foreign = self.env['res.currency'].search([('id', '!=', self.company.currency_id.id)], limit=1)
        foreign.active = True
        self.settings.journal_id.currency_id = foreign
        res = self._provision('2026-11')
        self.assertEqual((res.status_code, res.json()['code'], res.json()['field']), (422, 'invalid', 'journal_id'))

    def test_a_leaver_without_a_payslip_books_to_their_last_payslip_department(self):
        other_dept = self.make_department('Provision B')
        jeddah = self.env['account.analytic.account'].create({
            'name': 'Jeddah payroll', 'plan_id': self.riyadh.plan_id.id, 'company_id': self.company.id,
        })
        self.env['liwan.hr.payroll.cost.center'].create({
            'company_id': self.company.id, 'department_id': other_dept.id, 'analytic_account_id': jeddah.id,
        })
        self.employee.department_id = other_dept
        self._posted_run('2026-11')
        self.assertEqual(self._provision('2026-11').status_code, 201)
        # The leaver has no compensation any more, so the December run holds only the stayer; the provision of
        # December still reverses the leaver's accrual and must book it to the department of their last payslip.
        self.env['liwan.hr.compensation'].search([('employee_id', '=', self.employee.id)]).unlink()
        self.employee.departure_date = date(2026, 11, 30)
        stayer = self.make_employee('Provision Stayer', self.dept)
        stayer.version_id.contract_date_start = date(2021, 12, 1)
        self._posted_run('2026-12', [stayer])
        res = self._provision('2026-12')
        self.assertEqual(res.status_code, 201, res.text)
        move = self.env['account.move'].browse(res.json()['entry_id'])
        reversal = move.line_ids.filtered(
            lambda line: line.account_id == self.accounts['eos_expense'] and line.credit,
        )
        self.assertEqual(reversal.analytic_distribution, {str(jeddah.id): 100})
