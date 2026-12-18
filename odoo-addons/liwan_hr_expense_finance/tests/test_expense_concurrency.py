# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest.mock import Mock, patch
from uuid import uuid4

from psycopg2.errors import SerializationFailure
from psycopg2.extras import Json

from odoo import SUPERUSER_ID, Command, api
from odoo.tests import TransactionCase, new_test_user, tagged

from .common import DAY
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_hr.models.expense_constants import WRITE_CONTEXT, WRITE_TOKEN

BUSY = 409
POLICY_FIELDS = ('status', 'valid_until', 'features', 'retained_read_features', 'terminology', 'support_access_enabled', 'policy_revision')
# The policy lock answers one, the claim or employee lock the other; a row another transaction committed since this one
# began cannot be locked on its stale snapshot, which the database refuses (Odoo replays such a request).
BUSY_ERRORS = (ApiError, LiwanAccessRule, SerializationFailure)


@tagged('post_install', '-at_install', 'liwan')
class TestExpenseConcurrency(TransactionCase):
    """Two open transactions on one claim, custody or employee: the second is told to retry, nothing is booked twice."""

    def _fixture(self):
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'Committed fixtures require an isolated scratch database.')
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, {})
            company = env.company
            # The other cursors read the committed tenant policy: a bare scratch database has every application closed.
            profile = env.ref('liwan_platform.tenant_profile')
            cursor.execute('SELECT %s FROM liwan_tenant_profile WHERE id = %%s' % ', '.join(POLICY_FIELDS), [profile.id])
            policy = dict(zip(POLICY_FIELDS, cursor.fetchone()))
            profile._liwan_initialize_legacy_policy(env['liwan.feature.registry']._liwan_installed_module_ids())
            Account = env['account.account']
            expense = Account.search([('company_ids', 'in', company.ids), ('account_type', '=', 'expense')], limit=1)
            payable = Account.search([('company_ids', 'in', company.ids), ('account_type', '=', 'liability_payable')], limit=1)
            custody_account = Account.search([('company_ids', 'in', company.ids), ('account_type', '=', 'asset_receivable')], limit=1)
            settings = env['liwan.hr.expense.settings'].search([('company_id', '=', company.id)])
            category = env['liwan.hr.expense.category'].search([('company_id', '=', company.id), ('code', '=', 'travel')])
            saved = {
                'settings': {name: settings[name].id if hasattr(settings[name], 'id') else settings[name]
                             for name in ('journal_id', 'employee_payable_account_id', 'custody_account_id', 'custody', 'claim_approval')},
                'category': category.account_id.id, 'policy': policy,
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
                'custodies': [first.id, second.id], 'profile': profile.id, 'category': category.id, 'settings_id': settings.id, 'saved': saved,
                'bank': env['account.journal'].search([('company_id', '=', company.id), ('type', 'in', ('bank', 'cash'))], limit=1).id,
            }
            cursor.commit()
        return fixture

    def _env(self, cursor, fixture):
        return api.Environment(cursor, fixture['user'], {'allowed_company_ids': [fixture['company']]})

    def _admin(self, cursor, fixture):
        return api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': [fixture['company']]})

    def _cleanup(self, fixture):
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': [fixture['company']]})
            saved = fixture['saved']
            env['liwan.hr.expense.settings'].browse(fixture['settings_id']).write(saved['settings'])
            env['liwan.hr.expense.category'].browse(fixture['category']).write({'account_id': saved['category']})
            # The model refuses to empty a policy it validates, so the tenant row goes back by SQL.
            cursor.execute(
                'UPDATE liwan_tenant_profile SET %s WHERE id = %%s' % ', '.join('%s = %%s' % name for name in saved['policy']),
                [Json(value) if isinstance(value, (dict, list)) else value for value in saved['policy'].values()] + [fixture['profile']],
            )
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
            self.assertEqual(getattr(error, 'status', BUSY), BUSY)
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

    def test_a_save_of_the_mapping_in_flight_tells_a_second_save_and_a_stale_one_to_retry(self):
        fixture = self._fixture()
        try:
            with self.registry.cursor() as first, self.registry.cursor() as second:
                winner = self._admin(first, fixture)['liwan.hr.expense.settings']
                loser = self._admin(second, fixture)['liwan.hr.expense.settings']
                revision = winner._liwan_current().revision
                winner.action_save_finance({'custody_account_id': False}, revision)
                self._assert_busy(loser.action_save_finance, {'custody_account_id': False}, revision)
                first.commit()
                second.rollback()
            with self.registry.cursor() as cursor:
                stale = self._admin(cursor, fixture)['liwan.hr.expense.settings']
                self.assertEqual(stale._liwan_current().revision, revision + 1)
                self._assert_busy(stale.action_save_finance, {'custody_account_id': False}, revision)
        finally:
            self._cleanup(fixture)

    def test_a_change_of_the_custody_account_in_flight_with_an_issue_is_told_to_retry(self):
        fixture = self._fixture()
        try:
            with self.registry.cursor() as first, self.registry.cursor() as second:
                one = self._env(first, fixture)['liwan.hr.custody'].browse(fixture['custodies'][0])
                one.action_issue(one.revision, self._env(first, fixture)['account.journal'].browse(fixture['bank']), DAY)
                loser = self._admin(second, fixture)['liwan.hr.expense.settings']
                self._assert_busy(loser.action_save_finance, {'custody_account_id': False}, loser._liwan_current().revision)
                second.rollback()
                first.rollback()
        finally:
            self._cleanup(fixture)

    def test_a_refusal_on_a_snapshot_taken_before_a_staged_post_cannot_orphan_the_staged_entry(self):
        fixture = self._fixture()
        staged = Mock(state='draft')
        try:
            with self.registry.cursor() as first, self.registry.cursor() as second:
                winner = self._env(first, fixture)['liwan.hr.expense.claim'].browse(fixture['claim'])
                loser = self._env(second, fixture)['liwan.hr.expense.claim'].browse(fixture['claim'])
                revision = winner.revision
                second.execute('SELECT 1')
                with patch('odoo.addons.liwan_hr_expense_finance.models.expense_claim.stage_or_post', return_value=staged):
                    winner.action_post(revision)
                first.commit()
                self._assert_busy(loser.action_refuse, revision, 'late')
                second.rollback()
            with self.registry.cursor() as cursor:
                cursor.execute('SELECT state, revision FROM liwan_hr_expense_claim WHERE id = %s', [fixture['claim']])
                self.assertEqual(cursor.fetchone(), ('approved', revision + 1))
        finally:
            self._cleanup(fixture)

    def test_a_cancel_of_a_draft_custody_on_a_snapshot_taken_before_a_staged_issue_is_told_to_retry(self):
        fixture = self._fixture()
        staged = Mock(state='draft')
        try:
            with self.registry.cursor() as first, self.registry.cursor() as second:
                winner = self._env(first, fixture)['liwan.hr.custody'].browse(fixture['custodies'][0])
                loser = self._env(second, fixture)['liwan.hr.custody'].browse(fixture['custodies'][0])
                revision = winner.revision
                journal = self._env(first, fixture)['account.journal'].browse(fixture['bank'])
                second.execute('SELECT 1')
                with patch('odoo.addons.liwan_hr_expense_finance.models.expense_custody.stage_or_post', return_value=staged):
                    winner.action_issue(revision, journal, DAY)
                first.commit()
                self._assert_busy(loser.action_cancel, revision)
                second.rollback()
            with self.registry.cursor() as cursor:
                cursor.execute('SELECT state, revision FROM liwan_hr_custody WHERE id = %s', [fixture['custodies'][0]])
                self.assertEqual(cursor.fetchone(), ('draft', revision + 1))
        finally:
            self._cleanup(fixture)

    def test_a_second_staged_return_on_a_snapshot_taken_before_the_first_is_told_to_retry(self):
        fixture = self._fixture()
        staged = Mock(state='draft')
        custody_id = fixture['custodies'][0]
        try:
            with self.registry.cursor() as cursor:
                self._admin(cursor, fixture)['liwan.hr.custody'].browse(custody_id).with_context(**{WRITE_CONTEXT: WRITE_TOKEN}).write({'state': 'issued'})
                cursor.commit()
            with self.registry.cursor() as first, self.registry.cursor() as second:
                winner = self._env(first, fixture)['liwan.hr.custody'].browse(custody_id)
                loser = self._env(second, fixture)['liwan.hr.custody'].browse(custody_id)
                revision = winner.revision
                journal = self._env(first, fixture)['account.journal'].browse(fixture['bank'])
                second.execute('SELECT 1')
                with patch('odoo.addons.liwan_hr_expense_finance.models.expense_custody.stage_or_post', return_value=staged):
                    winner.action_return(revision, journal, DAY, 10.0)
                    first.commit()
                    first.execute('SELECT revision FROM liwan_hr_custody WHERE id = %s', [custody_id])
                    self.assertEqual(first.fetchone()[0], revision + 1)
                    self._assert_busy(loser.action_return, revision, self._env(second, fixture)['account.journal'].browse(fixture['bank']), DAY, 10.0)
                second.rollback()
            with self.registry.cursor() as cursor:
                cursor.execute('SELECT count(*) FROM liwan_hr_custody_return WHERE custody_id = %s', [custody_id])
                self.assertEqual(cursor.fetchone()[0], 1)
        finally:
            with self.registry.cursor() as cursor:
                cursor.execute('DELETE FROM liwan_hr_custody_return WHERE custody_id = %s', [custody_id])
                cursor.commit()
            self._cleanup(fixture)

    def test_a_second_staged_payment_on_a_snapshot_taken_before_the_first_is_told_to_retry(self):
        fixture = self._fixture()
        staged = Mock(state='draft')
        claim_id = fixture['claim']
        try:
            with self.registry.cursor() as cursor:
                claim = self._admin(cursor, fixture)['liwan.hr.expense.claim'].browse(claim_id)
                claim.action_post(claim.revision)
                self.assertEqual(claim.state, 'posted')
                cursor.commit()
            with self.registry.cursor() as first, self.registry.cursor() as second:
                winner = self._env(first, fixture)['liwan.hr.expense.claim'].browse(claim_id)
                loser = self._env(second, fixture)['liwan.hr.expense.claim'].browse(claim_id)
                revision = winner.revision
                journal = self._env(first, fixture)['account.journal'].browse(fixture['bank'])
                second.execute('SELECT 1')
                with patch('odoo.addons.liwan_hr_expense_finance.models.expense_claim.stage_or_post', return_value=staged) as stage:
                    winner.action_pay(revision, journal, DAY)
                    first.commit()
                    self._assert_busy(loser.action_pay, revision, self._env(second, fixture)['account.journal'].browse(fixture['bank']), DAY)
                    self.assertEqual(stage.call_count, 1)
                second.rollback()
            with self.registry.cursor() as cursor:
                cursor.execute('SELECT state, revision FROM liwan_hr_expense_claim WHERE id = %s', [claim_id])
                self.assertEqual(cursor.fetchone(), ('posted', revision + 1))
        finally:
            with self.registry.cursor() as cursor:
                cursor.execute('SELECT liwan_move_id FROM liwan_hr_expense_claim WHERE id = %s', [claim_id])
                move_id = cursor.fetchone()[0]
                cursor.execute('UPDATE liwan_hr_expense_claim SET liwan_move_id = NULL, state = %s WHERE id = %s', ['approved', claim_id])
                if move_id:
                    cursor.execute('DELETE FROM account_move_line WHERE move_id = %s', [move_id])
                    cursor.execute('DELETE FROM account_move WHERE id = %s', [move_id])
                cursor.commit()
            self._cleanup(fixture)

    def test_a_second_custody_claim_submitted_on_a_stale_snapshot_cannot_pass_the_balance_check(self):
        fixture = self._fixture()
        try:
            with self.registry.cursor() as cursor:
                env = api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': [fixture['company']]})
                settings = env['liwan.hr.expense.settings'].browse(fixture['settings_id'])
                fixture['receipt_required'] = settings.receipt_required
                settings.write({'receipt_required': 'off'})
                holder = new_test_user(env, login='exp_hold_' + uuid4().hex, groups='liwan_core.group_employee', company_id=fixture['company'],
                                       company_ids=[Command.set([fixture['company']])], context={'no_reset_password': True})
                env['liwan.access.service']._liwan_replace_assignments(
                    holder, [{'role_id': env.ref('liwan_core.role_employee').id, 'company_id': fixture['company']}])
                employee = env['hr.employee'].create({'name': 'Race holder', 'company_id': fixture['company'], 'user_id': holder.id})
                custody = env['liwan.hr.custody'].create({'employee_id': employee.id, 'amount': 100.0, 'purpose': 'Race'})
                custody.with_context(**{WRITE_CONTEXT: WRITE_TOKEN}).write({'state': 'issued'})
                claims = env['liwan.hr.expense.claim'].create([{
                    'employee_id': employee.id, 'date': DAY, 'funding': 'custody', 'custody_id': custody.id,
                    'line_ids': [Command.create({'date': DAY, 'category_id': fixture['category'], 'description': 'Race', 'amount': 60.0})],
                } for _ in range(2)])
                fixture.update({'holder': holder.id, 'holder_partner': holder.partner_id.id, 'holder_employee': employee.id,
                                'holder_custody': custody.id, 'holder_claims': claims.ids})
                cursor.commit()
            with self.registry.cursor() as first, self.registry.cursor() as second:
                env_one, env_two = (api.Environment(cursor, fixture['holder'], {'allowed_company_ids': [fixture['company']]}) for cursor in (first, second))
                winner = env_one['liwan.hr.expense.claim'].browse(fixture['holder_claims'][0])
                loser = env_two['liwan.hr.expense.claim'].browse(fixture['holder_claims'][1])
                second.execute('SELECT 1')
                winner.action_submit(winner.revision)
                self.assertEqual(winner.state, 'approved')
                first.commit()
                self._assert_busy(loser.action_submit, loser.revision)
                second.rollback()
            with self.registry.cursor() as cursor:
                cursor.execute('SELECT state FROM liwan_hr_expense_claim WHERE id IN %s ORDER BY id', [tuple(fixture['holder_claims'])])
                self.assertEqual([row[0] for row in cursor.fetchall()], ['approved', 'draft'])
        finally:
            with self.registry.cursor() as cursor:
                if 'holder' in fixture:
                    cursor.execute('DELETE FROM liwan_hr_expense_line WHERE claim_id IN %s', [tuple(fixture['holder_claims'])])
                    cursor.execute('DELETE FROM liwan_hr_expense_claim WHERE id IN %s', [tuple(fixture['holder_claims'])])
                    cursor.execute('DELETE FROM liwan_hr_custody WHERE id = %s', [fixture['holder_custody']])
                    env = api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': [fixture['company']]})
                    env['hr.employee'].browse(fixture['holder_employee']).unlink()
                    env['res.users'].browse(fixture['holder']).unlink()
                    env['res.partner'].browse(fixture['holder_partner']).unlink()
                if 'receipt_required' in fixture:
                    cursor.execute('UPDATE liwan_hr_expense_settings SET receipt_required = %s WHERE id = %s', [fixture['receipt_required'], fixture['settings_id']])
                cursor.commit()
            self._cleanup(fixture)
