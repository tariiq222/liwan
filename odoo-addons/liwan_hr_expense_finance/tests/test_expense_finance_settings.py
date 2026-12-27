# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .common import API, ExpenseFinanceCase

SETTINGS = f'{API}/finance-settings'
OFFICER_FINANCE = {
    'finance.journals.read', 'finance.invoices.read', 'finance.entries.read', 'finance.entries.manage', 'finance.entries.post',
    'finance.payments.read', 'finance.payments.manage', 'finance.payments.post',
}


@tagged('post_install', '-at_install', 'liwan')
class TestExpenseFinanceSettings(ExpenseFinanceCase):

    def _patch(self, body, user=None, revision=None):
        return self.patch_finance(body, user, revision)

    def _events(self):
        return self.env['liwan.hr.audit.event'].search([
            ('res_model', '=', 'liwan.hr.expense.settings'), ('res_id', '=', self.settings.id), ('action', '=', 'expense_finance_changed'),
        ])

    def test_the_settings_answer_the_journal_and_the_two_accounts(self):
        result = self.call(self.hr_manager, 'GET', SETTINGS)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json(), {
            'journal': {'id': self.general_journal.id, 'name': self.general_journal.name},
            'employee_payable_account': {'id': self.payable.id, 'name': self.payable.name},
            'custody_account': {'id': self.custody_account.id, 'name': self.custody_account.name},
            'revision': self.settings.revision,
        })
        self.assertEqual(self.call(self.officer, 'GET', SETTINGS).status_code, 200)
        for user in (self.claimant, self.user_with('ef_nobody', ['hr.employees.read'])):
            self.assertEqual(self.call(user, 'GET', SETTINGS).status_code, 403)

    def test_the_hr_manager_changes_the_mapping_and_the_revision_moves(self):
        revision = self.settings.revision
        other = self._account('liability_payable', (self.payable,))
        result = self._patch({'employee_payable_account_id': other.id, 'custody_account_id': None})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual((result.json()['employee_payable_account']['id'], result.json()['custody_account']), (other.id, None))
        self.settings.invalidate_recordset()
        self.assertEqual((self.settings.employee_payable_account_id, self.settings.revision), (other, revision + 1))

    def test_a_save_needs_the_revision_the_manager_read(self):
        for revision in (None, -1, '1', True, 1.5):
            with self.subTest(revision=revision):
                body = {'custody_account_id': None} if revision is None else {'custody_account_id': None, 'revision': revision}
                result = self.call(self.hr_manager, 'PATCH', SETTINGS, body)
                self.assertEqual((result.status_code, result.json()['code'], result.json()['field']), (422, 'invalid', 'revision'), result.text)
        only = self.call(self.hr_manager, 'PATCH', SETTINGS, {'revision': self.settings.revision})
        self.assertEqual((only.status_code, only.json()['field']), (422, 'journal_id'), only.text)

    def test_a_stale_revision_is_a_conflict_and_changes_nothing(self):
        stale = self.settings.revision
        self.assertEqual(self._patch({'custody_account_id': None}).status_code, 200)
        self.settings.invalidate_recordset()
        other = self._account('liability_payable', (self.payable,))
        result = self._patch({'employee_payable_account_id': other.id}, revision=stale)
        self.assertEqual((result.status_code, result.json()['code']), (409, 'conflict'), result.text)
        self.settings.invalidate_recordset()
        self.assertEqual((self.settings.employee_payable_account_id, self.settings.revision), (self.payable, stale + 1))
        self.assertEqual(len(self._events()), 1)

    def test_the_policy_and_the_mapping_share_one_revision(self):
        read = self.call(self.hr_manager, 'GET', f'{API}/settings').json()['revision']
        self.assertEqual(read, self.settings.revision)
        self.assertEqual(self.call(self.hr_manager, 'PATCH', f'{API}/settings', {'receipt_required': 'always', 'revision': read}).status_code, 200)
        stale = self._patch({'custody_account_id': None}, revision=read)
        self.assertEqual((stale.status_code, stale.json()['code']), (409, 'conflict'), stale.text)
        self.assertEqual(self._patch({'custody_account_id': None}).status_code, 200)
        policy = self.call(self.hr_manager, 'PATCH', f'{API}/settings', {'receipt_required': 'always', 'revision': read + 1})
        self.assertEqual((policy.status_code, policy.json()['code']), (409, 'conflict'), policy.text)

    def test_a_change_of_the_mapping_is_audited_with_what_moved(self):
        other = self._account('liability_payable', (self.payable,))
        self.assertFalse(self._events())
        result = self._patch({'employee_payable_account_id': other.id, 'custody_account_id': None})
        self.assertEqual(result.status_code, 200, result.text)
        event = self._events()
        self.assertEqual((event.company_id, event.create_uid), (self.company, self.hr_manager))
        changes = {change.field_name: (change.old_value, change.new_value) for change in event.change_ids}
        self.assertEqual(set(changes), {'employee_payable_account_id', 'custody_account_id'})
        self.assertEqual(changes['employee_payable_account_id'], (self.payable.display_name, other.display_name))
        self.assertEqual(changes['custody_account_id'], (self.custody_account.display_name, False))
        refused = self._patch({'journal_id': 0})
        self.assertEqual(refused.status_code, 422, refused.text)
        self.assertEqual(len(self._events()), 1)

    def test_a_policy_change_still_logs_the_policy_event_only(self):
        read = self.settings.revision
        self.assertEqual(self.call(self.hr_manager, 'PATCH', f'{API}/settings', {'receipt_required': 'always', 'revision': read}).status_code, 200)
        events = self.env['liwan.hr.audit.event'].search([('res_model', '=', 'liwan.hr.expense.settings'), ('res_id', '=', self.settings.id)])
        self.assertEqual(events.mapped('action'), ['expense_settings_changed'])
        self.assertEqual(events.change_ids.mapped('field_name'), ['receipt_required'])

    def test_the_mapping_is_checked_against_the_company(self):
        foreign = self.env['account.account'].search([('company_ids', 'in', self.other_company.ids)], limit=1)
        foreign_journal = self._journal(self.other_company, 'general')
        cases = [
            ({'journal_id': foreign_journal.id}, 'journal_id', 'invalid'),
            ({'journal_id': self.bank_journal.id}, 'journal_id', 'invalid'),
            ({'custody_account_id': foreign.id}, 'custody_account_id', 'invalid'),
            ({'employee_payable_account_id': self.travel_account.id}, None, 'invalid'),
            ({'journal_id': 'x'}, 'journal_id', 'invalid'),
            ({'unknown': 1}, 'unknown', 'invalid'),
            ({}, 'journal_id', 'invalid'),
        ]
        for body, field, code in cases:
            with self.subTest(body=body):
                result = self._patch(body)
                self.assertEqual((result.status_code, result.json()['code'], result.json().get('field')), (422, code, field), result.text)

    def test_an_account_of_the_mapping_or_of_a_category_is_not_archived(self):
        keeper = self.user_with('ef_accounts', ['finance.accounts.read', 'finance.accounts.manage'])
        accounts = self.env['account.account'].with_company(self.company).create([{
            'code': f'77910{index}', 'name': 'Mapped', 'account_type': 'asset_current', 'reconcile': True,
            'company_ids': [Command.set(self.company.ids)],
        } for index in range(3)])
        self.settings.employee_payable_account_id, self.settings.custody_account_id, self.travel.account_id = accounts
        self.travel.active = False
        for account in accounts:
            result = self.call(keeper, 'POST', f'/api/v1/finance/accounts/{account.id}/archive')
            self.assertRefused(result, 422, 'account_in_use')
            self.assertEqual(result.json()['details'], {'reason': 'account_expenses'}, result.text)
            self.assertTrue(account.active)

    def test_an_archived_account_is_not_chosen_and_one_already_named_does_not_stop_other_changes(self):
        def change_category(**body):
            self.travel.invalidate_recordset(['revision'])
            return self.call(self.hr_manager, 'PATCH', f'{API}/categories/{self.travel.id}', {'revision': self.travel.revision, **body})

        spare = self._account('expense', (self.travel_account, self.meals_account))
        (spare | self.payable | self.travel_account).write({'active': False})
        self.assertRefused(change_category(account_id=spare.id), 422, 'invalid')
        self.assertRefused(self._patch({'custody_account_id': spare.id}), 422, 'invalid', 'custody_account_id')
        category = change_category(name='Business trips', analytic_account_id=self.riyadh.id)
        self.assertEqual((category.status_code, category.json().get('name')), (200, 'Business trips'), category.text)
        self.assertEqual(category.json()['finance']['account']['id'], self.travel_account.id)
        mapping = self._patch({'journal_id': self.general_journal.id})
        self.assertEqual(mapping.status_code, 200, mapping.text)
        self.assertEqual(mapping.json()['employee_payable_account']['id'], self.payable.id)

    def test_only_the_configuration_capability_changes_the_mapping(self):
        for user in (self.officer, self.claimant, self.user_with('ef_setup', ['finance.setup.read', 'finance.setup.manage'])):
            self.assertEqual(self._patch({'custody_account_id': None}, user).status_code, 403)
        self.assertEqual(self.settings.custody_account_id, self.custody_account)

    def test_a_category_takes_and_shows_its_accounts_through_the_hr_routes(self):
        created = self.call(self.hr_manager, 'POST', f'{API}/categories', {
            'name': 'Training', 'account_id': self.travel_account.id, 'analytic_account_id': self.riyadh.id,
        })
        self.assertEqual(created.status_code, 201, created.text)
        body = created.json()
        self.assertEqual(body['finance']['account']['id'], self.travel_account.id)
        self.assertEqual(body['finance']['analytic_account']['id'], self.riyadh.id)
        patched = self.call(self.hr_manager, 'PATCH', f"{API}/categories/{body['id']}", {
            'revision': body['revision'], 'analytic_account_id': None,
        })
        self.assertEqual(patched.status_code, 200, patched.text)
        self.assertEqual(patched.json()['finance'], {
            'account': {'id': self.travel_account.id, 'name': self.travel_account.name}, 'analytic_account': None,
        })
        refused = self.call(self.hr_manager, 'POST', f'{API}/categories', {'name': 'Bad', 'account_id': 'x'})
        self.assertEqual((refused.status_code, refused.json()['field']), (422, 'account_id'), refused.text)

    def test_the_mapping_models_refuse_a_foreign_company_or_a_currency_mismatch(self):
        with self.assertRaises(ValidationError):
            self.settings.journal_id = self._journal(self.other_company, 'general')
        with self.assertRaises(ValidationError):
            self.travel.account_id = self.env['account.account'].search([('company_ids', 'in', self.other_company.ids)], limit=1)
        with self.assertRaises(ValidationError):
            self.travel.analytic_account_id = self.other_branch

    def test_the_expense_officer_role_carries_the_finance_capabilities_of_booking(self):
        granted = set(self.env.ref('liwan_hr.role_expense_officer').permission_ids.mapped('key'))
        self.assertLessEqual(OFFICER_FINANCE | {'hr.expenses.post', 'hr.custody.manage'}, granted)
        self.assertFalse(OFFICER_FINANCE & set(self.env.ref('liwan_hr.role_hr_manager').permission_ids.mapped('key')))

    def test_the_posting_policies_of_the_expense_kinds_exist_for_every_company(self):
        for company in (self.company, self.other_company):
            kinds = self.env['liwan.finance.settings']._liwan_effective(company).policy_ids.mapped('kind')
            self.assertLessEqual({'expense_entry', 'expense_payment'}, set(kinds))

    def test_a_category_shows_its_accounts_only_to_those_who_configure_or_book_expenses(self):
        shown = {'account': {'id': self.meals_account.id, 'name': self.meals_account.name},
                 'analytic_account': {'id': self.riyadh.id, 'name': self.riyadh.name}}
        for user in (self.hr_manager, self.officer):
            self.assertEqual(self.meals.with_user(user)._liwan_finance_view(), shown)
        self.assertIsNone(self.meals.with_user(self.claimant)._liwan_finance_view())
