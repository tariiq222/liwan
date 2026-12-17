# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import MANAGER_LOGIN, MANAGER_PASSWORD
from .write_common import INVOICES, PASSWORD, LiwanFinanceWriteCase
from odoo.addons.liwan_finance.models.posting_gate import PostingRefused

SETTINGS = '/api/v1/finance/settings'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceApprovalPosting(LiwanFinanceWriteCase):
    def configure(self, **payload):
        revision = self.api('GET', SETTINGS).json()['revision']
        result = self.api('PATCH', SETTINGS, json={'revision': revision, **payload})
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def test_creator_refused_even_without_a_review(self):
        self.configure(modules={'approvals': True}, policy={'vendor_bill': {'segregation': 'creator_cannot_post'}})
        bill = self.create_invoice(self.bill_body())
        self.assertIn({'action': 'post', 'reason': 'segregation_violation'}, bill['blocked_actions'])
        self.assertRefused(self.api('POST', f"{INVOICES}/{bill['id']}/post", json={}), 403, 'segregation_violation')
        self.configure(modules={'approvals': False})
        self.assertEqual(self.post_invoice(bill['id'])['state'], 'posted')

    def test_date_rewrite_survives_disable_and_excludes_purchases(self):
        self.configure(policy={'customer_invoice': {'invoice_date_on_post': 'set_at_post'}})
        today = fields.Date.context_today(self.company.with_context(tz='Asia/Riyadh'))
        body = self.invoice_body(invoice_date='2025-02-01')
        self.assertEqual(self.posted_invoice(body)['invoice_date'], str(today))
        bill = self.bill_body(invoice_date='2025-02-01')
        self.assertEqual(self.posted_invoice(bill)['invoice_date'], '2025-02-01')

    def enable_review(self, kind='customer_invoice', **policy):
        self.user_with('date_checker', ['finance.approvals.review', 'finance.invoices.read'])
        revision = self.configure(modules={'approvals': True})['revision']
        response = self.api('POST', f'/api/v1/finance/approval-processes/{kind}/default', json={'revision': revision})
        self.assertEqual(response.status_code, 201, response.text)
        self.configure(policy={kind: {'approval': 'always', **policy}})

    def approved(self, day, *, bill=False):
        draft = self.create_invoice((self.bill_body if bill else self.invoice_body)(invoice_date=str(day)))
        path = f"{INVOICES}/{draft['id']}/approval"
        response = self.api('POST', f'{path}/submit', json={'document_revision': draft['approval']['document_revision']})
        self.assertEqual(response.status_code, 201, response.text)
        approval = response.json()['approval']
        self.authenticate('date_checker', PASSWORD)
        result = self.api('POST', f'{path}/approve', json={key: approval[key] for key in ('request_id', 'revision')})
        self.assertEqual(result.status_code, 200, result.text)
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        return self.env['account.move'].browse(draft['id'])

    def test_registration_age_boundary_is_original_even_for_set_at_post(self):
        self.enable_review(invoice_date_on_post='set_at_post')
        today = fields.Date.context_today(self.company.with_context(tz='Asia/Riyadh'))
        yesterday = today - timedelta(days=1)
        move = self.approved(yesterday)
        self.configure(approved_invoice_max_age_days=0)
        self.assertRefused(self.api('POST', f'{INVOICES}/{move.id}/post', json={}), 422, 'approved_invoice_too_old')
        self.assertEqual(move.invoice_date, yesterday)
        self.configure(approved_invoice_max_age_days=1)
        self.assertEqual(self.post_invoice(move.id)['invoice_date'], str(today))
        settings = self.env['liwan.finance.settings']._liwan_row(self.company)
        before = settings.approval_fence
        self.assertEqual(self.api('POST', f'{INVOICES}/{move.id}/reset-to-draft', json={}).status_code, 200)
        self.assertFalse(move.liwan_approval_request_id)
        self.assertEqual(settings.approval_fence, before)
        self.assertRefused(self.api('POST', f'{INVOICES}/{move.id}/post', json={}), 422, 'approval_required')

    def test_original_date_lock_takes_precedence_over_rewrite_with_no_age_cap(self):
        self.enable_review(invoice_date_on_post='set_at_post')
        move = self.approved('2025-02-01')
        self.force_lock('2025-02-28')
        self.assertRefused(self.api('POST', f'{INVOICES}/{move.id}/post', json={}), 422, 'period_locked')
        self.assertEqual(str(move.invoice_date), '2025-02-01')

    def test_soft_post_cannot_schedule_a_future_approved_draft(self):
        self.enable_review('vendor_bill')
        move = self.approved(fields.Date.today() + timedelta(days=30), bill=True)
        self.assertGreater(move.date, fields.Date.today())
        with self.assertRaises(PostingRefused) as raised, self.env.cr.savepoint():
            move._post(soft=True)
        self.assertEqual(raised.exception.code, 'approval_frozen')
        self.assertEqual((move.state, move.auto_post), ('draft', 'no'))

    def test_future_scheduling_requires_post_right_and_cannot_delegate_segregation_to_cron(self):
        day = fields.Date.today() + timedelta(days=30)
        draft = self.create_invoice(self.bill_body(invoice_date=str(day)))
        move = self.env['account.move'].browse(draft['id'])
        self.assertGreater(move.date, fields.Date.today())
        clerk = self.user_with('schedule_clerk', ['finance.invoices.read', 'finance.invoices.manage'])
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            move.with_user(clerk)._post(soft=True)
        self.configure(modules={'approvals': True}, policy={'vendor_bill': {'segregation': 'creator_cannot_post'}})
        self.assertEqual(move.create_uid, self.manager)
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            move.with_user(clerk).write({'auto_post': 'at_date'})
        move.with_user(self.manager)._post(soft=True)
        self.assertEqual((move.state, move.auto_post, move.liwan_recurring_author_id), ('draft', 'at_date', self.manager))
        with patch.object(fields.Date, 'context_today', return_value=day), patch.object(type(self.env['ir.cron']), '_commit_progress'):
            self.env['account.move']._autopost_draft_entries()
        self.assertEqual((move.state, move.liwan_hold_reason), ('draft', 'poster_required'))

    def test_cron_cannot_post_a_schedule_that_predates_segregation(self):
        draft = self.create_invoice(self.bill_body(invoice_date=str(fields.Date.today())))
        move = self.env['account.move'].browse(draft['id'])
        move.with_user(self.manager).auto_post = 'at_date'
        self.configure(modules={'approvals': True}, policy={'vendor_bill': {'segregation': 'creator_cannot_post'}})
        with self.assertRaises(PostingRefused) as refused, self.env.cr.savepoint():
            move._post(soft=True)
        self.assertEqual(refused.exception.code, 'poster_required')
        with patch.object(type(self.env['ir.cron']), '_commit_progress'):
            self.env['account.move']._autopost_draft_entries()
        self.assertEqual((move.state, move.liwan_hold_reason), ('draft', 'poster_required'))

    def test_approved_draft_is_frozen_at_line_and_document_level_even_during_reparent(self):
        self.enable_review()
        move = self.approved('2025-02-01')
        copy = move.copy()
        self.assertFalse(copy.liwan_approval_request_id)
        line = move.invoice_line_ids[0]
        for operation in (move.unlink, move.button_cancel, line.unlink, lambda: line.write({'move_id': copy.id}),
                          lambda: copy.invoice_line_ids[0].write({'move_id': move.id}),
                          lambda: move.write({'invoice_line_ids': [Command.update(line.id, {'price_unit': 1})]}),
                          lambda: self.env['account.move.line'].create({'move_id': move.id, 'name': 'Late addition'})):
            with self.assertRaises(PostingRefused) as caught, self.env.cr.savepoint():
                operation()
            self.assertEqual(caught.exception.code, 'approval_frozen')
        for values in ({'state': 'posted'}, {'liwan_approval_request_id': move.liwan_approval_request_id.id},
                       {'liwan_control_revision': 99}, {'origin_payment_id': 99999}):
            with self.assertRaises(AccessError), self.env.cr.savepoint():
                copy.write(values)

    def test_threshold_strict_and_submission_must_follow_the_latest_line_change(self):
        self.enable_review(approval='above_threshold', threshold=1150)
        draft = self.create_invoice()
        self.assertFalse(draft['approval']['required'])
        move = self.env['account.move'].browse(draft['id'])
        move.invoice_line_ids[0].price_unit = 1000.01
        path = f'{INVOICES}/{move.id}'
        result = self.api('GET', path).json()
        self.assertTrue(result['approval']['required'])
        self.assertRefused(self.api('POST', f'{path}/approval/submit', json={
            'document_revision': draft['approval']['document_revision'],
        }), 409, 'conflict')
        self.assertRefused(self.api('POST', f'{path}/post', json={}), 422, 'approval_required')

    def test_threshold_uses_company_currency_and_a_missing_rate_cannot_reduce_review(self):
        self.enable_review(approval='above_threshold', threshold=1500)
        usd = self.env.ref('base.USD')
        usd.active = True
        rate = self.env['res.currency.rate'].with_company(self.company).create({
            'currency_id': usd.id, 'company_id': self.company.id, 'name': '2026-10-18', 'rate': 0.5,
        })
        draft = self.create_invoice(self.invoice_body(currency='USD'))
        self.assertTrue(draft['approval']['required'])
        path = f"{INVOICES}/{draft['id']}"
        self.assertRefused(self.api('POST', f'{path}/post', json={}), 422, 'approval_required')
        rate.unlink()
        self.configure(policy={'customer_invoice': {'threshold': 5000}})
        self.assertRefused(self.api('POST', f'{path}/post', json={}), 422, 'missing_exchange_rate')

    def test_failed_post_restores_draft_date_and_audit_then_allows_one_retry(self):
        self.enable_review(invoice_date_on_post='set_at_post')
        move = self.approved('2025-02-01')
        old_date = move.invoice_date
        event = self.env['liwan.finance.audit.event']
        with patch.object(type(event), '_liwan_log', side_effect=UserError('forced post failure')), self.assertRaises(UserError):
            move.action_post()
        self.assertEqual((move.state, move.invoice_date), ('draft', old_date))
        move.action_post()
        self.assertEqual(event.search_count([('res_id', '=', move.id), ('action', '=', 'approval_consumed')]), 1)
