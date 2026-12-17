# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date, timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.models import Model
from odoo.tests import tagged

from .common import RUNS, PayrollFinanceCase
from odoo.addons.liwan_api.controllers.common import ApiError

MONTH = '2026-11'
PAYROLL_READ = ('hr.payroll.read', 'hr.employees.read')
POSTING = ('finance.entries.read', 'finance.entries.manage', 'finance.entries.post')
PAYING = ('finance.invoices.read', 'finance.payments.read', 'finance.payments.manage', 'finance.payments.post')
PAY_DAY = '2026-12-01'


@tagged('post_install', '-at_install', 'liwan')
class TestPayrollPayment(PayrollFinanceCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.dept = cls.make_department('Payment A')
        cls.env['liwan.hr.payroll.cost.center'].create({
            'company_id': cls.company.id, 'department_id': cls.dept.id, 'analytic_account_id': cls.riyadh.id,
        })
        cls.e1 = cls.make_employee('Payment E1', cls.dept)
        cls.e2 = cls.make_employee('Payment E2', cls.dept)
        cls.settings = cls.full_settings()
        cls.bank_journal = cls._journal(cls.company, 'bank')
        cls.poster = cls.user_with('pay_poster', [*PAYROLL_READ, *POSTING])
        cls.payer = cls.user_with('pay_payer', [*PAYROLL_READ, *PAYING])
        cls.accountant = cls.user_with('pay_accountant', [*PAYROLL_READ, *POSTING, *PAYING])

    def _posted_run(self, month=MONTH):
        run = self._approved_run([self.e1, self.e2], month)
        self.login_as(self.poster)
        res = self.api('POST', f"{RUNS}/{run['id']}/post")
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    def _pay(self, run_id, user=None, **body):
        self.login_as(user or self.payer)
        return self.api('POST', f'{RUNS}/{run_id}/payment', json={
            'journal_id': self.bank_journal.id, 'date': PAY_DAY, **body,
        })

    def _payable_lines(self, run_id):
        run = self.env['hr.payslip.run'].browse(run_id)
        return run.liwan_move_id.line_ids.filtered(
            lambda line: line.account_id == self.accounts['salaries_payable'],
        )

    def test_payment_clears_salaries_payable(self):
        run = self._posted_run()
        res = self._pay(run['id'])
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body['state'], 'paid')
        payment = self.env['account.payment'].browse(body['finance']['payment_id'])
        self.assertEqual(payment.amount, 24562.50)
        self.assertEqual(payment.payment_type, 'outbound')
        self.assertEqual(payment.state, 'in_process')
        self.assertEqual(payment.date, date(2026, 12, 1))
        self.assertEqual(payment.memo, MONTH)
        self.assertEqual(payment.move_id.liwan_payroll_origin, 'payment')
        self.assertFalse(payment.partner_id)
        self.assertEqual(body['finance']['payment_name'], payment.name)
        lines = self._payable_lines(run['id'])
        self.assertTrue(lines)
        self.assertTrue(all(line.reconciled for line in lines))
        listed = self.api('GET', '/api/v1/finance/payments').json()['items']
        self.assertIn(payment.id, [row['id'] for row in listed])

    def test_draft_payment_is_completed_through_the_run_only(self):
        settings = self.api('PATCH', '/api/v1/finance/settings', json={'revision': 1, 'payment_posting_mode': 'draft_then_post'})
        self.assertEqual(settings.status_code, 200, settings.text)
        run = self._posted_run()
        first = self._pay(run['id'])
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()['state'], 'posted')
        payment = self.env['account.payment'].browse(first.json()['finance']['draft_payment_id'])
        self.assertFalse(payment.move_id)
        self.assertFalse(any(self._payable_lines(run['id']).mapped('reconciled')))
        self.assertIn(self.api('POST', f'/api/v1/finance/payments/{payment.id}/post').status_code, (403, 422))
        result = self._pay(run['id'], self.accountant)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual((result.json()['state'], result.json()['finance']['payment_id']), ('paid', payment.id))
        self.assertTrue(all(self._payable_lines(run['id']).mapped('reconciled')))

    def test_salary_review_rebuilds_only_after_rejection_and_never_pays_before_post(self):
        run = self._posted_run()
        self.configure_payroll_approvals(kind='salary_payment', review=True)
        first = self._pay(run['id'])
        self.assertEqual(first.status_code, 200, first.text)
        drafts = self.env['account.payment']
        original = drafts.browse(first.json()['finance']['draft_payment_id'])
        self.assertEqual(self._pay(run['id'], date='2026-12-02').status_code, 422)
        rejected = self.review_payroll(original, 'reject')
        replacement = self._pay(run['id'], date='2026-12-02')
        self.assertEqual(replacement.status_code, 200, replacement.text)
        payment = drafts.browse(replacement.json()['finance']['draft_payment_id'])
        self.assertNotEqual(original.id, payment.id)
        self.assertNotEqual(self.review_payroll(payment), rejected)
        self.assertFalse(any(self._payable_lines(run['id']).mapped('reconciled')))
        self.assertEqual(self._pay(run['id'], date='2026-12-02').status_code, 403)
        final = self._pay(run['id'], self.accountant, date='2026-12-02')
        self.assertEqual(final.status_code, 200, final.text)
        self.assertEqual((final.json()['state'], final.json()['finance']['payment_id']), ('paid', payment.id))
        self.assertTrue(all(self._payable_lines(run['id']).mapped('reconciled')))

    def test_payment_excludes_withholding_on_the_payable_account(self):
        self.settings.deduction_account_id = self.accounts['salaries_payable']
        posting = self.env.registry['liwan.hr.payroll.posting']
        amounts = [('basic_expense', 550), ('salaries_payable', -500), ('deduction', -50)]
        for detail, month in (('aggregated', '2026-10'), ('per_employee', MONTH)):
            with self.subTest(detail=detail):
                self.settings.entry_detail = detail
                with patch.object(posting, '_liwan_slip_amounts', lambda _self, _slip: amounts):
                    run = self._posted_run(month)
                lines = self._payable_lines(run['id'])
                net = lines.filtered(lambda line: line.credit == (1000 if detail == 'aggregated' else 500))
                withholding = lines - net
                self.assertEqual(sum(net.mapped('credit')), 1000)
                self.assertEqual(sum(withholding.mapped('credit')), 100)
                res = self._pay(run['id'])
                self.assertEqual(res.status_code, 200, res.text)
                payment = self.env['account.payment'].browse(res.json()['finance']['payment_id'])
                self.assertEqual(payment.amount, 1000)
                self.assertTrue(all(net.mapped('reconciled')))
                self.assertTrue(all(not line.reconciled for line in withholding))
                self.assertEqual(sum(withholding.mapped('amount_residual')), -100)

    def test_payment_uses_original_payable_after_remapping(self):
        original = self.accounts['salaries_payable']
        replacement = original.copy({'name': 'Remapped salary payable', 'code': 'PAYREMAP'})
        for detail, month in (('aggregated', '2026-10'), ('per_employee', MONTH)):
            with self.subTest(detail=detail):
                self.settings.write({'entry_detail': detail, 'salaries_payable_account_id': original.id})
                run = self._posted_run(month)
                lines = self._payable_lines(run['id'])
                self.assertTrue(lines)
                self.settings.salaries_payable_account_id = replacement
                res = self._pay(run['id'])
                self.assertEqual(res.status_code, 200, res.text)
                payment = self.env['account.payment'].browse(res.json()['finance']['payment_id'])
                self.assertEqual(payment.destination_account_id, original)
                self.assertTrue(all(lines.mapped('reconciled')))

    def test_payment_uses_remaining_residual_after_partial_reconciliation(self):
        for detail, month in (('aggregated', '2026-10'), ('per_employee', MONTH)):
            with self.subTest(detail=detail):
                self.settings.entry_detail = detail
                posting = self.env.registry['liwan.hr.payroll.posting']
                amounts = [('basic_expense', 500), ('salaries_payable', -500)]
                with patch.object(posting, '_liwan_slip_amounts', lambda _self, _slip: amounts):
                    run = self._posted_run(month)
                lines = self._payable_lines(run['id'])
                entry = self.env['account.move'].create({
                    'move_type': 'entry', 'journal_id': self.general_journal.id, 'date': date(2026, 11, 30),
                    'line_ids': [
                        (0, 0, {'name': 'Partial salary', 'account_id': self.accounts['salaries_payable'].id,
                                'debit': 250, 'credit': 0}),
                        (0, 0, {'name': 'Partial salary', 'account_id': self.accounts['basic_expense'].id,
                                'debit': 0, 'credit': 250}),
                    ],
                })
                entry.action_post()
                debit = entry.line_ids.filtered(lambda line: line.account_id == self.accounts['salaries_payable'])
                (lines[:1] | debit).reconcile()
                self.assertEqual(sum(lines.mapped('amount_residual')), -750)
                res = self._pay(run['id'])
                self.assertEqual(res.status_code, 200, res.text)
                payment = self.env['account.payment'].browse(res.json()['finance']['payment_id'])
                self.assertEqual(payment.amount, 750)
                self.assertTrue(all(lines.mapped('reconciled')))

    def test_payment_refuses_zero_residual_without_creating_payment(self):
        run = self._posted_run()
        lines = self._payable_lines(run['id'])
        amount = sum(lines.mapped('credit'))
        entry = self.env['account.move'].create({
            'move_type': 'entry', 'journal_id': self.general_journal.id, 'date': date(2026, 11, 30),
            'line_ids': [
                (0, 0, {'name': 'Salary cleared', 'account_id': self.accounts['salaries_payable'].id, 'debit': amount}),
                (0, 0, {'name': 'Salary cleared', 'account_id': self.accounts['basic_expense'].id, 'credit': amount}),
            ],
        })
        entry.action_post()
        (lines | entry.line_ids.filtered(lambda line: line.account_id == self.accounts['salaries_payable'])).reconcile()
        res = self._pay(run['id'])
        self.assertEqual(res.status_code, 422, res.text)
        self.assertFalse(self.env['account.payment'].search_count([('memo', '=', MONTH)]))
        self.assertEqual(self.env['hr.payslip.run'].browse(run['id']).liwan_state, 'posted')

    def test_payment_refuses_unmarked_pre_upgrade_entry(self):
        for detail, month in (('aggregated', '2026-10'), ('per_employee', MONTH)):
            with self.subTest(detail=detail):
                self.settings.entry_detail = detail
                approved = self._approved_run([self.e1, self.e2], month)
                run = self.env['hr.payslip.run'].browse(approved['id'])
                lines, _warnings = self.env['liwan.hr.payroll.posting']._liwan_posting_lines(run, self.settings)
                move = self.env['account.move'].create({
                    'move_type': 'entry', 'journal_id': self.general_journal.id,
                    'date': run.date_end, 'ref': run.name,
                    'line_ids': [(0, 0, {key: value for key, value in line.items()
                                          if key not in ('employee_id', 'liwan_payroll_net_salary')})
                                 for line in lines],
                })
                move.action_post()
                Model.write(move, {'liwan_payroll_origin': 'run'})  # pre-upgrade data with no protected run relation
                run.write({'liwan_move_id': move.id, 'liwan_state': 'posted'})
                before = self.env['account.payment'].search_count([('memo', '=', month)])
                res = self._pay(run.id)
                self.assertEqual(res.status_code, 422, res.text)
                self.assertEqual(res.json()['code'], 'invalid')
                self.assertEqual(self.env['account.payment'].search_count([('memo', '=', month)]), before)
                run.invalidate_recordset()
                self.assertEqual(run.liwan_state, 'posted')
                self.assertFalse(run.liwan_payment_id)

    def test_finance_api_rejects_forged_net_salary_marker(self):
        approved = self._approved_run([self.e1, self.e2], MONTH)
        self.login_as(self.poster)
        body = {
            'journal_id': self.general_journal.id, 'date': '2026-11-30', 'ref': 'Forged salary',
            'lines': [
                {'account_id': self.accounts['basic_expense'].id, 'name': 'Salary', 'debit': 1000},
                {'account_id': self.accounts['salaries_payable'].id, 'name': 'Salary', 'credit': 1000,
                 'liwan_payroll_net_salary': True},
            ],
        }
        res = self.api('POST', '/api/v1/finance/entries', json=body)
        self.assertEqual(res.status_code, 422, res.text)
        self.assertEqual(res.json()['code'], 'invalid')
        self.assertFalse(self.env['account.move'].search_count([('ref', '=', 'Forged salary')]))
        del body['lines'][1]['liwan_payroll_net_salary']
        created = self.api('POST', '/api/v1/finance/entries', json=body)
        self.assertEqual(created.status_code, 201, created.text)
        posted = self.api('POST', f"/api/v1/finance/entries/{created.json()['id']}/post", json={})
        self.assertEqual(posted.status_code, 200, posted.text)
        move = self.env['account.move'].browse(created.json()['id'])
        self.assertFalse(move.line_ids.filtered('liwan_payroll_net_salary'))
        with self.assertRaises(AccessError):
            move.liwan_payroll_origin = 'run'
        run = self.env['hr.payslip.run'].browse(approved['id'])
        run.write({'liwan_move_id': move.id, 'liwan_state': 'posted'})
        res = self._pay(run.id)
        self.assertEqual(res.status_code, 422, res.text)
        self.assertFalse(self.env['account.payment'].search_count([('memo', '=', MONTH)]))

    def test_net_salary_marker_cannot_be_changed_through_orm(self):
        run = self._posted_run()
        move = self.env['hr.payslip.run'].browse(run['id']).liwan_move_id
        marked_lines = move.line_ids.filtered('liwan_payroll_net_salary')
        self.assertTrue(marked_lines)
        with self.assertRaises(AccessError):
            marked_lines.write({'liwan_payroll_net_salary': False})
        with self.assertRaises(AccessError):
            (move.line_ids - marked_lines).write({'liwan_payroll_net_salary': True})

    def test_payment_refuses_locked_date(self):
        run = self._posted_run()
        self.company.hard_lock_date = date(2026, 12, 31)
        res = self._pay(run['id'])
        self.assertEqual(res.status_code, 422, res.text)
        self.assertEqual(res.json()['code'], 'period_locked')
        self.assertEqual(res.json()['field'], 'date')
        self.assertFalse(self.env['account.payment'].search_count([('memo', '=', MONTH)]))
        self.assertEqual(self.api('GET', f"{RUNS}/{run['id']}").json()['state'], 'posted')

    def test_a_salary_payment_posts_as_the_payroll_payment_kind(self):
        run = self.env['hr.payslip.run'].browse(self._posted_run()['id'])
        with self.kinds_seen() as seen:
            self.env['liwan.hr.payroll.posting']._liwan_record_payment(run, self.bank_journal, date(2026, 12, 1))
        self.assertEqual(set(seen), {'payroll_payment'})

    def test_payment_reads_the_lock_of_the_run_company_while_working_elsewhere(self):
        """The lock of the run's own company refuses the payment, not the one of the session's working company."""
        run = self.env['hr.payslip.run'].browse(self._posted_run()['id'])
        self.company.hard_lock_date = date(2026, 12, 31)
        env = self.env(context={'allowed_company_ids': [self.other_company.id, self.company.id]})
        with self.assertRaises(ApiError) as refusal:
            env['liwan.hr.payroll.posting']._liwan_record_payment(run, self.bank_journal, date(2026, 12, 1))
        self.assertEqual((refusal.exception.status, refusal.exception.code), (422, 'period_locked'))
        self.assertEqual(refusal.exception.field, 'date')
        self.assertEqual(run.liwan_state, 'posted')
        self.assertFalse(self.env['account.payment'].search_count([('memo', '=', MONTH)]))

    def test_payment_ignores_a_locked_period_of_the_working_company(self):
        """The run's company is open, so a session whose own company locked the day still pays it."""
        run = self.env['hr.payslip.run'].browse(self._posted_run()['id'])
        self.other_company.hard_lock_date = date(2026, 12, 31)
        env = self.env(context={'allowed_company_ids': [self.other_company.id, self.company.id]})
        payment = env['liwan.hr.payroll.posting']._liwan_record_payment(
            run, self.bank_journal, date(2026, 12, 1),
        )
        self.assertEqual((payment.company_id, payment.state), (self.company, 'in_process'))
        self.assertEqual(run.liwan_state, 'paid')

    def test_payment_refusal_keeps_the_run_company_when_the_working_company_is_locked(self):
        """A failure that is not a lock answers its own code, not the working company's period_locked."""
        run = self.env['hr.payslip.run'].browse(self._posted_run()['id'])
        self.other_company.hard_lock_date = date(2026, 12, 31)
        env = self.env(context={'allowed_company_ids': [self.other_company.id, self.company.id]})
        refused = UserError('the analytic distribution is not valid')
        with patch.object(
            self.env.registry['account.payment'], 'action_post', side_effect=refused,
        ):
            with self.assertRaises(ApiError) as refusal:
                env['liwan.hr.payroll.posting']._liwan_record_payment(run, self.bank_journal, date(2026, 12, 1))
        self.assertEqual((refusal.exception.status, refusal.exception.code), (422, 'invalid'))
        self.assertEqual(str(refusal.exception), str(refused))
        self.assertEqual(run.liwan_state, 'posted')

    def test_payment_needs_posted_run(self):
        run = self._approved_run([self.e1, self.e2], MONTH)
        res = self._pay(run['id'])
        self.assertEqual(res.status_code, 403, res.text)
        self.assertEqual(res.json()['code'], 'transition_forbidden')

    def test_paid_run_cannot_be_paid_twice(self):
        run = self._posted_run()
        self.assertEqual(self._pay(run['id']).status_code, 200)
        again = self._pay(run['id'])
        self.assertEqual(again.status_code, 403, again.text)
        self.assertEqual(again.json()['code'], 'transition_forbidden')
        self.assertEqual(self.env['account.payment'].search_count([('memo', '=', MONTH)]), 1)
        self.assertEqual(self.env['account.move'].search_count([
            ('liwan_payroll_origin', '=', 'payment'), ('ref', '=', MONTH),
        ]), 1)

    def test_payment_needs_both_capabilities(self):
        run = self._posted_run()
        reader = self.user_with('pay_reader', list(PAYROLL_READ))
        for user in (reader, self.poster):
            res = self._pay(run['id'], user)
            self.assertEqual(res.status_code, 403, res.text)
            self.assertEqual(res.json()['code'], 'forbidden')
        only_payments = self.user_with('pay_only_payments', list(PAYING))
        self.assertEqual(self._pay(run['id'], only_payments).status_code, 403)
        self.assertEqual(self._pay(run['id']).status_code, 200)

    def test_payment_journal_must_be_bank_or_cash(self):
        run = self._posted_run()
        for journal in (self.general_journal, self._journal(self.other_company, 'bank')):
            res = self._pay(run['id'], journal_id=journal.id)
            self.assertEqual(res.status_code, 422, res.text)
            self.assertEqual(res.json()['code'], 'invalid')
            self.assertEqual(res.json()['field'], 'journal_id')
        self.assertEqual(self.api('GET', f"{RUNS}/{run['id']}").json()['state'], 'posted')

    def test_payment_journal_must_be_in_the_company_currency(self):
        run = self._posted_run()
        foreign = self.env['res.currency'].search([('id', '!=', self.company.currency_id.id)], limit=1)
        foreign.active = True
        journal = self.bank_journal.copy({'name': 'Foreign bank', 'code': 'FXB', 'currency_id': foreign.id})
        res = self._pay(run['id'], journal_id=journal.id)
        self.assertEqual(res.status_code, 422, res.text)
        self.assertEqual(res.json()['code'], 'invalid')
        self.assertEqual(res.json()['field'], 'journal_id')
        self.assertEqual(self.api('GET', f"{RUNS}/{run['id']}").json()['state'], 'posted')

    def test_payment_date_cannot_precede_the_run_entry(self):
        run = self._posted_run()
        move_date = self.env['hr.payslip.run'].browse(run['id']).liwan_move_id.date
        res = self._pay(run['id'], date=str(move_date - timedelta(days=1)))
        self.assertEqual(res.status_code, 422, res.text)
        self.assertEqual(res.json()['code'], 'invalid')
        self.assertEqual(res.json()['field'], 'date')
        self.assertEqual(self.api('GET', f"{RUNS}/{run['id']}").json()['state'], 'posted')

    def test_unreconciled_payable_refuses_the_payment(self):
        for detail, month in (('aggregated', '2026-10'), ('per_employee', MONTH)):
            with self.subTest(detail=detail):
                self.settings.entry_detail = detail
                run = self._posted_run(month)
                with patch.object(self.env.registry['account.move.line'], 'reconcile', lambda lines: None):
                    res = self._pay(run['id'])
                self.assertEqual(res.status_code, 422, res.text)
                self.assertEqual(res.json()['code'], 'invalid')
                self.assertEqual(res.json()['field'], 'state')
                self.assertEqual(self.api('GET', f"{RUNS}/{run['id']}").json()['state'], 'posted')
                self.assertFalse(self.env['hr.payslip.run'].browse(run['id']).liwan_payment_id)
                self.assertFalse(self.env['account.payment'].search_count([('memo', '=', month)]))
                self.assertFalse(self.env['account.move'].search_count([
                    ('liwan_payroll_origin', '=', 'payment'), ('ref', '=', month),
                ]))
                self.assertTrue(all(not line.reconciled for line in self._payable_lines(run['id'])))
                self.assertEqual(self._pay(run['id']).status_code, 200)
                self.assertEqual(self._pay(run['id']).status_code, 403)
                self.assertEqual(self.env['account.payment'].search_count([('memo', '=', month)]), 1)

    def test_approver_cannot_stamp_another_user(self):
        self.login_as(self.payroll_officer)
        run_id = self.api('POST', RUNS, json={'month': MONTH}).json()['id']
        self.assertEqual(self.api('POST', f'{RUNS}/{run_id}/compute').status_code, 200)
        run = self.env['hr.payslip.run'].browse(run_id).with_user(self.payroll_approver)
        with self.assertRaises(AccessError):
            run.write({
                'liwan_state': 'approved', 'liwan_approved_by_id': self.payroll_officer.id,
                'liwan_approved_at': fields.Datetime.now(),
            })
        with self.assertRaises(AccessError):
            run.write({'state': 'close'})

    def test_approver_can_only_approve(self):
        self.login_as(self.payroll_officer)
        created = self.api('POST', RUNS, json={'month': MONTH})
        run_id = created.json()['id']
        self.assertEqual(self.api('POST', f'{RUNS}/{run_id}/compute').status_code, 200)
        run = self.env['hr.payslip.run'].browse(run_id).with_user(self.payroll_approver)
        for vals in ({'date_start': date(2026, 11, 2)}, {'liwan_state': 'paid'}, {'liwan_state': 'approved'}):
            with self.assertRaises(AccessError):
                run.write(vals)
        self.login_as(self.payroll_approver)
        self.assertEqual(self.api('POST', f'{RUNS}/{run_id}/approve').status_code, 200)
        run.invalidate_recordset()
        with self.assertRaises(AccessError):
            run.write({'date_start': date(2026, 11, 2)})

    def test_per_employee_payable_lines_are_reconciled(self):
        self.settings.entry_detail = 'per_employee'
        run = self._posted_run()
        lines = self._payable_lines(run['id'])
        self.assertEqual(len(lines), 2)
        self.assertEqual(self._pay(run['id']).status_code, 200)
        self.assertTrue(all(line.reconciled for line in lines))

    def test_actions_and_refs_follow_the_run_state(self):
        run = self._posted_run()
        self.login_as(self.accountant)
        self.assertEqual(self.api('GET', f"{RUNS}/{run['id']}").json()['allowed_actions'], ['record_payment', 'eos_provision'])
        self.login_as(self.poster)
        self.assertEqual(self.api('GET', f"{RUNS}/{run['id']}").json()['allowed_actions'], ['eos_provision'])
        paid = self._pay(run['id']).json()
        self.assertEqual(paid['allowed_actions'], [])
        self.assertIsNotNone(paid['finance']['payment_name'])
        self.login_as(self.user_with('pay_no_pay_read', list(PAYROLL_READ)))
        finance = self.api('GET', f"{RUNS}/{run['id']}").json()['finance']
        self.assertEqual(finance['payment_id'], paid['finance']['payment_id'])
        self.assertIsNone(finance['payment_name'])

    def test_preview_refuses_a_run_that_is_not_approved(self):
        run = self._posted_run()
        self.login_as(self.poster)
        res = self.api('GET', f"{RUNS}/{run['id']}/posting-preview")
        self.assertEqual(res.status_code, 403, res.text)
        self.assertEqual(res.json()['code'], 'transition_forbidden')

    def test_run_write_guard_for_a_user_without_manage(self):
        approved = self._approved_run([self.e1, self.e2], MONTH)
        run = self.env['hr.payslip.run'].browse(approved['id']).with_user(self.accountant)
        with self.assertRaises(AccessError):
            run.write({'liwan_state': 'draft'})
        with self.assertRaises(AccessError):
            run.write({'date_end': date(2026, 12, 31)})
        with self.assertRaises(AccessError):
            run.write({'liwan_state': 'paid', 'liwan_payment_id': False})
        self.assertEqual(run.liwan_state, 'approved')
        self.login_as(self.accountant)
        self.assertEqual(self.api('POST', f"{RUNS}/{approved['id']}/post").status_code, 200)
        self.assertEqual(self._pay(approved['id'], self.accountant).status_code, 200)
        run.invalidate_recordset()
        with self.assertRaises(AccessError):
            run.write({'liwan_state': 'posted'})

    def _paid_run(self):
        run = self._posted_run()
        res = self._pay(run['id'])
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    def _assert_still_paid(self, run):
        self.assertTrue(all(line.reconciled for line in self._payable_lines(run['id'])))
        self.login_as(self.accountant)
        self.assertEqual(self.api('GET', f"{RUNS}/{run['id']}").json()['state'], 'paid')

    def test_the_payroll_entry_cannot_be_unreconciled(self):
        run = self._paid_run()
        entry_id = self.env['hr.payslip.run'].browse(run['id']).liwan_move_id.id
        self.login_as(self.accountant)
        res = self.api('POST', f'/api/v1/finance/entries/{entry_id}/unreconcile')
        self.assertEqual((res.status_code, res.json()['code']), (422, 'invalid'), res.text)
        self._assert_still_paid(run)

    def test_the_salary_payment_cannot_be_unallocated(self):
        run = self._paid_run()
        self.login_as(self.accountant)
        res = self.api('POST', f"/api/v1/finance/payments/{run['finance']['payment_id']}/unallocate")
        self.assertEqual((res.status_code, res.json()['code']), (422, 'invalid'), res.text)
        self._assert_still_paid(run)

    def test_an_ordinary_reconciliation_still_unreconciles(self):
        receivable = self.accounts['advance']
        expense = self.accounts['basic_expense']

        def entry(debit_account, credit_account):
            move = self.env['account.move'].create({
                'move_type': 'entry', 'journal_id': self.general_journal.id, 'date': date(2026, 11, 30),
                'line_ids': [
                    (0, 0, {'account_id': debit_account.id, 'debit': 100.0, 'credit': 0.0, 'name': 'x'}),
                    (0, 0, {'account_id': credit_account.id, 'debit': 0.0, 'credit': 100.0, 'name': 'x'}),
                ],
            })
            move.action_post()
            return move

        first, second = entry(receivable, expense), entry(expense, receivable)
        (first | second).line_ids.filtered(lambda line: line.account_id == receivable).reconcile()
        self.login_as(self.accountant)
        res = self.api('POST', f'/api/v1/finance/entries/{first.id}/unreconcile')
        self.assertEqual(res.status_code, 200, res.text)
        self.assertFalse(first.line_ids.filtered(lambda line: line.account_id == receivable).reconciled)

    def test_a_bank_statement_match_on_the_salary_payment_can_be_undone(self):
        """A statement line matched by mistake with the payment's bank line is undone; only the payroll's own
        payable match stays protected."""
        run = self._paid_run()
        payment = self.env['account.payment'].browse(run['finance']['payment_id'])
        in_bank = payment.move_id.line_ids.filtered(lambda line: line.account_id == payment.outstanding_account_id)
        self.assertTrue(in_bank and not in_bank.reconciled)
        teller = self.user_with('pay_teller', [*PAYROLL_READ, 'finance.bank.read', 'finance.bank.manage'])
        self.login_as(teller)
        created = self.api('POST', '/api/v1/finance/bank-statements', json={
            'journal_id': self.bank_journal.id, 'date': PAY_DAY,
            'lines': [{'date': PAY_DAY, 'payment_ref': f'Salary {MONTH}', 'amount': -payment.amount}],
        })
        self.assertEqual(created.status_code, 201, created.text)
        line_id = created.json()['lines'][0]['id']
        matched = self.api('POST', f'/api/v1/finance/bank-statement-lines/{line_id}/reconcile', json={
            'move_line_ids': in_bank.ids,
        })
        self.assertEqual(matched.status_code, 200, matched.text)
        self.assertTrue(in_bank.reconciled)
        undone = self.api('POST', f'/api/v1/finance/bank-statement-lines/{line_id}/unreconcile')
        self.assertEqual(undone.status_code, 200, undone.text)
        self.assertFalse(in_bank.reconciled)
        self._assert_still_paid(run)
