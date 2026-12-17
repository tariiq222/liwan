# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date
from functools import partial
from typing import NamedTuple
from unittest.mock import patch
from uuid import uuid4

from odoo import SUPERUSER_ID, api
from odoo.exceptions import UserError
from odoo.models import Model
from odoo.service import model as service_model
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from .common import RUNS, VALID_IBAN, PayrollFinanceCase
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_hr.rules import LiwanHrRule
from odoo.addons.liwan_hr.tests.common import set_hr_feature

MONTH = '2026-11'
PAYROLL_READ = ('hr.payroll.read', 'hr.employees.read')
POSTING = ('finance.entries.read', 'finance.entries.manage', 'finance.entries.post')
PREVIEW_KEYS = {'entry_detail', 'date', 'journal', 'lines', 'debit', 'credit', 'warnings'}
PREVIEW_LINE_KEYS = {'account', 'analytic_account', 'employee', 'debit', 'credit'}
# The two months the committed concurrency fixtures of ``TestPayrollAccountingRace`` use.
POST_RACE_MONTH = '2027-06'
PAYMENT_RACE_MONTH = '2027-07'
# Every account role the shipped Saudi structure can book, with the chart type it needs.
RACE_ACCOUNTS = {
    'basic_expense': ('expense', False), 'allowance_expense': ('expense', False),
    'variable_expense': ('expense', False), 'gosi_expense': ('expense', False),
    'eos_expense': ('expense', False), 'gosi_payable': ('liability_current', False),
    'eos_provision': ('liability_current', False), 'deduction': ('liability_current', False),
    'salaries_payable': ('liability_payable', True), 'advance': ('asset_receivable', True),
}


class RaceFixture(NamedTuple):
    """The committed rows one race fixture created, so its cleanup can remove exactly them."""

    company_id: int
    run_id: int
    run_name: str
    journal_id: int
    bank_id: int
    department_id: int
    employee_id: int
    structure_id: int
    plan_id: int
    center_id: int
    account_ids: tuple


