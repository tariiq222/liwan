# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.tools.misc import file_open
from odoo.tools.translate import translation_file_reader

from .common import MANAGER_LOGIN, MANAGER_PASSWORD
from .test_finance_recurring_cron import SETTINGS, RecurringCase
from .write_common import INVOICES, PASSWORD

ENTRIES = '/api/v1/finance/entries'
TEMPLATES = '/api/v1/finance/entry-templates'
MONTHLY = {'auto_post': 'monthly', 'until': None}
ONCE = {'auto_post': 'at_date', 'until': None}


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceRecurring(RecurringCase):
    def test_recurring_server_texts_have_arabic(self):
        with file_open('liwan_finance/i18n/ar.po', 'rb') as po:
            arabic = {row['src']: row['value'] for row in translation_file_reader(po, fileformat='po')}
        texts = [
            'This document cannot be scheduled.', 'Schedule metadata is managed by Finance.', 'Review the scheduled posting.',
            'Enter one amount for each input line.', 'Computed amounts cannot be negative.', 'The computed amount is too large.',
            'Use only arithmetic and references to earlier lines.', 'Entry template not found.',
            'Stop the schedule before removing its latest occurrence.',
        ]
        texts += [label for _value, label in self.env['account.move']._fields['liwan_hold_reason'].selection]
        texts += [label for _value, label in self.env['liwan.finance.settings']._fields['recurring_on_lock'].selection]
        self.assertEqual([text for text in texts if not arabic.get(text)], [])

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
        self.assertEqual(created.json()['ref'], 'ABC')
        self.assertEqual(created.json()['amount_total'], 100)
        self.assertEqual(created.json()['schedule']['auto_post'], 'monthly')
        cleared_ref = self.api('POST', f'{path}/entries', json={
            'amounts': [{'sequence': 1, 'amount': 100}], 'date': str(self.today), 'ref': '',
        })
        self.assertEqual(cleared_ref.status_code, 201, cleared_ref.text)
        self.assertEqual(cleared_ref.json()['ref'], '')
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

    def test_non_schedulable_documents_and_family_bell_isolation(self):
        for move_type in ('out_refund', 'in_refund'):
            body = self.invoice_body(move_type=move_type) if move_type == 'out_refund' else self.bill_body(move_type=move_type)
            refund = self.create_invoice(body)
            self.assertRefused(self.api('PUT', f"{INVOICES}/{refund['id']}/schedule", json=MONTHLY), 422, 'not_schedulable')
        for move_type in ('out_receipt', 'in_receipt'):
            receipt = self.env['account.move'].with_company(self.company).create({
                'move_type': move_type, 'partner_id': self.partner.id if move_type == 'out_receipt' else self.vendor.id,
                'invoice_date': self.today,
                'invoice_line_ids': [Command.create({'name': 'R', 'quantity': 1, 'price_unit': 10, 'tax_ids': [Command.clear()]})],
            })
            self.assertRefused(self.api('PUT', f'{INVOICES}/{receipt.id}/schedule', json=MONTHLY), 422, 'not_schedulable')
        posted_inv = self.posted_invoice()
        debit = self.api('POST', f"{INVOICES}/{posted_inv['id']}/debit-note", json={'copy_lines': True}).json()
        self.assertRefused(self.api('PUT', f"{INVOICES}/{debit['id']}/schedule", json=MONTHLY), 422, 'not_schedulable')
        # Family bell isolation: entry poster sees held entry only; invoice poster sees held bill only.
        # Even if a user authored a bill and later loses invoice read, the bill bell stays hidden.
        self.user_with('r1_entry_only', ['finance.entries.read', 'finance.entries.manage', 'finance.entries.post'])
        self.user_with('r1_invoice_only', ['finance.invoices.read', 'finance.invoices.manage', 'finance.invoices.post'])
        entry = self.draft_entry(self.today - timedelta(days=1))
        entry.with_user(self.manager).auto_post = 'at_date'
        bill = self.env['account.move'].browse(self.create_invoice(self.bill_body(invoice_date=str(self.today)))['id'])
        bill.with_user(self.manager).auto_post = 'at_date'
        self.force_lock(str(self.today - timedelta(days=1)))
        self.run_cron()
        self.assertEqual((entry.liwan_hold_reason, bill.liwan_hold_reason), ('period_locked', 'supplier_invoice_required'))
        self.authenticate('r1_entry_only', PASSWORD)
        entry_bells = [row for row in self.api('GET', '/api/v1/notifications').json()['items'] if row['kind'] == 'finance.recurring_held']
        self.assertEqual([row['move_id'] for row in entry_bells], [entry.id])
        self.assertEqual(entry_bells[0]['document'], 'entry')
        self.authenticate('r1_invoice_only', PASSWORD)
        inv_bells = [row for row in self.api('GET', '/api/v1/notifications').json()['items'] if row['kind'] == 'finance.recurring_held']
        self.assertEqual([row['move_id'] for row in inv_bells], [bill.id])
        self.assertEqual(inv_bells[0]['document'], 'vendor_bill')

    def test_setup_only_manager_stops_periodic_schedules_including_frozen_on_section_off(self):
        self.user_with('r1_setup_only', ['finance.setup.read', 'finance.setup.manage'])
        self.user_with('r1_freeze_checker', ['finance.approvals.review', 'finance.entries.read'])
        revision = self.configure(modules={'approvals': True})['revision']
        self.assertEqual(self.api('POST', '/api/v1/finance/approval-processes/entry/default', json={'revision': revision}).status_code, 201)
        self.configure(policy={'entry': {'approval': 'always', 'segregation': 'off'}})
        plain = self.draft_entry()
        frozen = self.draft_entry()
        once = self.draft_entry()
        (plain | frozen).with_user(self.manager).auto_post = 'monthly'
        once.with_user(self.manager).auto_post = 'at_date'
        frozen_detail = self.api('GET', f'{ENTRIES}/{frozen.id}').json()
        self.assertEqual(self.api('POST', f'{ENTRIES}/{frozen.id}/approval/submit', json={
            'document_revision': frozen_detail['approval']['document_revision'],
        }).status_code, 201)
        template = self.api('POST', TEMPLATES, json=self.template_body()).json()
        self.authenticate('r1_setup_only', PASSWORD)
        current = self.api('GET', SETTINGS).json()
        self.assertEqual(current['scheduled_document_count'], 2)
        off = self.api('PATCH', SETTINGS, json={'revision': current['revision'], 'modules': {'recurring': False}})
        self.assertEqual(off.status_code, 200, off.text)
        self.assertEqual(off.json()['scheduled_document_count'], 0)
        self.assertEqual((plain.auto_post, frozen.auto_post, once.auto_post), ('no', 'no', 'at_date'))
        self.assertEqual(frozen.liwan_approval_request_id.state, 'pending')
        self.assertTrue(self.env['account.move.template'].browse(template['id']).exists())
        cleared = self.env['liwan.finance.audit.event'].search([
            ('action', '=', 'schedule_cleared'), ('outcome', '=', 'section_off'), ('res_id', 'in', (plain | frozen).ids),
        ])
        self.assertEqual(set(cleared.mapped('res_id')), {plain.id, frozen.id})

    def test_parent_branch_recurring_switches_follow_record_company_from_parent_session(self):
        branch = self.env['res.company'].create({'name': 'Recurring Switch Branch', 'parent_id': self.company.id})
        self.manager.company_ids = [Command.link(branch.id)]
        self.env['liwan.access.assignment']._liwan_access_create({
            'user_id': self.manager.id, 'role_id': self.env.ref('liwan_finance.role_finance_manager').id, 'company_id': branch.id,
        })
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        branch_journal = self._journal(branch, 'general')
        branch_template = self.env['account.move.template'].with_company(branch).create({
            'name': 'Branch Rent', 'company_id': branch.id, 'journal_id': branch_journal.id,
            'line_ids': [
                Command.create({'sequence': 1, 'name': 'Rent', 'account_id': self.account('101001').id, 'type': 'input', 'move_line_type': 'dr'}),
                Command.create({'sequence': 2, 'name': 'Cash', 'account_id': self.account('500001').id, 'type': 'computed',
                                'move_line_type': 'cr', 'python_code': 'L1'}),
            ],
        })
        branch_entry = self.env['account.move'].with_company(branch).create({
            'move_type': 'entry', 'date': self.today, 'journal_id': branch_journal.id,
            'line_ids': [Command.create({'account_id': self.account(code).id, side: 10, 'name': 'Branch'})
                         for code, side in [('101001', 'debit'), ('500001', 'credit')]],
        })
        settings = self.env['liwan.finance.settings']
        # Parent ON, branch OFF -> branch record routes answer 403 module_disabled; list omits branch template.
        settings._liwan_ensure(self.company).write({'module_recurring': True})
        settings._liwan_ensure(branch).write({'module_recurring': False})
        self.assertRefused(self.api('GET', f'{TEMPLATES}/{branch_template.id}'), 403, 'module_disabled')
        self.assertRefused(self.api('PATCH', f'{TEMPLATES}/{branch_template.id}', json={'ref': 'X'}), 403, 'module_disabled')
        self.assertRefused(self.api('PUT', f'{ENTRIES}/{branch_entry.id}/schedule', json=MONTHLY), 403, 'module_disabled')
        self.assertNotIn(branch_template.id, [row['id'] for row in self.api('GET', TEMPLATES).json()['items']])
        # Inverse: parent OFF, branch ON -> branch record routes succeed from parent session.
        settings._liwan_ensure(self.company).write({'module_recurring': False})
        settings._liwan_ensure(branch).write({'module_recurring': True})
        self.assertEqual(self.api('GET', f'{TEMPLATES}/{branch_template.id}').status_code, 200)
        self.assertEqual(self.api('PUT', f'{ENTRIES}/{branch_entry.id}/schedule', json=MONTHLY).status_code, 200)
        gen = self.api('POST', f'{TEMPLATES}/{branch_template.id}/entries', json={
            'date': str(self.today), 'amounts': [{'sequence': 1, 'amount': 25}],
        })
        self.assertEqual(gen.status_code, 201, gen.text)
        self.assertEqual(self.env['account.move'].browse(gen.json()['id']).company_id, branch)

    def test_template_negative_computed_amount_analytic_audit_and_line_isolation(self):
        plan = self.env['account.analytic.plan'].create({'name': 'R1 Plan'})
        center = self.env['account.analytic.account'].create({'name': 'R1 Center', 'plan_id': plan.id, 'company_id': self.company.id})
        body = self.template_body('L1')
        body['lines'][0]['analytic_distribution'] = {str(center.id): 100}
        created = self.api('POST', TEMPLATES, json=body)
        self.assertEqual(created.status_code, 201, created.text)
        tid = created.json()['id']
        expected_share = [{'account': {'id': center.id, 'name': 'R1 Center', 'code': ''}, 'percent': 100}]
        self.assertEqual(created.json()['lines'][0]['analytic_distribution'], expected_share)
        gen = self.api('POST', f'{TEMPLATES}/{tid}/entries', json={'date': str(self.today), 'amounts': [{'sequence': 1, 'amount': 80}]})
        self.assertEqual(gen.status_code, 201, gen.text)
        self.assertEqual(gen.json()['lines'][0]['analytic_distribution'], expected_share)
        # Negative computed amount refused cleanly (422 invalid on amounts).
        neg = self.api('POST', TEMPLATES, json={
            'name': 'Negative test', 'journal_id': self._journal(self.company, 'general').id, 'lines': [
                {'sequence': 1, 'account_id': self.account('101001').id, 'name': 'A', 'kind': 'input', 'direction': 'debit'},
                {'sequence': 2, 'account_id': self.account('500001').id, 'name': 'B', 'kind': 'computed', 'direction': 'credit', 'formula': 'L1 - 200'},
                {'sequence': 3, 'account_id': self.account('500001').id, 'name': 'C', 'kind': 'computed', 'direction': 'credit', 'formula': '200'},
            ],
        })
        self.assertEqual(neg.status_code, 201, neg.text)
        self.assertRefused(self.api('POST', f"{TEMPLATES}/{neg.json()['id']}/entries", json={
            'date': str(self.today), 'amounts': [{'sequence': 1, 'amount': 50}],
        }), 422, 'invalid', 'amounts')
        # Template line company rule hides other company lines.
        other_line = self.env['account.move.template'].with_company(self.other_company).create({
            'name': 'Other', 'company_id': self.other_company.id, 'journal_id': self._journal(self.other_company, 'general').id,
            'line_ids': [Command.create({'sequence': 1, 'name': 'X', 'account_id': self.env['account.account'].with_company(
                self.other_company).search([('company_ids', 'in', self.other_company.id)], limit=1).id,
                'type': 'input', 'move_line_type': 'dr'})],
        }).line_ids
        self.assertFalse(self.env['account.move.template.line'].with_user(self.manager).with_company(self.company).search([
            ('id', '=', other_line.id),
        ]))
        # Audit events recorded for template lifecycle and generated entry provenance.
        self.assertEqual(self.api('PATCH', f'{TEMPLATES}/{tid}', json={'ref': 'UPDATED'}).status_code, 200)
        self.assertEqual(self.api('DELETE', f'{TEMPLATES}/{tid}').status_code, 204)
        events = self.env['liwan.finance.audit.event'].search([('company_id', '=', self.company.id)], order='id')
        self.assertTrue({'entry_template_created', 'entry_template_changed', 'entry_template_deleted'} <= set(events.mapped('action')))
        entry_ev = events.filtered(lambda row: row.action == 'entry_created' and row.res_id == gen.json()['id'])
        self.assertEqual(entry_ev.outcome, f'template:{tid}')
