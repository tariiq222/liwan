# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import date, timedelta
from unittest.mock import patch

from dateutil.relativedelta import relativedelta

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import MANAGER_LOGIN, MANAGER_PASSWORD
from .oca_common import LiwanFinanceOcaCase
from .write_common import INVOICES, PASSWORD
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_core.models.protected_write import marked
from odoo.addons.liwan_finance.models.posting_gate import PostingRefused
from odoo.addons.liwan_finance.models.recurring_schedule import _RECURRING, _SCHEDULE

SETTINGS = '/api/v1/finance/settings'


class RecurringCase(LiwanFinanceOcaCase):
    def configure(self, **changes):
        revision = self.api('GET', SETTINGS).json()['revision']
        response = self.api('PATCH', SETTINGS, json={'revision': revision, **changes})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def setUp(self):
        super().setUp()
        self.configure(modules={'recurring': True})
        self.today = fields.Date.context_today(self.company.with_context(tz='Asia/Riyadh'))

    def draft_entry(self, day=None, **vals):
        return self.env['account.move'].with_company(self.company).create({
            'move_type': 'entry', 'date': day or self.today, 'journal_id': self._journal(self.company, 'general').id,
            'line_ids': [Command.create({'account_id': self.account(code).id, side: 10, 'name': 'Rent'})
                         for code, side in [('101001', 'debit'), ('500001', 'credit')]], **vals,
        })

    def run_cron(self):
        with patch.object(type(self.env['ir.cron']), '_commit_progress'), patch.object(self.env.cr, 'rollback'):
            self.env['account.move'].with_context(tz='Asia/Riyadh')._autopost_draft_entries()

    def copies(self, origin):
        return self.env['account.move'].search([('auto_post_origin_id', '=', origin.id), ('id', '!=', origin.id)], order='id')


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceRecurringCron(RecurringCase):
    def test_locked_held_once_preserves_next_draft_and_bell(self):
        day = self.today - timedelta(days=1)
        entry = self.draft_entry(day)
        end = day + relativedelta(months=3)
        entry.with_user(self.manager).write({'auto_post': 'monthly', 'auto_post_until': end})
        self.force_lock(str(day))
        self.run_cron()
        self.run_cron()
        self.assertEqual((entry.state, entry.auto_post, entry.liwan_hold_reason), ('draft', 'no', 'period_locked'))
        copy = self.copies(entry).ensure_one()
        self.assertEqual((copy.date, copy.auto_post, copy.auto_post_until, copy.liwan_recurring_author_id),
                         (day + relativedelta(months=1), 'monthly', end, self.manager))
        key = f'finance.recurring_held:{entry.id}:{self.manager.partner_id.id}'
        self.assertEqual(self.env['mail.message'].search_count([('liwan_notification_key', '=', key)]), 1)
        items = self.api('GET', '/api/v1/notifications').json()['items']
        self.assertEqual([row['move_id'] for row in items if row['kind'] == 'finance.recurring_held'], [entry.id])
        self.company.fiscalyear_lock_date = False
        entry.action_post()
        self.assertFalse(entry.liwan_hold_reason)
        self.assertEqual(self.copies(entry), copy)

    def test_first_open_preserves_original_day_and_one_period_per_run(self):
        self.configure(recurring_on_lock='next_open_day')
        day = date(self.today.year - 1, 1, 31)
        move = self.draft_entry(day, auto_post='monthly')
        self.force_lock(str(day))
        self.run_cron()
        self.assertEqual(move.state, 'posted')
        self.assertGreater(move.date, day)
        self.assertEqual(self.copies(move).mapped('date'), [day + relativedelta(months=1)])
        self.run_cron()
        self.assertEqual(self.copies(move).mapped('date'), [day + relativedelta(months=n) for n in (1, 2)])

    def test_set_at_post_preserves_recurring_invoice_calendar(self):
        self.configure(policy={'customer_invoice': {'invoice_date_on_post': 'set_at_post'}})
        day = date(self.today.year - 1, 1, 31)
        draft = self.create_invoice(self.invoice_body(invoice_date=str(day)))
        move = self.env['account.move'].browse(draft['id'])
        move.with_user(self.manager).auto_post = 'monthly'
        self.run_cron()
        self.assertEqual((move.state, move.invoice_date, move.liwan_recurring_anchor_date), ('posted', self.today, day))
        self.assertTrue(move.l10n_sa_confirmation_datetime)
        self.assertEqual(self.copies(move).invoice_date, day + relativedelta(months=1))
        self.run_cron()
        self.assertEqual(self.copies(move)[-1].invoice_date, day + relativedelta(months=2))

    def test_untaxed_bills_follow_bill_lock_setting_only(self):
        day = self.today - timedelta(days=3)
        bills = []
        for _ in range(2):
            draft = self.create_invoice(self.bill_body(invoice_date=str(day), lines=[{
                'name': 'Untaxed', 'quantity': 1, 'price_unit': 35, 'tax_ids': [],
            }]))
            bills.append(self.env['account.move'].browse(draft['id']))
        first, second = bills
        first.with_user(self.manager).auto_post = 'monthly'
        self.force_lock(str(day))
        self.run_cron()
        self.assertEqual((first.state, first.invoice_date), ('posted', day))
        self.assertGreater(first.date, day)
        self.assertEqual(self.copies(first).invoice_date, day + relativedelta(months=1))
        self.configure(locked_bill_date='refuse', recurring_on_lock='next_open_day')
        second.with_user(self.manager).auto_post = 'monthly'
        self.run_cron()
        self.assertEqual((second.state, second.liwan_hold_reason), ('draft', 'period_locked'))

    def test_frozen_pending_and_approved_occurrences(self):
        self.user_with('r1_checker', ['finance.approvals.review', 'finance.invoices.read'])
        revision = self.configure(modules={'approvals': True})['revision']
        response = self.api('POST', '/api/v1/finance/approval-processes/customer_invoice/default', json={'revision': revision})
        self.assertEqual(response.status_code, 201, response.text)
        self.configure(policy={'customer_invoice': {'approval': 'always', 'segregation': 'off'}})
        pending, accepted, stopped = moves = [self.env['account.move'].browse(self.create_invoice(
            self.invoice_body(invoice_date=str(self.today)),
        )['id']) for _ in range(3)]
        for move in moves:
            path = f'{INVOICES}/{move.id}'
            scheduled = self.api('PUT', f'{path}/schedule', json={'auto_post': 'monthly', 'until': None}).json()
            approval = self.api('POST', f'{path}/approval/submit', json={
                'document_revision': scheduled['approval']['document_revision'],
            }).json()['approval']
            if move == accepted:
                self.authenticate('r1_checker', PASSWORD)
                result = self.api('POST', f'{path}/approval/approve', json={key: approval[key] for key in ('request_id', 'revision')})
                self.assertEqual(result.status_code, 200, result.text)
                self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
            self.assertRefused(self.api('PUT', f'{path}/schedule', json={'auto_post': 'monthly', 'until': None}), 422, 'approval_frozen')
        with patch.object(type(stopped), 'try_lock_for_update', autospec=True,
                          side_effect=lambda doc: doc.browse() if doc == stopped else doc):
            self.run_cron()
        self.assertEqual((pending.liwan_hold_reason, pending.auto_post_origin_id), ('approval_required', pending))
        self.assertFalse(self.copies(pending).liwan_approval_request_id)
        self.assertEqual(accepted.state, 'posted')
        self.assertEqual(stopped.auto_post, 'monthly')
        self.configure(modules={'recurring': False})
        self.assertEqual((stopped.auto_post, stopped.liwan_approval_request_id.state), ('no', 'pending'))
        for move, guard in ((stopped, _SCHEDULE), (pending, _RECURRING)):
            with marked(self.env, {guard: move.ids}), self.assertRaises(PostingRefused):
                move.write({'ref': 'cannot edit'})

    def test_copy_creator_and_scheduler_but_not_last_poster_are_segregated(self):
        self.configure(modules={'approvals': True}, policy={'entry': {'segregation': 'creator_cannot_post'}})
        caps = ['finance.entries.read', 'finance.entries.manage', 'finance.entries.post']
        scheduler = self.user_with('r1_scheduler', caps)
        poster = self.user_with('r1_poster', caps)
        draft = self.draft_entry(self.today - relativedelta(months=2))
        origin = draft.with_user(self.manager).copy({'date': draft.date})
        origin.with_user(scheduler).auto_post = 'monthly'
        origin.with_user(poster).action_post()
        copy = self.copies(origin)
        self.assertEqual(copy.create_uid, poster)
        copy.with_user(poster).auto_post = 'quarterly'
        self.assertEqual(copy.liwan_recurring_author_id, scheduler)
        self.run_cron()
        self.assertEqual(copy.liwan_hold_reason, 'poster_required')
        for user in (self.manager, scheduler):
            with self.assertRaises(LiwanAccessRule):
                copy.with_user(user).action_post()
        copy.with_user(poster).action_post()
        self.assertEqual(copy.state, 'posted')

    def test_feature_lapse_and_ce_single_record_recovery(self):
        move = self.draft_entry(auto_post='monthly')
        with patch.object(type(self.env['liwan.entitlement.service']), '_liwan_feature_write', return_value=False):
            self.run_cron()
        self.assertEqual(move.liwan_hold_reason, 'feature_not_included')
        failure = self.draft_entry(auto_post='monthly')
        with patch.object(type(failure), '_liwan_require_postable', side_effect=UserError('Archival refusal')):
            self.run_cron()
        self.assertEqual((failure.auto_post, failure.liwan_hold_reason), ('no', 'posting_failed'))
        self.assertEqual(self.copies(failure).auto_post, 'monthly')
        event = self.env['liwan.finance.audit.event'].search([('res_id', '=', failure.id), ('action', '=', 'recurring_held')])
        self.assertIn('Archival refusal', event.outcome)

    def test_lost_capability_holds_and_hides_bell_without_matching_read(self):
        author = self.user_with('r1_demoted', ['finance.entries.read', 'finance.entries.manage', 'finance.entries.post'])
        move = self.draft_entry()
        move.with_user(author).auto_post = 'at_date'
        self.env['liwan.access.service']._liwan_replace_assignments(author, [])
        self.run_cron()
        self.assertEqual(move.liwan_hold_reason, 'author_unauthorized')
        self.authenticate('r1_demoted', PASSWORD)
        rows = self.api('GET', '/api/v1/notifications').json()['items']
        self.assertFalse([row for row in rows if row['kind'] == 'finance.recurring_held'])

    def test_locked_sale_and_zatca_onboarding_never_redate(self):
        self.configure(recurring_on_lock='next_open_day', policy={'customer_invoice': {'invoice_date_on_post': 'set_at_post'}})
        day = self.today - timedelta(days=2)
        sale = self.env['account.move'].browse(self.create_invoice(self.invoice_body(invoice_date=str(day)))['id'])
        today = self.env['account.move'].browse(self.create_invoice(self.invoice_body(invoice_date=str(self.today)))['id'])
        (sale | today).with_user(self.manager).auto_post = 'monthly'
        self.force_lock(str(day))
        with patch.object(type(sale), '_liwan_sends_zatca', return_value=True), patch.object(
                type(sale.journal_id), '_l10n_sa_ready_to_submit_einvoices', return_value=False):
            self.run_cron()
        self.assertEqual((sale.invoice_date, sale.liwan_hold_reason), (day, 'period_locked'))
        self.assertEqual(today.liwan_hold_reason, 'zatca_not_onboarded')

    def test_live_author_and_mixed_batch(self):
        author = self.user_with('r1poster', ['finance.entries.read', 'finance.entries.manage', 'finance.entries.post'])
        entry = self.draft_entry()
        entry.with_user(author).auto_post = 'monthly'
        ready = self.draft_entry(auto_post='at_date') | self.draft_entry(auto_post='yearly')
        author.active = False
        self.run_cron()
        self.assertEqual(entry.liwan_hold_reason, 'author_unauthorized')
        self.assertEqual(self.copies(entry).liwan_recurring_author_id, author)
        self.assertEqual(ready.mapped('state'), ['posted', 'posted'])

    def test_taxed_bill_and_past_sale_do_not_post_unattended(self):
        day = str(self.today - timedelta(days=1))
        for body, reason in [(self.bill_body(invoice_date=day), 'supplier_invoice_required'),
                             (self.invoice_body(invoice_date=day), 'invoice_date_past')]:
            draft = self.create_invoice(body)
            move = self.env['account.move'].browse(draft['id'])
            move.with_user(self.manager).auto_post = 'monthly'
            self.run_cron()
            self.assertEqual((move.state, move.liwan_hold_reason), ('draft', reason))
            self.assertEqual(self.copies(move).auto_post, 'monthly')