@tagged('post_install', '-at_install', 'liwan')
class TestPayrollPosting(PayrollFinanceCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.dept_a = cls.make_department('Posting A')
        cls.dept_b = cls.make_department('Posting B')
        cls.env['liwan.hr.payroll.cost.center'].create({
            'company_id': cls.company.id, 'department_id': cls.dept_a.id, 'analytic_account_id': cls.riyadh.id,
        })
        cls.e1 = cls.make_employee('Posting E1', cls.dept_a)
        cls.e2 = cls.make_employee('Posting E2', cls.dept_b)
        cls.e2.version_id.country_id = cls.env.ref('base.eg')
        cls.env['liwan.hr.compensation'].search([('employee_id', '=', cls.e2.id)]).write({
            'basic_wage': 6000, 'housing_allowance': 1500, 'transport_allowance': 500,
        })
        cls.settings = cls.full_settings()
        cls.settings.default_analytic_account_id = cls.jeddah
        cls.poster = cls.user_with('pp_poster', [*PAYROLL_READ, *POSTING])

    def _post(self, run_id, user=None):
        self.login_as(user or self.poster)
        return self.api('POST', f'{RUNS}/{run_id}/post')

    def _posted(self, month=MONTH, **inputs):
        """Approve a run of ``month`` (with ``inputs`` on E1's payslip) and post it; the posted move."""
        run = self._approved_run_with(month, **inputs)
        res = self._post(run['id'])
        self.assertEqual(res.status_code, 200, res.text)
        return res.json(), self.env['account.move'].browse(res.json()['finance']['entry_id'])

    def _approved_run_with(self, month, **inputs):
        if not inputs:
            return self._approved_run([self.e1, self.e2], month)
        self.login_as(self.payroll_officer)
        run_id = self.api('POST', RUNS, json={'month': month}).json()['id']
        slip = next(
            row for row in self.api('GET', f'{RUNS}/{run_id}/payslips').json()['items']
            if row['employee']['id'] == self.e1.id
        )
        patched = self.api('PATCH', f"{RUNS}/{run_id}/payslips/{slip['id']}/inputs", json=inputs)
        self.assertEqual(patched.status_code, 200, patched.text)
        self.assertEqual(self.api('POST', f'{RUNS}/{run_id}/compute').status_code, 200)
        self.login_as(self.payroll_approver)
        approved = self.api('POST', f'{RUNS}/{run_id}/approve')
        self.assertEqual(approved.status_code, 200, approved.text)
        return approved.json()

    @staticmethod
    def _amounts(move, account):
        return sorted((line.debit, line.credit) for line in move.line_ids if line.account_id == account)

    def _line(self, move, role, analytic=None, partner=None):
        lines = move.line_ids.filtered(lambda line: line.account_id == self.accounts[role])
        if analytic:
            lines = lines.filtered(lambda line: line.analytic_distribution == {str(analytic.id): 100})
        if partner:
            lines = lines.filtered(lambda line: line.partner_id == partner.work_contact_id)
        self.assertEqual(len(lines), 1, f'{role}: {lines}')
        return lines

    def test_aggregated_entry_is_balanced_with_analytic_split(self):
        run, move = self._posted()
        self.assertEqual(run['state'], 'posted')
        self.assertEqual(move.state, 'posted')
        self.assertEqual(move.date, date(2026, 11, 30))
        self.assertEqual(move.journal_id, self.general_journal)
        self.assertEqual(move.ref, MONTH)
        self.assertEqual(move.liwan_payroll_origin, 'run')
        self.assertEqual(len(move.line_ids), 8)
        self.assertEqual(self._line(move, 'basic_expense', self.riyadh).debit, 10000.00)
        self.assertEqual(self._line(move, 'basic_expense', self.jeddah).debit, 6000.00)
        self.assertEqual(self._line(move, 'allowance_expense', self.riyadh).debit, 3500.00)
        self.assertEqual(self._line(move, 'allowance_expense', self.jeddah).debit, 2000.00)
        self.assertEqual(self._line(move, 'gosi_expense', self.riyadh).debit, 1468.75)
        self.assertEqual(self._line(move, 'gosi_expense', self.jeddah).debit, 150.00)
        self.assertEqual(self._line(move, 'salaries_payable').credit, 20281.25)
        self.assertEqual(self._line(move, 'gosi_payable').credit, 2837.50)
        self.assertEqual(sum(move.line_ids.mapped('debit')), 23118.75)
        self.assertEqual(sum(move.line_ids.mapped('credit')), 23118.75)
        self.assertFalse(move.line_ids.partner_id)
        self.assertEqual(run['finance']['entry_id'], move.id)

    def test_posting_marks_only_net_salary_lines(self):
        self.settings.deduction_account_id = self.accounts['salaries_payable']
        posting = self.env.registry['liwan.hr.payroll.posting']
        amounts = [('basic_expense', 550), ('salaries_payable', -500), ('deduction', -50)]
        for detail, month in (('aggregated', '2026-10'), ('per_employee', MONTH)):
            with self.subTest(detail=detail):
                self.settings.entry_detail = detail
                with patch.object(posting, '_liwan_slip_amounts', lambda _self, _slip: amounts):
                    _run, move = self._posted(month)
                marked = move.line_ids.filtered('liwan_payroll_net_salary')
                self.assertEqual(len(marked), 1 if detail == 'aggregated' else 2)
                self.assertEqual(sum(marked.mapped('credit')), 1000)
                self.assertTrue(all(line.account_id == self.accounts['salaries_payable'] for line in marked))
                unmarked = move.line_ids - marked
                self.assertEqual(sum(unmarked.filtered(
                    lambda line: line.account_id == self.accounts['salaries_payable'],
                ).mapped('credit')), 100)
                self.assertFalse(unmarked.filtered('liwan_payroll_net_salary'))

    def test_preview_shows_the_entry_and_the_unmapped_department(self):
        run = self._approved_run([self.e1, self.e2], MONTH)
        self.login_as(self.poster)
        res = self.api('GET', f"{RUNS}/{run['id']}/posting-preview")
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(set(body), PREVIEW_KEYS)
        self.assertEqual(body['entry_detail'], 'aggregated')
        self.assertEqual(body['date'], '2026-11-30')
        self.assertEqual(body['journal'], {'id': self.general_journal.id, 'name': self.general_journal.name})
        self.assertEqual(len(body['lines']), 8)
        self.assertTrue(all(set(line) == PREVIEW_LINE_KEYS for line in body['lines']))
        self.assertEqual(set(body['lines'][0]['account']), {'id', 'code', 'name'})
        self.assertEqual((body['debit'], body['credit']), (23118.75, 23118.75))
        self.assertEqual(
            body['warnings'],
            [{'code': 'unmapped_department', 'employee': {'id': self.e2.id, 'name': self.e2.name}}],
        )
        self.assertFalse(self.env['account.move'].search_count([('liwan_payroll_origin', '=', 'run')]))

    def test_per_employee_entry_lines(self):
        self.settings.entry_detail = 'per_employee'
        _run, move = self._posted()
        self.assertEqual(len(move.line_ids), 10)
        payable = self.accounts['salaries_payable']
        by_partner = {
            line.partner_id: line.credit for line in move.line_ids if line.account_id == payable
        }
        self.assertEqual(by_partner, {self.e1.work_contact_id: 12281.25, self.e2.work_contact_id: 8000.00})
        self.assertEqual(self._line(move, 'basic_expense', self.riyadh, self.e1).debit, 10000.00)
        self.assertEqual(self._line(move, 'basic_expense', self.riyadh, self.e1).name, self.e1.name)

    def test_setting_change_does_not_rewrite_posted_runs(self):
        _october, october_move = self._posted('2026-10')
        count = len(october_move.line_ids)
        self.settings.entry_detail = 'per_employee'
        _november, november_move = self._posted(MONTH)
        self.assertEqual(len(october_move.line_ids), count)
        self.assertEqual(count, 8)
        self.assertEqual(len(november_move.line_ids), 10)

    def test_advance_recovery_credits_employee_receivable_with_partner(self):
        _run, move = self._posted(advance_recovery_amount=500)
        advance = self._line(move, 'advance')
        self.assertEqual(advance.credit, 500.00)
        self.assertEqual(advance.partner_id, self.e1.work_contact_id)
        self.assertEqual(self._line(move, 'salaries_payable').credit, 19781.25)
        self.assertEqual(sum(move.line_ids.mapped('debit')), sum(move.line_ids.mapped('credit')))

    def test_preview_and_posting_refuse_a_missing_journal(self):
        run = self._approved_run([self.e1, self.e2], MONTH)
        self.settings.journal_id = False
        self.login_as(self.poster)
        preview = self.api('GET', f"{RUNS}/{run['id']}/posting-preview")
        posted = self._post(run['id'])
        for res in (preview, posted):
            self.assertEqual(res.status_code, 422, res.text)
            self.assertEqual(res.json()['code'], 'settings_incomplete')
            self.assertEqual(res.json()['field'], 'journal_id')
        self.assertEqual(self.api('GET', f"{RUNS}/{run['id']}").json()['state'], 'approved')
        self.assertFalse(self.env['account.move'].search_count([('liwan_payroll_origin', '=', 'run')]))

    def test_posting_is_refused_for_a_company_outside_saudi_riyals(self):
        run = self._approved_run([self.e1, self.e2], MONTH)
        usd = self.env.ref('base.USD')
        usd.active = True
        # Odoo refuses this write once journal items exist, so the fixture changes the column the check reads.
        self.env.cr.execute('UPDATE res_company SET currency_id = %s WHERE id = %s', (usd.id, self.company.id))
        self.company.invalidate_recordset(['currency_id'])
        self.login_as(self.poster)
        preview = self.api('GET', f"{RUNS}/{run['id']}/posting-preview")
        posted = self._post(run['id'])
        for res in (preview, posted):
            self.assertEqual((res.status_code, res.json()['code']), (422, 'currency_unsupported'), res.text)
        self.assertEqual(self.api('GET', f"{RUNS}/{run['id']}").json()['currency'], 'USD')

    def test_posting_journal_must_be_in_the_company_currency(self):
        run = self._approved_run([self.e1, self.e2], MONTH)
        foreign = self.env['res.currency'].search([('id', '!=', self.company.currency_id.id)], limit=1)
        foreign.active = True
        # The settings refuse a foreign journal, so it only gets there when the journal changes after the save.
        self.settings.journal_id.currency_id = foreign
        self.login_as(self.poster)
        preview = self.api('GET', f"{RUNS}/{run['id']}/posting-preview")
        posted = self._post(run['id'])
        for res in (preview, posted):
            self.assertEqual(res.status_code, 422, res.text)
            self.assertEqual(res.json()['code'], 'invalid')
            self.assertEqual(res.json()['field'], 'journal_id')
        self.assertEqual(self.api('GET', f"{RUNS}/{run['id']}").json()['state'], 'approved')
        self.assertFalse(self.env['account.move'].search_count([('liwan_payroll_origin', '=', 'run')]))

    def test_post_refuses_locked_period(self):
        run = self._approved_run([self.e1, self.e2], MONTH)
        self.company.hard_lock_date = date(2026, 11, 30)
        res = self._post(run['id'])
        self.assertEqual(res.status_code, 422, res.text)
        self.assertEqual(res.json()['code'], 'period_locked')
        self.assertEqual(res.json()['field'], 'date')
        self.assertFalse(self.env['account.move'].search_count([('liwan_payroll_origin', '=', 'run')]))
        self.assertEqual(self.api('GET', f"{RUNS}/{run['id']}").json()['state'], 'approved')

    def test_the_payroll_kinds_are_registered_and_none_is_a_system_kind(self):
        kinds = self.env['account.move']._liwan_posting_kinds()
        self.assertEqual({'payroll_run', 'payroll_payment', 'payroll_eos_provision'} - set(kinds), set())
        self.assertFalse(any(kinds[name].system for name in kinds if name.startswith('payroll_')))
        self.assertEqual(kinds['payroll_run'].policy, 'payroll_entry')
        self.assertEqual(kinds['payroll_eos_provision'].policy, 'payroll_entry')
        self.assertEqual(kinds['payroll_payment'].policy, 'salary_payment')
        self.assertIn('entry', kinds)

    def test_separated_run_uses_the_same_draft_and_requires_the_bridge_to_post(self):
        self.configure_payroll_approvals()
        run = self._approved_run([self.e1, self.e2], MONTH)
        first = self._post(run['id'])
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()['state'], 'approved')
        draft = self.env['account.move'].browse(first.json()['finance']['draft_entry_id'])
        self.assertEqual((draft.state, draft._liwan_posting_kind().name), ('draft', 'payroll_run'))
        self.assertFalse(self.env['hr.payslip.run'].browse(run['id']).liwan_move_id)
        with self.assertRaises(UserError):
            draft.write({'ref': 'Not from the run'})
        self.assertEqual(self._post(run['id']).status_code, 403)
        finisher = self.user_with('pp_finisher', [*PAYROLL_READ, *POSTING])
        self.login_as(finisher)
        self.assertIn(self.api('POST', f'/api/v1/finance/entries/{draft.id}/post').status_code, (403, 422))
        finished = self._post(run['id'], finisher)
        self.assertEqual(finished.status_code, 200, finished.text)
        self.assertEqual((finished.json()['state'], finished.json()['finance']['entry_id']), ('posted', draft.id))

    def test_a_run_posts_as_the_payroll_run_kind(self):
        run = self.env['hr.payslip.run'].browse(self._approved_run([self.e1, self.e2], MONTH)['id'])
        with self.kinds_seen() as seen:
            self.env['liwan.hr.payroll.posting']._liwan_post(run)
        self.assertEqual(set(seen), {'payroll_run'})

    def test_post_reads_the_lock_of_the_run_company_while_working_elsewhere(self):
        """The lock of the run's own company refuses the post, not the one of the session's working company."""
        run = self.env['hr.payslip.run'].browse(self._approved_run([self.e1, self.e2], MONTH)['id'])
        self.company.hard_lock_date = date(2026, 11, 30)
        env = self.env(context={'allowed_company_ids': [self.other_company.id, self.company.id]})
        with self.assertRaises(ApiError) as refusal:
            env['liwan.hr.payroll.posting']._liwan_post(run)
        self.assertEqual((refusal.exception.status, refusal.exception.code), (422, 'period_locked'))
        self.assertEqual(refusal.exception.field, 'date')
        self.assertEqual(run.liwan_state, 'approved')
        self.assertFalse(self.env['account.move'].search_count([('liwan_payroll_origin', '=', 'run')]))

    def test_post_ignores_a_locked_period_of_the_working_company(self):
        """The run's company is open, so a session whose own company locked the day still posts it."""
        run = self.env['hr.payslip.run'].browse(self._approved_run([self.e1, self.e2], MONTH)['id'])
        self.other_company.hard_lock_date = date(2026, 11, 30)
        env = self.env(context={'allowed_company_ids': [self.other_company.id, self.company.id]})
        move = env['liwan.hr.payroll.posting']._liwan_post(run)
        self.assertEqual((move.company_id, move.state), (self.company, 'posted'))
        self.assertEqual(run.liwan_state, 'posted')

    def test_post_refusal_keeps_the_run_company_when_the_working_company_is_locked(self):
        """A failure that is not a lock answers its own code, not the working company's period_locked."""
        run = self.env['hr.payslip.run'].browse(self._approved_run([self.e1, self.e2], MONTH)['id'])
        self.other_company.hard_lock_date = date(2026, 11, 30)
        env = self.env(context={'allowed_company_ids': [self.other_company.id, self.company.id]})
        refused = UserError('the analytic distribution is not valid')
        with patch.object(
            self.env.registry['account.move'], 'action_post', side_effect=refused,
        ):
            with self.assertRaises(ApiError) as refusal:
                env['liwan.hr.payroll.posting']._liwan_post(run)
        self.assertEqual((refusal.exception.status, refusal.exception.code), (422, 'invalid'))
        self.assertEqual(str(refusal.exception), str(refused))
        self.assertEqual(run.liwan_state, 'approved')

    def test_posting_uses_payslip_department_snapshot(self):
        run = self._approved_run([self.e1, self.e2], MONTH)
        self.e1.department_id = self.dept_b
        res = self._post(run['id'])
        self.assertEqual(res.status_code, 200, res.text)
        move = self.env['account.move'].browse(res.json()['finance']['entry_id'])
        self.assertEqual(self._line(move, 'basic_expense', self.riyadh).debit, 10000.00)

    def test_post_needs_both_capabilities(self):
        run = self._approved_run([self.e1, self.e2], MONTH)
        reader = self.user_with('pp_reader', list(PAYROLL_READ))
        accountant = self.user_with('pp_accountant', list(POSTING))
        for user in (reader, accountant, self.payroll_approver):
            res = self._post(run['id'], user)
            self.assertEqual(res.status_code, 403, res.text)
            self.assertEqual(res.json()['code'], 'forbidden')
            self.login_as(user)
            self.assertEqual(self.api('GET', f"{RUNS}/{run['id']}/posting-preview").status_code, 403)
        res = self._post(run['id'])
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()['state'], 'posted')

    def test_only_an_approved_run_posts_once(self):
        self.login_as(self.payroll_officer)
        draft_id = self.api('POST', RUNS, json={'month': MONTH}).json()['id']
        res = self._post(draft_id)
        self.assertEqual(res.status_code, 403, res.text)
        self.assertEqual(res.json()['code'], 'transition_forbidden')
        run, _move = self._posted('2026-10')
        again = self._post(run['id'])
        self.assertEqual(again.status_code, 403, again.text)

    def test_posted_run_is_listed_and_offers_only_the_provision_action(self):
        run = self._approved_run([self.e1, self.e2], MONTH)
        self.login_as(self.poster)
        self.assertEqual(self.api('GET', f"{RUNS}/{run['id']}").json()['allowed_actions'], ['post'])
        self.assertEqual(self._post(run['id']).status_code, 200)
        self.assertEqual(self.api('GET', f'{RUNS}?state=posted').json()['total'], 1)
        self.assertEqual(self.api('GET', f'{RUNS}?state=approved').json()['total'], 0)
        self.assertEqual(self.api('GET', f"{RUNS}/{run['id']}").json()['allowed_actions'], ['eos_provision'])

    def test_no_finance_action_is_offered_while_finance_is_off(self):
        run = self._approved_run([self.e1, self.e2], MONTH)
        self.login_as(self.poster)
        self.assertEqual(self.api('GET', f"{RUNS}/{run['id']}").json()['allowed_actions'], ['post'])
        set_hr_feature(self, 'finance.enabled', False)
        self.assertEqual(self.api('GET', f"{RUNS}/{run['id']}").json()['allowed_actions'], [])

    def test_entry_name_needs_entries_read(self):
        run, move = self._posted()
        self.assertEqual(run['finance'], {
            'entry_id': move.id, 'entry_name': move.name, 'payment_id': None, 'payment_name': None,
        })
        self.login_as(self.user_with('pp_reader_only', list(PAYROLL_READ)))
        finance = self.api('GET', f"{RUNS}/{run['id']}").json()['finance']
        self.assertEqual(finance['entry_id'], move.id)
        self.assertIsNone(finance['entry_name'])

    def test_payroll_move_cannot_be_reset_or_deleted(self):
        _run, move = self._posted()
        self.authenticate('finance_manager', 'finance_manager_pass_123')
        res = self.api('POST', f'/api/v1/finance/entries/{move.id}/reset-to-draft')
        self.assertEqual(res.status_code, 422, res.text)
        with self.assertRaises(UserError):
            move.button_cancel()
        with self.assertRaises(UserError):
            move.unlink()
        self.assertEqual(move.state, 'posted')

    def test_missing_cost_center_without_default(self):
        run = self._approved_run([self.e1, self.e2], MONTH)
        self.settings.default_analytic_account_id = False
        res = self._post(run['id'])
        self.assertEqual(res.status_code, 422, res.text)
        self.assertEqual(res.json()['code'], 'missing_cost_center')
        self.assertEqual(self.api('GET', f"{RUNS}/{run['id']}").json()['state'], 'approved')


