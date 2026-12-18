# Part of Odoo. See LICENSE file for full copyright and licensing details.
from uuid import uuid4

from odoo import SUPERUSER_ID, Command, api
from odoo.tests import TransactionCase, new_test_user, tagged

from .common import DAY
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_hr.models.expense_constants import WRITE_CONTEXT, WRITE_TOKEN

BUSY = 409
# The policy lock answers one, the claim or employee lock the other.
BUSY_ERRORS = (ApiError, LiwanAccessRule)


@tagged('post_install', '-at_install', 'liwan')
class TestExpenseConcurrency(TransactionCase):
    """Two open transactions on one claim, custody or employee: the second is told to retry, nothing is booked twice."""

    def _fixture(self):
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'Committed fixtures require an isolated scratch database.')
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, {})
            company = env.company
            Account = env['account.account']
            expense = Account.search([('company_ids', 'in', company.ids), ('account_type', '=', 'expense')], limit=1)
            payable = Account.search([('company_ids', 'in', company.ids), ('account_type', '=', 'liability_payable')], limit=1)
            custody_account = Account.search([('company_ids', 'in', company.ids), ('account_type', '=', 'asset_receivable')], limit=1)
            settings = env['liwan.hr.expense.settings'].search([('company_id', '=', company.id)])
            category = env['liwan.hr.expense.category'].search([('company_id', '=', company.id), ('code', '=', 'travel')])
            saved = {
                'settings': {name: settings[name].id if hasattr(settings[name], 'id') else settings[name]
                             for name in ('journal_id', 'employee_payable_account_id', 'custody_account_id', 'custody', 'claim_approval')},
                'category': category.account_id.id,
            }
            settings.write({
                'journal_id': env['account.journal'].search([('company_id', '=', company.id), ('type', '=', 'general')], limit=1).id,
                'employee_payable_account_id': payable.id, 'custody_account_id': custody_account.id,
                'custody': 'on', 'claim_approval': 'off',
            })
            category.write({'account_id': expense.id})
            user = new_test_user(env, login='exp_race_' + uuid4().hex, groups='liwan_core.group_employee', company_id=company.id,
                                 company_ids=[Command.set(company.ids)], context={'no_reset_password': True})
            env['liwan.access.service']._liwan_replace_assignments(
                user, [{'role_id': env.ref('liwan_hr.role_expense_officer').id, 'company_id': company.id}])
            employee = env['hr.employee'].create({'name': 'Race claimant', 'company_id': company.id})
            claim = env['liwan.hr.expense.claim'].create({
                'employee_id': employee.id, 'date': DAY,
                'line_ids': [Command.create({'date': DAY, 'category_id': category.id, 'description': 'Race', 'amount': 25.0})],
            })
            claim.with_context(**{WRITE_CONTEXT: WRITE_TOKEN}).write({'state': 'approved'})
            first, second = (env['liwan.hr.custody'].create({'employee_id': employee.id, 'amount': 100.0, 'purpose': f'Race {n}'}) for n in (1, 2))
            fixture = {
                'company': company.id, 'user': user.id, 'partner': user.partner_id.id, 'employee': employee.id, 'claim': claim.id,
                'custodies': [first.id, second.id], 'category': category.id, 'settings_id': settings.id, 'saved': saved,
                'bank': env['account.journal'].search([('company_id', '=', company.id), ('type', 'in', ('bank', 'cash'))], limit=1).id,
            }
            cursor.commit()
        return fixture

    def _env(self, cursor, fixture):
        return api.Environment(cursor, fixture['user'], {'allowed_company_ids': [fixture['company']]})

    def _cleanup(self, fixture):
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': [fixture['company']]})
            saved = fixture['saved']
            env['liwan.hr.expense.settings'].browse(fixture['settings_id']).write(saved['settings'])
            env['liwan.hr.expense.category'].browse(fixture['category']).write({'account_id': saved['category']})
            # The model refuses to delete a claim or a custody that was booked; the fixture never booked one.
            cursor.execute('DELETE FROM liwan_hr_expense_line WHERE claim_id = %s', [fixture['claim']])
            cursor.execute('DELETE FROM liwan_hr_expense_claim WHERE id = %s', [fixture['claim']])
            cursor.execute('DELETE FROM liwan_hr_custody WHERE id IN %s', [tuple(fixture['custodies'])])
            env['hr.employee'].browse(fixture['employee']).unlink()
            env['res.users'].browse(fixture['user']).unlink()
            env['res.partner'].browse(fixture['partner']).unlink()
            cursor.commit()

    def _assert_busy(self, action, *args):
        try:
            action(*args)
        except BUSY_ERRORS as error:
            self.assertEqual(error.status, BUSY)
        else:
            self.fail('the second transaction was not told to retry')

    def test_a_second_post_of_one_claim_in_flight_is_told_to_retry_and_books_nothing(self):
        fixture = self._fixture()
        try:
            with self.registry.cursor() as first, self.registry.cursor() as second:
                winner = self._env(first, fixture)['liwan.hr.expense.claim'].browse(fixture['claim'])
                loser = self._env(second, fixture)['liwan.hr.expense.claim'].browse(fixture['claim'])
                revision = winner.revision
                winner.action_post(revision)
                self.assertEqual(winner.state, 'posted')
                self._assert_busy(loser.action_post, revision)
                second.rollback()
                first.rollback()
            with self.registry.cursor() as cursor:
                cursor.execute('SELECT count(*) FROM account_move WHERE liwan_expense_claim_id = %s', [fixture['claim']])
                self.assertEqual(cursor.fetchone()[0], 0)
                cursor.execute('SELECT state FROM liwan_hr_expense_claim WHERE id = %s', [fixture['claim']])
                self.assertEqual(cursor.fetchone()[0], 'approved')
        finally:
            self._cleanup(fixture)

    def test_two_issues_for_one_employee_in_flight_cannot_both_pass_the_limit_check(self):
        fixture = self._fixture()
        try:
            with self.registry.cursor() as first, self.registry.cursor() as second:
                one = self._env(first, fixture)['liwan.hr.custody'].browse(fixture['custodies'][0])
                two = self._env(second, fixture)['liwan.hr.custody'].browse(fixture['custodies'][1])
                journal_one = self._env(first, fixture)['account.journal'].browse(fixture['bank'])
                journal_two = self._env(second, fixture)['account.journal'].browse(fixture['bank'])
                one.action_issue(one.revision, journal_one, DAY)
                self.assertEqual(one.state, 'issued')
                self._assert_busy(two.action_issue, two.revision, journal_two, DAY)
                second.rollback()
                first.rollback()
            with self.registry.cursor() as cursor:
                cursor.execute('SELECT state FROM liwan_hr_custody WHERE id IN %s', [tuple(fixture['custodies'])])
                self.assertEqual([row[0] for row in cursor.fetchall()], ['draft', 'draft'])
        finally:
            self._cleanup(fixture)
