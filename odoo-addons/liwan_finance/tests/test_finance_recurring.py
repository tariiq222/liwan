# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo.exceptions import AccessError
from odoo.tests import tagged

from .test_finance_recurring_cron import SETTINGS, RecurringCase
from .write_common import INVOICES, PASSWORD

ENTRIES = '/api/v1/finance/entries'
TEMPLATES = '/api/v1/finance/entry-templates'
MONTHLY = {'auto_post': 'monthly', 'until': None}
ONCE = {'auto_post': 'at_date', 'until': None}


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceRecurring(RecurringCase):
    def test_schedules_settings_stop_does_not_resume(self):
        entry = self.draft_entry()
        once = self.draft_entry(auto_post='at_date')
        path = f'{ENTRIES}/{entry.id}/schedule'
        result = self.api('PUT', path, json=MONTHLY)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()['schedule']['author']['id'], self.manager.id)
        self.assertIn('unschedule', result.json()['allowed_actions'])
        self.assertEqual(self.api('GET', f'{ENTRIES}?schedule=scheduled').json()['total'], 2)
        self.assertEqual(self.api('GET', SETTINGS).json()['scheduled_document_count'], 1)
        self.configure(modules={'recurring': False})
        self.assertEqual((entry.auto_post, once.auto_post), ('no', 'at_date'))
        self.assertRefused(self.api('PUT', path, json=MONTHLY), 403, 'module_disabled')
        self.assertEqual(self.api('PUT', path, json=ONCE).status_code, 200)
        self.assertEqual(self.api('DELETE', path).json()['schedule']['auto_post'], 'no')
        self.configure(modules={'recurring': True})
        self.assertEqual(entry.auto_post, 'no')

    def test_invoice_filter_and_end_date(self):
        draft = self.create_invoice(self.bill_body(invoice_date=str(self.today)))
        path = f"{INVOICES}/{draft['id']}/schedule"
        for payload in [{**MONTHLY, 'until': str(self.today - timedelta(days=1))}, {**ONCE, 'until': str(self.today)}]:
            self.assertRefused(self.api('PUT', path, json=payload), 422, 'invalid', 'until')
        self.assertEqual(self.api('PUT', path, json=MONTHLY).json()['schedule']['auto_post'], 'monthly')
        self.run_cron()
        answer = self.api('GET', f'{INVOICES}?schedule=held').json()
        self.assertEqual(answer['items'][0]['schedule']['held'], {'reason': 'supplier_invoice_required'})
        self.assertRefused(self.api('GET', f'{INVOICES}?schedule=all'), 422, 'invalid', 'schedule')

    def test_schedule_guards(self):
        entry = self.draft_entry()
        for values in [{'liwan_hold_reason': 'posting_failed'}, {'liwan_recurring_author_id': self.manager.id},
                       {'auto_post_origin_id': entry.id}, {'liwan_recurring_anchor_date': self.today}]:
            with self.assertRaises(AccessError):
                entry.write(values)
            with self.assertRaises(AccessError):
                self.draft_entry(**values)
            with self.assertRaises(AccessError):
                entry.with_context(**{f'default_{key}': value for key, value in values.items()}).copy()
        self.assertEqual(self.api('PUT', f'{INVOICES}/{self.other_invoice.id}/schedule', json=MONTHLY).status_code, 404)
        closing = self.env['account.move'].with_company(self.company)._liwan_closing_entry({
            'date': self.today, 'journal_id': entry.journal_id.id, 'liwan_closing_year': self.today.year,
        })
        self.assertRefused(self.api('PUT', f'{ENTRIES}/{closing.id}/schedule', json=MONTHLY), 422, 'not_schedulable')
        self.user_with('schedule_manager', ['finance.entries.read', 'finance.entries.manage'])
        self.authenticate('schedule_manager', PASSWORD)
        self.assertRefused(self.api('PUT', f'{ENTRIES}/{entry.id}/schedule', json=MONTHLY), 403, 'forbidden')

    def template_body(self, formula='L1'):
        return {'name': 'Monthly rent', 'ref': 'RENT', 'journal_id': self._journal(self.company, 'general').id, 'lines': [
            {'sequence': 1, 'account_id': self.account('101001').id, 'name': 'Rent', 'kind': 'input', 'direction': 'debit'},
            {'sequence': 2, 'account_id': self.account('500001').id, 'name': 'Payable', 'kind': 'computed',
             'direction': 'credit', 'formula': formula},
        ]}

    def test_template_crud_generate_and_retry(self):
        body = self.template_body()
        result = self.api('POST', TEMPLATES, json=body)
        self.assertEqual(result.status_code, 201, result.text)
        path = f"{TEMPLATES}/{result.json()['id']}"
        self.assertEqual(self.api('GET', path).json(), result.json())
        self.assertEqual(self.api('GET', TEMPLATES).json()['total'], 1)
        self.assertRefused(self.api('POST', TEMPLATES, json=body), 422, 'name_taken')
        self.assertEqual(self.api('PATCH', path, json={'lines': body['lines'], 'ref': 'ABC'}).json()['ref'], 'ABC')
        generation = {'amounts': [{'sequence': 1, 'amount': 100}], 'date': str(self.today), 'schedule': MONTHLY}
        self.assertRefused(self.api('POST', f'{path}/entries', json={**generation, 'amounts': []}), 422, 'template_amounts_mismatch')
        headers = {'Idempotency-Key': 'template-retry-12'}
        created = self.setup_api('POST', f'{path}/entries', json=generation, headers=headers)
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(self.setup_api('POST', f'{path}/entries', json=generation, headers=headers).json(), created.json())
        self.assertEqual(created.json()['state'], 'draft')
        self.assertEqual(created.json()['amount_total'], 100)
        self.assertEqual(created.json()['schedule']['auto_post'], 'monthly')
        self.assertEqual(self.api('DELETE', path).status_code, 204)
        self.assertEqual(self.api('GET', path).status_code, 404)

    def test_template_rejects_unsafe_expressions_without_evaluation(self):
        for formula in ['L1**2', 'f(L1)', 'L1.x', 'L1[0]', 'L1 < 1', 'L3', 'L0', 'True', 'a' * 201]:
            with self.subTest(formula=formula):
                self.assertRefused(self.api('POST', TEMPLATES, json=self.template_body(formula)),
                                   422, 'template_formula_invalid', 'lines[1].formula')
        body = self.template_body('L1 + 5')
        template = self.api('POST', TEMPLATES, json=body).json()
        path = f"{TEMPLATES}/{template['id']}"
        generation = {'amounts': [{'sequence': 1, 'amount': 3}], 'date': str(self.today)}
        self.assertRefused(self.api('POST', f'{path}/entries', json=generation), 422, 'unbalanced')
        lines = self.template_body('L1 / 0')['lines']
        self.assertEqual(self.api('PATCH', path, json={'lines': lines}).status_code, 200)
        self.assertRefused(self.api('POST', f'{path}/entries', json=generation), 422, 'invalid')
        self.configure(modules={'recurring': False})
        self.assertRefused(self.api('GET', path), 403, 'module_disabled')
        self.assertEqual(self.api('GET', f'{TEMPLATES}/99999999').status_code, 404)

    def test_template_permissions_and_constant_only_generation(self):
        self.user_with('r1_manage', ['finance.entries.manage', 'finance.entries.read'])
        self.user_with('r1_read', ['finance.entries.read'])
        self.authenticate('r1_manage', PASSWORD)
        body = self.template_body('L1 / 2 + L1 / 2')
        body['lines'][0].update(kind='computed', formula='50')
        created = self.api('POST', TEMPLATES, json=body)
        self.assertEqual(created.status_code, 201, created.text)
        path = f"{TEMPLATES}/{created.json()['id']}"
        args = {'amounts': [], 'date': str(self.today), 'ref': 'ABC', 'partner_id': self.partner.id}
        self.assertRefused(self.api('POST', f'{path}/entries', json={**args, 'schedule': MONTHLY}), 403, 'forbidden')
        result = self.api('POST', f'{path}/entries', json=args)
        self.assertEqual(result.status_code, 201, result.text)
        self.assertEqual(result.json()['ref'], 'ABC')
        self.assertEqual([line['partner']['id'] for line in result.json()['lines']], [self.partner.id] * 2)
        self.force_lock(str(self.today))
        self.assertRefused(self.api('POST', f'{path}/entries', json=args), 422, 'period_locked')
        self.authenticate('r1_read', PASSWORD)
        self.assertEqual(self.api('GET', path).status_code, 200)
        self.assertRefused(self.api('DELETE', path), 403, 'forbidden')
        self.assertRefused(self.api('POST', TEMPLATES, json=body), 403, 'forbidden')