@tagged('post_install', '-at_install', 'liwan')
class TestPayrollAccountingRace(TransactionCase):
    """The posting and the payment of one run under two real, independent transactions.

    The HTTP test classes run in Odoo's registry test mode, where ``registry.cursor()`` hands back a
    ``TestCursor`` over the test transaction itself (``odoo/tests/test_cursor.py``), so no statement
    of a second transaction can ever conflict. These tests therefore leave that mode, commit their
    own payroll fixture, and let two real REPEATABLE READ transactions run the accounting steps of
    one run: the first commits, and the second must fail on the row the first wrote -- the
    serialization failure ``odoo.service.model.retrying`` re-runs a request on -- and be refused on
    the re-run by the same "only an approved/posted run" guard the routes answer. The payment is the
    second accounting step of the same run, so both tests share this committed fixture.
    """

    def _fixture(self, month, posted=False):
        """Commit an approved (or already posted) run of the main company with its own ledger."""
        self.assertTrue(
            self.env.cr.dbname.startswith('liwan_scratch_'),
            'committed concurrency fixtures require a scratch database',
        )
        company_id = self.env.ref('base.main_company').id
        tag = uuid4().hex[:8]
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': [company_id]})
            company = env['res.company'].browse(company_id)
            code_base = 900000 + (int(tag[:4], 16) % 90) * 100
            accounts = [
                env['account.account'].create({
                    'code': str(code_base + offset), 'name': f'Payroll race {tag} {role}',
                    'account_type': account_type, 'reconcile': reconcile,
                    'company_ids': [(6, 0, company.ids)],
                })
                for offset, (role, (account_type, reconcile)) in enumerate(RACE_ACCOUNTS.items(), start=1)
            ]
            journal = env['account.journal'].create({
                'name': f'Payroll race {tag}', 'code': 'R' + tag[:4].upper(), 'type': 'general',
                'company_id': company.id,
            })
            bank = env['account.journal'].create({
                'name': f'Payroll bank {tag}', 'code': 'B' + tag[:4].upper(), 'type': 'bank',
                'company_id': company.id,
            })
            plan = env['account.analytic.plan'].create({'name': f'Payroll race {tag}'})
            center = env['account.analytic.account'].create({
                'name': f'Payroll race {tag}', 'plan_id': plan.id, 'company_id': company.id,
            })
            env['liwan.hr.payroll.finance.settings'].create({
                'company_id': company.id, 'journal_id': journal.id,
                'default_analytic_account_id': center.id,
                **{f'{role}_account_id': account.id for role, account in zip(RACE_ACCOUNTS, accounts)},
            })
            structure = env.ref('liwan_hr.structure_saudi').copy({'company_id': company.id})
            env['liwan.hr.payroll.settings']._liwan_save(company, {'structure_id': structure.id})
            department = env['hr.department'].create({
                'name': f'Payroll race {tag}', 'company_id': company.id,
            })
            env['liwan.hr.payroll.cost.center'].create({
                'company_id': company.id, 'department_id': department.id, 'analytic_account_id': center.id,
            })
            employee = env['hr.employee'].create({
                'name': f'Payroll race {tag}', 'company_id': company.id, 'department_id': department.id,
            })
            employee.version_id.write({
                'contract_date_start': date(2026, 1, 1), 'country_id': env.ref('base.sa').id,
            })
            env['liwan.hr.compensation'].create({
                'employee_id': employee.id, 'basic_wage': 10000, 'housing_allowance': 2500,
                'transport_allowance': 1000, 'iban': VALID_IBAN, 'gosi_registration_date': date(2020, 1, 1),
            })
            run = env['hr.payslip.run']._liwan_create_month(date.fromisoformat(f'{month}-01'))
            run._liwan_compute()
            run._liwan_approve()
            if posted:
                env['liwan.hr.payroll.posting']._liwan_post(run)
            fixture = RaceFixture(
                company.id, run.id, run.name, journal.id, bank.id, department.id, employee.id,
                structure.id, plan.id, center.id, tuple(account.id for account in accounts),
            )
            self.assertEqual(env['hr.payslip.run'].browse(run.id).liwan_state, 'posted' if posted else 'approved')
            cursor.commit()
        return fixture

    def _cleanup(self, fixture):
        """Remove the committed fixture: the payroll records, then the ledger it was booked in."""
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': [fixture.company_id]})
            run = env['hr.payslip.run'].browse(fixture.run_id).exists()
            if run:
                run.write({'liwan_move_id': False, 'liwan_payment_id': False})
            payments = env['account.payment'].search([
                ('company_id', '=', fixture.company_id), ('memo', '=', fixture.run_name),
            ])
            # ``account.payment.unlink`` drafts its entry, which a payroll entry refuses; the row goes
            # first and the orphan entry is removed with the moves below.
            Model.unlink(payments)
            moves = env['account.move'].search([
                ('company_id', '=', fixture.company_id),
                ('liwan_payroll_origin', 'in', ('run', 'payment')), ('ref', '=', fixture.run_name),
            ])
            if moves:
                Model.unlink(env['account.partial.reconcile'].search([
                    '|', ('debit_move_id.move_id', 'in', moves.ids), ('credit_move_id.move_id', 'in', moves.ids),
                ]))
                Model.unlink(moves.with_context(force_delete=True))
            if run:
                # The engine refuses to delete a payslip that is not draft; its own reset action lifts that.
                run.slip_ids.action_payslip_draft()
                Model.unlink(run.slip_ids)
                Model.unlink(run)
            employee = env['hr.employee'].browse(fixture.employee_id).exists()
            if employee:
                Model.unlink(env['liwan.hr.compensation'].search([('employee_id', 'in', employee.ids)]))
                Model.unlink(employee)
            env['liwan.hr.payroll.finance.settings'].search([
                ('company_id', '=', fixture.company_id), ('journal_id', '=', fixture.journal_id),
            ]).unlink()
            settings = env['liwan.hr.payroll.settings'].search([
                ('company_id', '=', fixture.company_id), ('structure_id', '=', fixture.structure_id),
            ])
            settings.unlink()
            structure = env['hr.payroll.structure'].browse(fixture.structure_id).exists()
            if structure:
                structure.unlink()
            env['liwan.hr.payroll.cost.center'].search([
                ('company_id', '=', fixture.company_id), ('department_id', '=', fixture.department_id),
            ]).unlink()
            env['hr.department'].browse(fixture.department_id).exists().unlink()
            env['account.journal'].browse([fixture.journal_id, fixture.bank_id]).exists().unlink()
            env['account.account'].browse(fixture.account_ids).exists().unlink()
            env['account.analytic.account'].browse(fixture.center_id).exists().unlink()
            plan = env['account.analytic.plan'].browse(fixture.plan_id).exists()
            if plan and not plan.account_ids:
                plan.unlink()
            cursor.commit()

    def _reading(self, fixture):
        """A committed reader of the run and of the entries and payments booked for it."""
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': [fixture.company_id]})
            return (
                env['hr.payslip.run'].browse(fixture.run_id).liwan_state,
                env['account.move'].search_count([
                    ('company_id', '=', fixture.company_id), ('liwan_payroll_origin', '=', 'run'),
                    ('ref', '=', fixture.run_name),
                ]),
                env['account.payment'].search_count([
                    ('company_id', '=', fixture.company_id), ('memo', '=', fixture.run_name),
                ]),
            )

    def test_concurrent_posting_books_one_entry(self):
        fixture = self._fixture(POST_RACE_MONTH)
        try:
            with self.registry.cursor() as loser:
                loser_env = api.Environment(loser, SUPERUSER_ID, {'allowed_company_ids': [fixture.company_id]})
                loser_run = loser_env['hr.payslip.run'].browse(fixture.run_id)
                self.assertEqual(loser_run.liwan_state, 'approved')  # the loser's own snapshot
                with self.registry.cursor() as winner:
                    winner_env = api.Environment(
                        winner, SUPERUSER_ID, {'allowed_company_ids': [fixture.company_id]},
                    )
                    move = winner_env['liwan.hr.payroll.posting']._liwan_post(
                        winner_env['hr.payslip.run'].browse(fixture.run_id),
                    )
                    winner.commit()
                    self.assertEqual(move.state, 'posted')
                with mute_logger('odoo.sql_db'), self.assertLogs('odoo.service.model', level='INFO') as logs:
                    with self.assertRaises(LiwanHrRule) as refusal:
                        service_model.retrying(
                            partial(loser_env['liwan.hr.payroll.posting']._liwan_post, loser_run),
                            env=loser_env,
                        )
                self.assertEqual(refusal.exception.status, 403)
                self.assertEqual(refusal.exception.code, 'transition_forbidden')
                self.assertTrue(
                    any('SERIALIZATION_FAILURE' in line for line in logs.output), logs.output,
                )
            self.assertEqual(self._reading(fixture), ('posted', 1, 0))
        finally:
            self._cleanup(fixture)

    def test_concurrent_payment_books_one_payment(self):
        fixture = self._fixture(PAYMENT_RACE_MONTH, posted=True)
        try:
            with self.registry.cursor() as loser:
                loser_env = api.Environment(loser, SUPERUSER_ID, {'allowed_company_ids': [fixture.company_id]})
                loser_run = loser_env['hr.payslip.run'].browse(fixture.run_id)
                self.assertEqual(loser_run.liwan_state, 'posted')  # the loser's own snapshot
                with self.registry.cursor() as winner:
                    winner_env = api.Environment(
                        winner, SUPERUSER_ID, {'allowed_company_ids': [fixture.company_id]},
                    )
                    payment = winner_env['liwan.hr.payroll.posting']._liwan_record_payment(
                        winner_env['hr.payslip.run'].browse(fixture.run_id),
                        winner_env['account.journal'].browse(fixture.bank_id), date(2027, 8, 1),
                    )
                    winner.commit()
                    self.assertEqual(payment.state, 'in_process')
                with mute_logger('odoo.sql_db'), self.assertLogs('odoo.service.model', level='INFO') as logs:
                    with self.assertRaises(LiwanHrRule) as refusal:
                        service_model.retrying(
                            partial(
                                loser_env['liwan.hr.payroll.posting']._liwan_record_payment,
                                loser_run, loser_env['account.journal'].browse(fixture.bank_id), date(2027, 8, 1),
                            ),
                            env=loser_env,
                        )
                self.assertEqual(refusal.exception.status, 403)
                self.assertEqual(refusal.exception.code, 'transition_forbidden')
                self.assertTrue(
                    any('SERIALIZATION_FAILURE' in line for line in logs.output), logs.output,
                )
            self.assertEqual(self._reading(fixture), ('paid', 1, 1))
        finally:
            self._cleanup(fixture)
