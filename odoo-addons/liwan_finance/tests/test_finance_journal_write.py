# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .write_common import PASSWORD, LiwanFinanceWriteCase

JOURNALS = '/api/v1/finance/journals'
JOURNAL_KEYS = {'id', 'name', 'code', 'type', 'currency', 'default_account', 'active', 'bank_acc_number', 'bank_name',
                'check_manual_sequencing', 'check_next_number', 'inbound_payment_methods', 'outbound_payment_methods'}


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceJournalWrite(LiwanFinanceWriteCase):

    def liquidity_account(self, code='101999'):
        return self.env['account.account'].create({
            'code': code, 'name': 'Petty cash', 'account_type': 'asset_cash', 'company_ids': [(6, 0, self.company.ids)],
        })

    def create_journal(self, **overrides):
        body = {'name': 'Branch sales', 'code': 'BRS', 'type': 'sale', **overrides}
        result = self.api('POST', JOURNALS, json=body)
        self.assertEqual(result.status_code, 201, result.text)
        return result.json()

    def test_create_a_sales_journal(self):
        journal = self.create_journal()
        self.assertEqual(set(journal), JOURNAL_KEYS)
        self.assertEqual((journal['code'], journal['type'], journal['active'], journal['currency']), ('BRS', 'sale', True, 'SAR'))
        record = self.env['account.journal'].browse(journal['id'])
        self.assertEqual(record.company_id, self.company)
        self.assertEqual(self.api('GET', f'{JOURNALS}/{journal["id"]}').json(), journal)

    def test_a_cash_journal_names_its_account(self):
        body = {'name': 'Petty cash', 'code': 'PTY', 'type': 'cash'}
        self.assertRefused(self.api('POST', JOURNALS, json=body), 422, 'invalid', 'default_account_id')
        account = self.liquidity_account()
        journal = self.create_journal(**body, default_account_id=account.id)
        self.assertEqual(journal['default_account']['id'], account.id)

    def test_journal_manager_configures_bank_and_cheque_method_without_accounting_manager(self):
        path = f'{JOURNALS}/{self.bank.id}'
        sequence = {'check_manual_sequencing': True, 'check_next_number': '00678'}
        self.assertRefused(self.api('PATCH', path, json=sequence), 403, 'module_disabled')
        self.env['liwan.finance.settings']._liwan_ensure(self.company).module_cheques = True
        account = self.env.ref(f'account.{self.company.id}_account_journal_payment_credit_account_id')
        user = self.user_with('cheque_journal_manager', ['finance.journals.manage', 'finance.journals.read'])
        self.authenticate(user.login, PASSWORD)
        result = self.api('PATCH', path, json={
            'bank_acc_number': '2087411111', 'bank_name': 'Company bank', **sequence,
            'outbound_payment_methods': [{'code': 'check_printing', 'payment_account_id': account.id}],
        })
        self.assertEqual(result.status_code, 200, result.text)
        body = result.json()
        self.assertEqual((body['bank_acc_number'], body['bank_name'], body['check_next_number']), ('2087411111', 'Company bank', '00678'))
        self.assertEqual(next(line for line in body['outbound_payment_methods'] if line['code'] == 'check_printing')['payment_account']['id'], account.id)

    def test_archived_bank_account_number_is_refused_without_wiping_existing_link(self):
        path = f'{JOURNALS}/{self.bank.id}'
        linked = self.api('PATCH', path, json={'bank_acc_number': '2087411111', 'bank_name': 'Original bank'})
        self.assertEqual(linked.status_code, 200, linked.text)
        self.env['res.partner.bank'].create({
            'acc_number': '2087499999', 'partner_id': self.company.partner_id.id,
            'company_id': self.company.id, 'active': False,
        })
        refused = self.api('PATCH', path, json={'bank_acc_number': '2087499999', 'bank_name': 'Archived bank'})
        self.assertRefused(refused, 422, 'invalid', 'bank_acc_number')
        self.bank.invalidate_recordset(['bank_account_id', 'bank_acc_number'])
        self.assertEqual(self.bank.bank_acc_number, '2087411111')
        current = self.api('GET', path).json()
        self.assertEqual((current['bank_acc_number'], current['bank_name']), ('2087411111', 'Original bank'))

    def test_the_default_account_must_be_of_this_company(self):
        foreign = self.env['account.account'].search([('company_ids', 'in', self.other_company.ids)], limit=1)
        body = {'name': 'Cash', 'code': 'CSX', 'type': 'cash', 'default_account_id': foreign.id}
        self.assertRefused(self.api('POST', JOURNALS, json=body), 422, 'invalid', 'default_account_id')

    def test_patch_changes_name_and_code_but_never_the_type(self):
        journal = self.create_journal()
        changed = self.api('PATCH', f'{JOURNALS}/{journal["id"]}', json={'name': 'Branch sales 2', 'code': 'BR2'})
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual((changed.json()['name'], changed.json()['code']), ('Branch sales 2', 'BR2'))
        self.assertRefused(self.api('PATCH', f'{JOURNALS}/{journal["id"]}', json={'type': 'purchase'}), 422, 'invalid', 'type')
        self.assertRefused(self.api('PATCH', f'{JOURNALS}/{journal["id"]}', json={}), 422, 'invalid')

    def test_refusals(self):
        for body, field in (
            ({'code': 'X', 'type': 'sale'}, 'name'),
            ({'name': 'x', 'type': 'sale'}, 'code'),
            ({'name': 'x', 'code': 'X'}, 'type'),
            ({'name': 'x', 'code': 'X', 'type': 'nope'}, 'type'),
            ({'name': 'x', 'code': 'X', 'type': 'sale', 'currency': 'ZZZ'}, 'currency'),
        ):
            with self.subTest(body=body):
                self.assertRefused(self.api('POST', JOURNALS, json=body), 422, 'invalid', field)
        # A payload company_id outside the pinned request set is the uniform not-found.
        self.assertRefused(
            self.api('POST', JOURNALS, json={'name': 'x', 'code': 'X', 'type': 'sale', 'company_id': 1}),
            404, 'not_found',
        )
        self.assertRefused(self.api('GET', f'{JOURNALS}/999999'), 404, 'not_found')

    def test_a_duplicate_code_is_refused(self):
        self.create_journal()
        self.assertRefused(self.api('POST', JOURNALS, json={'name': 'Twin', 'code': 'BRS', 'type': 'sale'}), 422, 'journal_code_taken', 'code')

    def test_archive_and_unarchive(self):
        journal = self.create_journal()
        archived = self.api('POST', f'{JOURNALS}/{journal["id"]}/archive')
        self.assertEqual((archived.status_code, archived.json()['active']), (200, False))
        self.assertNotIn(journal['id'], [item['id'] for item in self.api('GET', JOURNALS).json()['items']])
        self.assertIn(journal['id'], [item['id'] for item in self.api('GET', f'{JOURNALS}?archived=true').json()['items']])
        restored = self.api('POST', f'{JOURNALS}/{journal["id"]}/unarchive')
        self.assertEqual((restored.status_code, restored.json()['active']), (200, True))

    def test_a_journal_with_draft_entries_cannot_be_archived(self):
        journal = self.env['account.journal'].browse(self.create_journal(name='Misc 2', code='MS2', type='general')['id'])
        self.env['account.move'].create({'move_type': 'entry', 'journal_id': journal.id, 'date': '2026-10-05'})
        result = self.api('POST', f'{JOURNALS}/{journal.id}/archive')
        self.assertRefused(result, 422, 'journal_has_drafts')
        self.assertEqual(result.json()['details'], {'count': 1})
        self.assertNotIn('Accounting >', result.text)
        self.assertTrue(journal.active)

    def test_another_company_journal_is_not_found(self):
        foreign = self.other_bank
        self.assertRefused(self.api('GET', f'{JOURNALS}/{foreign.id}'), 404, 'not_found')
        self.assertRefused(self.api('PATCH', f'{JOURNALS}/{foreign.id}', json={'name': 'x'}), 404, 'not_found')
        self.assertRefused(self.api('POST', f'{JOURNALS}/{foreign.id}/archive'), 404, 'not_found')

    def test_every_write_leaves_an_audit_event_with_field_names_only(self):
        journal = self.create_journal()
        self.api('PATCH', f'{JOURNALS}/{journal["id"]}', json={'name': 'Audited'})
        self.api('POST', f'{JOURNALS}/{journal["id"]}/archive')
        events = self.env['liwan.finance.audit.event'].search([('res_model', '=', 'account.journal'), ('res_id', '=', journal['id'])])
        self.assertEqual(set(events.mapped('action')), {'journal_created', 'journal_changed', 'journal_archived'})
        self.assertEqual(events.filtered(lambda event: event.action == 'journal_changed').fields_written, 'name')

    def test_writes_need_the_manage_capability(self):
        self.user_with('journals_reader', ['finance.journals.read'])
        self.authenticate('journals_reader', PASSWORD)
        self.assertEqual(self.api('GET', JOURNALS).status_code, 200)
        body = {'name': 'x', 'code': 'XX', 'type': 'sale'}
        self.assertRefused(self.api('POST', JOURNALS, json=body), 403, 'forbidden')
        self.assertRefused(self.api('PATCH', f'{JOURNALS}/{self.bank.id}', json={'name': 'x'}), 403, 'forbidden')
        self.assertRefused(self.api('POST', f'{JOURNALS}/{self.bank.id}/archive'), 403, 'forbidden')
        self.user_with('journals_writer', ['finance.journals.manage', 'finance.journals.read'])
        self.authenticate('journals_writer', PASSWORD)
        self.assertEqual(self.api('POST', JOURNALS, json=body).status_code, 201)

    def method_account(self, account_type, code, *, reconcile=True, company=None, active=True):
        company = company or self.company
        return self.env['account.account'].create({
            'code': code, 'name': f'Method {code}', 'account_type': account_type, 'reconcile': reconcile,
            'company_ids': [(6, 0, company.ids)], 'active': active,
        })

    def set_method_account(self, account):
        body = {'inbound_payment_methods': [{'code': 'manual', 'payment_account_id': account.id}]}
        return self.api('PATCH', f'{JOURNALS}/{self.bank.id}', json=body)

    def test_a_payment_method_account_must_be_one_stock_would_offer(self):
        for account_type, code, options in (
            ('asset_receivable', '101801', {}),
            ('income', '101802', {}),
            ('asset_current', '101803', {'active': False}),
            ('asset_current', '101804', {'company': self.other_company}),
        ):
            with self.subTest(code=code):
                self.assertRefused(self.set_method_account(self.method_account(account_type, code, **options)),
                                   422, 'invalid', 'inbound_payment_methods')
        unreconcilable = self.method_account('asset_current', '101805', reconcile=False)
        self.assertRefused(self.set_method_account(unreconcilable), 422, 'invalid', 'inbound_payment_methods')

    def test_a_current_account_and_the_journal_default_account_are_accepted(self):
        for account in (self.method_account('asset_current', '101806'), self.method_account('liability_current', '101807'),
                        self.bank.default_account_id):
            with self.subTest(account=account.code):
                result = self.set_method_account(account)
                self.assertEqual(result.status_code, 200, result.text)
                line = next(row for row in result.json()['inbound_payment_methods'] if row['code'] == 'manual')
                self.assertEqual(line['payment_account']['id'], account.id)
