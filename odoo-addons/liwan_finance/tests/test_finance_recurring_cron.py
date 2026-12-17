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
from odoo.addons.liwan_finance.models import approval_control
from odoo.addons.liwan_finance.models.approval_control import unknown_creator
from odoo.addons.liwan_finance.models.fiscal_position import (
    SA_TAX_RCP_15,
    resolve_template_record,
)
from odoo.addons.liwan_finance.models.posting_gate import (
    PostingKind,
    PostingRefused,
    accounting_date,
)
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
        events = self.env['liwan.finance.audit.event'].search([('res_id', '=', move.id)], order='id')
        self.assertIn('recurring_redated', events.mapped('action'))
        redated = events.filtered(lambda row: row.action == 'recurring_redated')[:1]
        self.assertEqual(redated.outcome, f'{day}>{move.date}')
        self.assertIn('scheduled_posted', events.mapped('action'))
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
        pending_rev = pending.liwan_control_revision
        with patch.object(type(stopped), 'try_lock_for_update', autospec=True,
                          side_effect=lambda doc: doc.browse() if doc == stopped else doc):
            self.run_cron()
        self.assertEqual((pending.liwan_hold_reason, pending.auto_post_origin_id, pending.liwan_recurring_anchor_date,
                          pending.liwan_control_revision), ('approval_required', pending, self.today, pending_rev))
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

    def test_creator_cannot_use_cron_to_post_own_entry_under_creator_cannot_post(self):
        self.configure(modules={'approvals': True}, policy={'entry': {'segregation': 'creator_cannot_post'}})
        caps = ['finance.entries.read', 'finance.entries.manage', 'finance.entries.post']
        creator = self.user_with('r1_creator', caps)
        self.user_with('r1_other_poster', caps)
        self.authenticate('r1_creator', PASSWORD)
        created = self.api('POST', '/api/v1/finance/entries', json={
            'journal_id': self._journal(self.company, 'general').id, 'date': str(self.today), 'ref': 'OWN-1',
            'lines': [
                {'account_id': self.account('101001').id, 'name': 'Rent', 'debit': 50},
                {'account_id': self.account('500001').id, 'name': 'Rent', 'credit': 50},
            ],
        })
        self.assertEqual(created.status_code, 201, created.text)
        entry_id = created.json()['id']
        self.assertEqual(self.api('PUT', f'/api/v1/finance/entries/{entry_id}/schedule',
                                  json={'auto_post': 'monthly', 'until': None}).status_code, 200)
        entry = self.env['account.move'].browse(entry_id)
        self.assertEqual((entry.create_uid, entry.liwan_recurring_author_id), (creator, creator))
        self.run_cron()
        self.assertEqual((entry.state, entry.auto_post, entry.liwan_hold_reason), ('draft', 'no', 'poster_required'))
        copy = self.copies(entry).ensure_one()
        self.assertRefused(self.api('POST', f'/api/v1/finance/entries/{entry_id}/post', json={}), 403, 'segregation_violation')
        self.authenticate('r1_other_poster', PASSWORD)
        posted = self.api('POST', f'/api/v1/finance/entries/{entry_id}/post', json={})
        self.assertEqual(posted.status_code, 200, posted.text)
        self.assertEqual(posted.json()['state'], 'posted')
        self.assertIsNone(posted.json()['schedule']['held'])
        self.assertEqual(self.copies(entry), copy)

    def test_frozen_future_drafts_pending_and_approved_are_never_mutated(self):
        self.user_with('r1_future_checker', ['finance.approvals.review', 'finance.entries.read'])
        revision = self.configure(modules={'approvals': True})['revision']
        self.assertEqual(self.api('POST', '/api/v1/finance/approval-processes/entry/default', json={'revision': revision}).status_code, 201)
        self.configure(policy={'entry': {'approval': 'always', 'segregation': 'off'}})
        future = self.today + timedelta(days=30)
        pending = self.draft_entry(future)
        approved = self.draft_entry(future)
        for move in (pending, approved):
            path = f'/api/v1/finance/entries/{move.id}'
            detail = self.api('GET', path).json()
            submitted = self.api('POST', f'{path}/approval/submit', json={
                'document_revision': detail['approval']['document_revision'],
            })
            self.assertEqual(submitted.status_code, 201, submitted.text)
            if move == approved:
                approval = submitted.json()['approval']
                self.authenticate('r1_future_checker', PASSWORD)
                self.assertEqual(self.api('POST', f'{path}/approval/approve', json={
                    'request_id': approval['request_id'], 'revision': approval['revision'],
                }).status_code, 200)
                self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        for move in (pending, approved):
            before = (move.state, move.auto_post, move.liwan_control_revision, move.liwan_approval_request_id.id, move.date)
            with self.assertRaises(PostingRefused) as raised, self.env.cr.savepoint():
                move._post(soft=True)
            self.assertEqual(raised.exception.code, 'approval_frozen')
            self.assertRefused(self.api('PUT', f'/api/v1/finance/entries/{move.id}/schedule',
                                        json={'auto_post': 'monthly', 'until': None}), 422, 'approval_frozen')
            self.assertEqual((move.state, move.auto_post, move.liwan_control_revision, move.liwan_approval_request_id.id, move.date), before)

    def test_policy_less_posting_kind_posts_unattended_despite_approvals_and_disabled_recurring(self):
        self.user_with('r1_fx_checker', ['finance.approvals.review', 'finance.entries.read'])
        revision = self.configure(modules={'approvals': True, 'recurring': False})['revision']
        self.assertEqual(self.api('POST', '/api/v1/finance/approval-processes/entry/default', json={'revision': revision}).status_code, 201)
        self.configure(policy={'entry': {'approval': 'always', 'segregation': 'creator_cannot_post'}})
        move_type = type(self.env['account.move'])
        original_kinds = move_type._liwan_posting_kinds
        original_kind = move_type._liwan_posting_kind
        fx_kind = PostingKind('fx_revaluation')

        def patched_kinds(model):
            return {**original_kinds(model), 'fx_revaluation': fx_kind}

        def patched_kind(record):
            if record.ref == 'FX-REV-TEST':
                return fx_kind
            return original_kind(record)

        with patch.object(move_type, '_liwan_posting_kinds', patched_kinds), patch.object(move_type, '_liwan_posting_kind', patched_kind):
            entry = self.draft_entry(self.today, ref='FX-REV-TEST', auto_post='at_date')
            self.run_cron()
        self.assertEqual((entry.state, entry.liwan_hold_reason), ('posted', False))
        events = self.env['liwan.finance.audit.event'].search([('res_id', '=', entry.id), ('action', '=', 'scheduled_posted')])
        self.assertEqual(len(events), 1)
        self.assertEqual(events.outcome, f'author:{entry.liwan_recurring_author_id.id}')

    def test_bound_entry_and_future_first_open_day_are_held_not_redated_and_held_stays_held(self):
        self.user_with('r1_lock_checker', ['finance.approvals.review', 'finance.entries.read'])
        revision = self.configure(modules={'approvals': True})['revision']
        self.assertEqual(self.api('POST', '/api/v1/finance/approval-processes/entry/default', json={'revision': revision}).status_code, 201)
        self.configure(policy={'entry': {'approval': 'always', 'segregation': 'off'}})
        past = date(self.today.year - 1, 3, 15)
        bound = self.draft_entry(past)
        bound.with_user(self.manager).auto_post = 'monthly'
        path = f'/api/v1/finance/entries/{bound.id}'
        detail = self.api('GET', path).json()
        approval = self.api('POST', f'{path}/approval/submit', json={
            'document_revision': detail['approval']['document_revision'],
        }).json()['approval']
        self.authenticate('r1_lock_checker', PASSWORD)
        self.assertEqual(self.api('POST', f'{path}/approval/approve', json={
            'request_id': approval['request_id'], 'revision': approval['revision'],
        }).status_code, 200)
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        self.configure(recurring_on_lock='next_open_day')
        self.force_lock(str(past))
        self.run_cron()
        self.assertEqual((bound.state, bound.date, bound.liwan_hold_reason), ('draft', past, 'period_locked'))
        # When the lock covers today, CE's next open day is in the future: hold cleanly as period_locked, not posting_failed.
        self.configure(modules={'approvals': False}, recurring_on_lock='next_open_day')
        today_locked = self.draft_entry(self.today, auto_post='monthly')
        self.force_lock(str(self.today))
        self.run_cron()
        self.assertEqual((today_locked.state, today_locked.date, today_locked.liwan_hold_reason), ('draft', self.today, 'period_locked'))
        # Switching refuse_notify -> next_open_day never retroactively re-dates an already-held draft.
        self.company.fiscalyear_lock_date = False
        self.configure(recurring_on_lock='refuse_notify')
        held = self.draft_entry(past, auto_post='at_date')
        self.force_lock(str(past))
        self.run_cron()
        self.assertEqual((held.state, held.auto_post, held.liwan_hold_reason), ('draft', 'no', 'period_locked'))
        self.configure(recurring_on_lock='next_open_day')
        self.run_cron()
        self.assertEqual((held.state, held.date, held.liwan_hold_reason), ('draft', past, 'period_locked'))

    def test_recurring_on_lock_is_read_per_move_company_and_at_date_works_with_section_off(self):
        branch = self.env['res.company'].create({'name': 'Recurring Lock Branch', 'parent_id': self.company.id})
        settings = self.env['liwan.finance.settings']
        settings._liwan_ensure(self.company).write({'recurring_on_lock': 'next_open_day', 'module_recurring': True})
        settings._liwan_ensure(branch).write({'recurring_on_lock': 'refuse_notify', 'module_recurring': True})
        past = date(self.today.year - 1, 4, 15)
        parent_entry = self.draft_entry(past, auto_post='monthly')
        branch_entry = self.env['account.move'].with_company(branch).create({
            'move_type': 'entry', 'date': past, 'journal_id': self._journal(branch, 'general').id, 'auto_post': 'monthly',
            'line_ids': [Command.create({'account_id': self.account(code).id, side: 10, 'name': 'Branch rent'})
                         for code, side in [('101001', 'debit'), ('500001', 'credit')]],
        })
        self.force_lock(str(past), company=self.company)
        self.run_cron()
        self.assertEqual(parent_entry.state, 'posted')
        self.assertGreater(parent_entry.date, past)
        self.assertEqual((branch_entry.state, branch_entry.date, branch_entry.liwan_hold_reason), ('draft', past, 'period_locked'))
        # at_date still posts unattended when modules.recurring is off.
        self.company.fiscalyear_lock_date = False
        self.configure(modules={'recurring': False})
        once = self.draft_entry(self.today, auto_post='at_date')
        self.run_cron()
        self.assertEqual((once.state, once.liwan_hold_reason), ('posted', False))

    def test_human_approval_posts_held_occurrence_and_busy_policy_lock_skips_cleanly(self):
        self.user_with('r1_approver', ['finance.approvals.review', 'finance.entries.read'])
        revision = self.configure(modules={'approvals': True})['revision']
        self.assertEqual(self.api('POST', '/api/v1/finance/approval-processes/entry/default', json={'revision': revision}).status_code, 201)
        self.configure(policy={'entry': {'approval': 'always', 'segregation': 'off'}})
        entry = self.draft_entry(self.today)
        entry.with_user(self.manager).auto_post = 'monthly'
        # Busy policy lock skips the move without holding or breaking its schedule.
        busy = LiwanAccessRule('conflict', 'busy', status=409)
        with patch('odoo.addons.liwan_finance.models.approval_control.lock_policies', side_effect=busy):
            self.run_cron()
        self.assertEqual((entry.state, entry.auto_post, entry.liwan_hold_reason), ('draft', 'monthly', False))
        self.assertFalse(self.copies(entry))
        # Normal cron run holds for approval and continues the series.
        self.run_cron()
        self.assertEqual((entry.state, entry.auto_post, entry.liwan_hold_reason), ('draft', 'no', 'approval_required'))
        copy = self.copies(entry).ensure_one()
        path = f'/api/v1/finance/entries/{entry.id}'
        detail = self.api('GET', path).json()
        approval = self.api('POST', f'{path}/approval/submit', json={
            'document_revision': detail['approval']['document_revision'],
        }).json()['approval']
        self.authenticate('r1_approver', PASSWORD)
        self.assertEqual(self.api('POST', f'{path}/approval/approve', json={
            'request_id': approval['request_id'], 'revision': approval['revision'],
        }).status_code, 200)
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        posted = self.api('POST', f'{path}/post', json={})
        self.assertEqual(posted.status_code, 200, posted.text)
        self.assertEqual(posted.json()['state'], 'posted')
        self.assertIsNone(posted.json()['schedule']['held'])
        self.assertEqual(self.copies(entry), copy)

    def test_origin_unlink_refused_and_orphaned_copy_fails_closed_for_segregation(self):
        revision = self.configure(modules={'approvals': True})['revision']
        self.assertEqual(self.api('POST', '/api/v1/finance/approval-processes/entry/default', json={'revision': revision}).status_code, 201)
        self.configure(policy={'entry': {'segregation': 'creator_cannot_post'}})
        caps = ['finance.entries.read', 'finance.entries.manage', 'finance.entries.post', 'finance.approvals.review']
        user_a = self.user_with('r1_seg_origin_a', caps)
        user_b = self.user_with('r1_seg_origin_b', caps)
        self.authenticate(user_a.login, PASSWORD)
        created = self.api('POST', '/api/v1/finance/entries', json={
            'journal_id': self._journal(self.company, 'general').id, 'date': str(self.today), 'ref': 'SEG-ORIG',
            'lines': [
                {'account_id': self.account('101001').id, 'name': 'Rent', 'debit': 40},
                {'account_id': self.account('500001').id, 'name': 'Rent', 'credit': 40},
            ],
        })
        self.assertEqual(created.status_code, 201, created.text)
        m1 = self.env['account.move'].browse(created.json()['id'])
        self.assertEqual(self.api('PUT', f'/api/v1/finance/entries/{m1.id}/schedule',
                                  json={'auto_post': 'monthly', 'until': None}).status_code, 200)
        self.run_cron()
        self.assertEqual((m1.state, m1.liwan_hold_reason), ('draft', 'poster_required'))
        m2 = self.copies(m1).ensure_one()
        self.assertEqual((m2.create_uid, m2.auto_post_origin_id, m2.liwan_recurring_author_id),
                         (self.env.ref('base.user_root'), m1, user_a))
        # Origin with recurring copies hides delete in action projection and refuses API + ORM unlink.
        detail_m1 = self.api('GET', f'/api/v1/finance/entries/{m1.id}').json()
        self.assertNotIn('delete', detail_m1['allowed_actions'])
        self.assertNotIn('delete', [item['action'] for item in detail_m1['blocked_actions']])
        self.assertRefused(self.api('DELETE', f'/api/v1/finance/entries/{m1.id}'), 422, 'has_recurring_copies')
        with self.assertRaises(PostingRefused) as refused, self.env.cr.savepoint():
            m1.with_user(user_a).unlink()
        self.assertEqual(refused.exception.code, 'has_recurring_copies')
        self.assertTrue(m1.exists())
        # Same unlink protection applies to held periodic draft bills/invoices.
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        bill_draft = self.create_invoice(self.bill_body(invoice_date=str(self.today)))
        self.assertEqual(self.api('PUT', f"{INVOICES}/{bill_draft['id']}/schedule",
                                  json={'auto_post': 'monthly', 'until': None}).status_code, 200)
        self.run_cron()
        bill_detail = self.api('GET', f"{INVOICES}/{bill_draft['id']}").json()
        self.assertNotIn('delete', bill_detail['allowed_actions'])
        self.assertRefused(self.api('DELETE', f"{INVOICES}/{bill_draft['id']}"), 422, 'has_recurring_copies')
        # Even if auto_post_origin_id were ever cleared on a superuser-created copy, segregation fails closed.
        self.env.cr.execute('UPDATE account_move SET auto_post_origin_id = NULL WHERE id = %s', (m2.id,))
        self.env.invalidate_all()
        self.assertFalse(m2.auto_post_origin_id)
        self.assertEqual((m2.create_uid, m2.liwan_recurring_author_id), (self.env.ref('base.user_root'), user_a))
        for login in (user_a.login, user_b.login):
            self.authenticate(login, PASSWORD)
            self.assertRefused(self.api('POST', f'/api/v1/finance/entries/{m2.id}/post', json={}), 403, 'segregation_violation')
        # Under create_approve_post, User A is also blocked from approving the orphaned copy.
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        self.configure(policy={'entry': {'approval': 'always', 'segregation': 'create_approve_post'}})
        self.authenticate(user_b.login, PASSWORD)
        m2_detail = self.api('GET', f'/api/v1/finance/entries/{m2.id}').json()
        submitted = self.api('POST', f'/api/v1/finance/entries/{m2.id}/approval/submit', json={
            'document_revision': m2_detail['approval']['document_revision'],
        })
        self.assertEqual(submitted.status_code, 201, submitted.text)
        approval = submitted.json()['approval']
        for login in (user_a.login, MANAGER_LOGIN):
            self.authenticate(login, PASSWORD if login == user_a.login else MANAGER_PASSWORD)
            self.assertRefused(self.api('POST', f'/api/v1/finance/entries/{m2.id}/approval/approve', json={
                'request_id': approval['request_id'], 'revision': approval['revision'],
            }), 403, 'segregation_violation')

    def test_untaxed_bill_holds_when_first_open_day_is_future_or_bill_is_approved(self):
        # (a) Lock covers today so first_open_period resolves to tomorrow (> today): hold period_locked cleanly.
        today_bill = self.env['account.move'].browse(self.create_invoice(self.bill_body(
            invoice_date=str(self.today),
            lines=[{'name': 'Untaxed', 'quantity': 1, 'price_unit': 50, 'tax_ids': []}],
        ))['id'])
        today_bill.with_user(self.manager).auto_post = 'monthly'
        self.force_lock(str(self.today))
        self.run_cron()
        self.assertEqual((today_bill.state, today_bill.date, today_bill.auto_post, today_bill.liwan_hold_reason),
                         ('draft', self.today, 'no', 'period_locked'))
        # (b) Approved untaxed bill whose period is locked after approval must hold period_locked, never redate.
        self.company.fiscalyear_lock_date = False
        self.user_with('r1_bill_lock_checker', ['finance.approvals.review', 'finance.invoices.read'])
        revision = self.configure(modules={'approvals': True})['revision']
        self.assertEqual(self.api('POST', '/api/v1/finance/approval-processes/vendor_bill/default',
                                  json={'revision': revision}).status_code, 201)
        self.configure(policy={'vendor_bill': {'approval': 'always', 'segregation': 'off'}},
                       locked_bill_date='first_open_period')
        past = date(self.today.year - 1, 3, 15)
        approved_bill = self.env['account.move'].browse(self.create_invoice(self.bill_body(
            invoice_date=str(past),
            lines=[{'name': 'Untaxed approved', 'quantity': 1, 'price_unit': 75, 'tax_ids': []}],
        ))['id'])
        approved_date = approved_bill.date
        path = f'{INVOICES}/{approved_bill.id}'
        scheduled = self.api('PUT', f'{path}/schedule', json={'auto_post': 'monthly', 'until': None})
        self.assertEqual(scheduled.status_code, 200, scheduled.text)
        approval = self.api('POST', f'{path}/approval/submit', json={
            'document_revision': scheduled.json()['approval']['document_revision'],
        }).json()['approval']
        self.authenticate('r1_bill_lock_checker', PASSWORD)
        self.assertEqual(self.api('POST', f'{path}/approval/approve', json={
            'request_id': approval['request_id'], 'revision': approval['revision'],
        }).status_code, 200)
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        self.force_lock(str(approved_date))
        self.run_cron()
        self.assertEqual((approved_bill.state, approved_bill.date, approved_bill.auto_post, approved_bill.liwan_hold_reason),
                         ('draft', approved_date, 'no', 'period_locked'))
        self.assertEqual(approved_bill.liwan_approval_request_id.state, 'done')

    def test_held_month_end_origin_keeps_anchor_after_manual_post_on_later_day(self):
        jan31 = date(self.today.year - 1, 1, 31)
        feb_end = jan31 + relativedelta(months=1)
        mar31 = date(jan31.year, 3, 31)
        feb5 = date(jan31.year, 2, 5)
        origin = self.draft_entry(jan31)
        origin.with_user(self.manager).auto_post = 'monthly'
        self.force_lock(str(jan31))
        self.run_cron()
        self.assertEqual((origin.state, origin.auto_post, origin.liwan_hold_reason, origin.liwan_recurring_anchor_date),
                         ('draft', 'no', 'period_locked', jan31))
        feb_copy = self.copies(origin).ensure_one()
        self.assertEqual(feb_copy.date, feb_end)
        self.company.fiscalyear_lock_date = False
        origin.write({'date': feb5})
        origin.action_post()
        self.assertEqual((origin.state, origin.date, origin.liwan_recurring_anchor_date), ('posted', feb5, jan31))
        self.run_cron()
        self.assertEqual(feb_copy.state, 'posted')
        copies = self.copies(origin)
        self.assertEqual(copies.mapped('date'), [feb_end, mar31])

    def test_approved_untaxed_bill_with_past_date_posts_cleanly_when_no_period_locked(self):
        self.company.fiscalyear_lock_date = False
        self.user_with('r1_open_bill_checker', ['finance.approvals.review', 'finance.invoices.read'])
        revision = self.configure(modules={'approvals': True})['revision']
        self.assertEqual(self.api('POST', '/api/v1/finance/approval-processes/vendor_bill/default',
                                  json={'revision': revision}).status_code, 201)
        self.configure(policy={'vendor_bill': {'approval': 'always', 'segregation': 'off'}},
                       locked_bill_date='first_open_period')
        past = date(self.today.year - 1, 3, 15)
        bill = self.env['account.move'].browse(self.create_invoice(self.bill_body(
            invoice_date=str(past),
            lines=[{'name': 'Untaxed open period', 'quantity': 1, 'price_unit': 60, 'tax_ids': []}],
        ))['id'])
        bill.write({'date': past})
        self.assertEqual((bill.date, bill.invoice_date), (past, past))
        self.assertNotEqual(accounting_date(bill), bill.date)
        path = f'{INVOICES}/{bill.id}'
        scheduled = self.api('PUT', f'{path}/schedule', json={'auto_post': 'monthly', 'until': None})
        self.assertEqual(scheduled.status_code, 200, scheduled.text)
        approval = self.api('POST', f'{path}/approval/submit', json={
            'document_revision': scheduled.json()['approval']['document_revision'],
        }).json()['approval']
        self.authenticate('r1_open_bill_checker', PASSWORD)
        self.assertEqual(self.api('POST', f'{path}/approval/approve', json={
            'request_id': approval['request_id'], 'revision': approval['revision'],
        }).status_code, 200)
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        self.run_cron()
        self.assertEqual((bill.state, bill.date, bill.invoice_date, bill.liwan_hold_reason),
                         ('posted', past, past, False))
        self.assertEqual(self.copies(bill).invoice_date, past + relativedelta(months=1))

    def test_copy_from_superuser_created_or_scheduled_origin_blocked_by_unknown_creator(self):
        self.configure(modules={'approvals': True}, policy={'entry': {'segregation': 'creator_cannot_post'}})
        caps = ['finance.entries.read', 'finance.entries.manage', 'finance.entries.post']
        scheduler = self.user_with('r1_root_sched', caps)
        poster = self.user_with('r1_root_poster', caps)
        root = self.env.ref('base.user_root')
        # (a) Origin created by SUPERUSER_ID and scheduled by a human user.
        root_created = self.draft_entry(self.today)
        root_created.with_user(scheduler).auto_post = 'monthly'
        self.assertEqual((root_created.create_uid, root_created.liwan_recurring_author_id), (root, scheduler))
        # (b) Origin created by a human user and scheduled by SUPERUSER_ID.
        root_scheduled = self.draft_entry(self.today).with_user(self.manager).copy({'date': self.today})
        root_scheduled.with_user(root).auto_post = 'monthly'
        self.assertEqual((root_scheduled.create_uid, root_scheduled.liwan_recurring_author_id), (self.manager, root))
        self.assertTrue(unknown_creator(root_scheduled))
        self.authenticate(poster.login, PASSWORD)
        self.assertRefused(self.api('POST', f'/api/v1/finance/entries/{root_scheduled.id}/post', json={}),
                           403, 'segregation_violation')
        self.run_cron()
        copy_from_root_creator = self.copies(root_created).ensure_one()
        copy_from_root_scheduler = self.copies(root_scheduled).ensure_one()
        self.assertEqual((copy_from_root_creator.auto_post_origin_id, copy_from_root_creator.liwan_recurring_author_id),
                         (root_created, scheduler))
        self.assertEqual((copy_from_root_scheduler.auto_post_origin_id, copy_from_root_scheduler.liwan_recurring_author_id),
                         (root_scheduled, root))
        for copy in (copy_from_root_creator, copy_from_root_scheduler):
            self.assertTrue(unknown_creator(copy))
            self.assertRefused(self.api('POST', f'/api/v1/finance/entries/{copy.id}/post', json={}),
                               403, 'segregation_violation')

    def entries_api(self, method, entry, action):
        return self.api(method, f'/api/v1/finance/entries/{entry.id}/{action}', json={})

    def submit(self, move, checker=None):
        """Submit ``move`` for approval and, given a checker login, approve it as that checker."""
        path = f'/api/v1/finance/entries/{move.id}'
        detail = self.api('GET', path).json()
        submitted = self.api('POST', f'{path}/approval/submit', json={'document_revision': detail['approval']['document_revision']})
        self.assertEqual(submitted.status_code, 201, submitted.text)
        if checker:
            approval = submitted.json()['approval']
            self.authenticate(checker, PASSWORD)
            approved = self.api('POST', f'{path}/approval/approve', json={
                'request_id': approval['request_id'], 'revision': approval['revision'],
            })
            self.assertEqual(approved.status_code, 200, approved.text)
            self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)

    def test_reset_of_held_occurrence_keeps_the_next_one_and_copies_nothing(self):
        day = self.today - timedelta(days=1)
        entry = self.draft_entry(day)
        entry.with_user(self.manager).auto_post = 'monthly'
        self.force_lock(str(day))
        self.run_cron()
        following = self.copies(entry).ensure_one()
        self.company.fiscalyear_lock_date = False
        entry.action_post()
        reset = self.entries_api('POST', entry, 'reset-to-draft')
        self.assertEqual(reset.status_code, 200, reset.text)
        self.assertEqual((entry.state, entry.auto_post), ('draft', 'no'))
        self.assertEqual(self.copies(entry), following)
        entry.action_post()
        self.assertEqual(self.copies(entry), following)

    def test_reset_of_redated_occurrence_stops_it_and_keeps_the_calendar(self):
        self.configure(recurring_on_lock='next_open_day')
        day = date(self.today.year - 1, 1, 31)
        move = self.draft_entry(day, auto_post='monthly')
        self.force_lock(str(day))
        self.run_cron()
        self.assertEqual(move.state, 'posted')
        following = self.copies(move).ensure_one()
        self.assertEqual(following.date, day + relativedelta(months=1))
        reset = self.entries_api('POST', move, 'reset-to-draft')
        self.assertEqual(reset.status_code, 200, reset.text)
        self.assertEqual((move.state, move.auto_post, move.liwan_recurring_anchor_date), ('draft', 'no', day))
        stopped = self.env['liwan.finance.audit.event'].search([('res_id', '=', move.id), ('action', '=', 'schedule_cleared')])
        self.assertEqual(stopped.outcome, 'reset_to_draft')
        move.action_post()
        self.assertEqual(self.copies(move), following)
        self.assertEqual(following.auto_post, 'monthly')

    def test_reset_keeps_a_next_occurrence_frozen_under_approval(self):
        self.user_with('r1_reset_checker', ['finance.approvals.review', 'finance.entries.read'])
        revision = self.configure(modules={'approvals': True})['revision']
        self.assertEqual(self.api('POST', '/api/v1/finance/approval-processes/entry/default', json={'revision': revision}).status_code, 201)
        self.configure(policy={'entry': {'approval': 'always', 'segregation': 'off'}})
        entry = self.draft_entry(self.today)
        entry.with_user(self.manager).auto_post = 'monthly'
        self.run_cron()
        self.assertEqual(entry.liwan_hold_reason, 'approval_required')
        following = self.copies(entry).ensure_one()
        self.submit(entry, 'r1_reset_checker')
        self.submit(following)
        request = following.liwan_approval_request_id
        self.assertEqual(self.entries_api('POST', entry, 'post').status_code, 200)
        reset = self.entries_api('POST', entry, 'reset-to-draft')
        self.assertEqual(reset.status_code, 200, reset.text)
        self.assertEqual((self.copies(entry), following.liwan_approval_request_id, following.state), (following, request, 'draft'))

    def test_reverse_charge_bill_is_held_for_the_supplier_invoice(self):
        reverse_charge = resolve_template_record(self.env, self.company, SA_TAX_RCP_15)
        self.assertTrue(reverse_charge)
        overseas = self.env['res.partner'].create({
            'name': 'Overseas SaaS', 'country_id': self.env.ref('base.uk').id, 'supplier_rank': 1, 'liwan_party': True,
        })
        bill = self.env['account.move'].with_company(self.company).create({
            'move_type': 'in_invoice', 'partner_id': overseas.id, 'invoice_date': self.today,
            'invoice_line_ids': [Command.create({
                'name': 'Cloud SaaS', 'quantity': 1, 'price_unit': 1000,
                'tax_ids': [Command.set(reverse_charge.ids)], 'liwan_purchase_nature': 'service',
            })],
        })
        self.assertTrue(bill.currency_id.is_zero(bill.amount_tax))
        bill.with_user(self.manager).auto_post = 'monthly'
        self.run_cron()
        self.assertEqual((bill.state, bill.liwan_hold_reason), ('draft', 'supplier_invoice_required'))
        self.assertEqual(self.copies(bill).auto_post, 'monthly')

    def test_foreign_occurrence_without_a_rate_on_its_date_is_held(self):
        eur = self.env.ref('base.EUR')
        eur.active = True
        rates = self.env['res.currency.rate']
        rates.search([('currency_id', '=', eur.id)]).unlink()
        rates.create({'currency_id': eur.id, 'company_id': self.company.root_id.id,
                      'name': self.today + timedelta(days=5), 'rate': 0.25})
        bill = self.env['account.move'].with_company(self.company).create({
            'move_type': 'in_invoice', 'partner_id': self.vendor.id, 'invoice_date': self.today, 'currency_id': eur.id,
            'invoice_line_ids': [Command.create({'name': 'Licence', 'quantity': 1, 'price_unit': 40, 'tax_ids': []})],
        })
        bill.with_user(self.manager).auto_post = 'at_date'
        self.run_cron()
        self.assertEqual((bill.state, bill.liwan_hold_reason), ('draft', 'missing_exchange_rate'))
        rates.create({'currency_id': eur.id, 'company_id': self.company.root_id.id, 'name': self.today, 'rate': 0.25})
        bill.with_user(self.manager).auto_post = 'at_date'
        self.run_cron()
        self.assertEqual((bill.state, bill.liwan_hold_reason), ('posted', False))

    def test_unscheduled_document_created_by_the_system_posts_for_another_user(self):
        self.configure(modules={'approvals': True}, policy={'entry': {'segregation': 'creator_cannot_post'}})
        poster = self.user_with('r1_system_doc_poster', ['finance.entries.read', 'finance.entries.manage', 'finance.entries.post'])
        entry = self.draft_entry(self.today)
        self.assertEqual(entry.create_uid, self.env.ref('base.user_root'))
        self.assertFalse(unknown_creator(entry))
        self.authenticate(poster.login, PASSWORD)
        posted = self.entries_api('POST', entry, 'post')
        self.assertEqual(posted.status_code, 200, posted.text)
        self.assertEqual(entry.state, 'posted')

    def test_busy_row_after_a_posting_failure_keeps_the_series_for_the_next_run(self):
        move = self.draft_entry(auto_post='monthly')
        busy = LiwanAccessRule('conflict', 'busy', status=409)
        with patch.object(type(move), '_liwan_require_postable', side_effect=UserError('Archival refusal')), \
                patch.object(type(move), '_liwan_hold_schedule', side_effect=busy):
            self.run_cron()
        self.assertEqual((move.state, move.auto_post, move.liwan_hold_reason), ('draft', 'monthly', False))
        self.assertFalse(self.copies(move))
        self.run_cron()
        self.assertEqual(move.state, 'posted')
        self.assertEqual(len(self.copies(move)), 1)

    def test_failure_to_continue_the_series_still_holds_visibly_and_keeps_the_calendar(self):
        day = date(self.today.year - 1, 1, 31)
        move = self.draft_entry(day)
        move.with_user(self.manager).auto_post = 'monthly'
        broken = RuntimeError('copy failed')
        with patch.object(type(move), '_liwan_require_postable', side_effect=UserError('Archival refusal')), \
                patch.object(type(move), '_copy_recurring_entries', side_effect=broken):
            self.run_cron()
        self.assertEqual((move.state, move.auto_post, move.liwan_hold_reason), ('draft', 'no', 'posting_failed'))
        self.assertEqual((move.auto_post_origin_id, move.liwan_recurring_anchor_date), (move, day))
        self.assertFalse(self.copies(move))
        event = self.env['liwan.finance.audit.event'].search([('res_id', '=', move.id), ('action', '=', 'recurring_held')])
        self.assertIn('Archival refusal', event.outcome)
        key = f'finance.recurring_held:{move.id}:{self.manager.partner_id.id}'
        self.assertEqual(self.env['mail.message'].search_count([('liwan_notification_key', '=', key)]), 1)
        # Corrected and rescheduled, it resumes on the series' own calendar day, not on the corrected date.
        move.write({'date': day + timedelta(days=3)})
        move.with_user(self.manager).auto_post = 'monthly'
        self.run_cron()
        self.assertEqual(move.state, 'posted')
        self.assertEqual(self.copies(move).date, date(day.year, 3, 31))

    def test_when_even_the_plain_hold_fails_the_document_stays_scheduled(self):
        move = self.draft_entry(auto_post='monthly')
        broken = RuntimeError('hold failed')
        with patch.object(type(move), '_liwan_require_postable', side_effect=UserError('Archival refusal')), \
                patch.object(type(move), '_liwan_hold_schedule', side_effect=broken):
            self.run_cron()
        self.assertEqual((move.state, move.auto_post, move.liwan_hold_reason), ('draft', 'monthly', False))

    def newest_copy(self):
        origin = self.draft_entry(self.today - timedelta(days=1))
        origin.with_user(self.manager).auto_post = 'monthly'
        self.run_cron()
        return origin, self.copies(origin).ensure_one()

    def test_deleting_or_cancelling_the_newest_occurrence_skips_it(self):
        origin, newest = self.newest_copy()
        deleted = self.api('DELETE', f'/api/v1/finance/entries/{newest.id}')
        self.assertEqual(deleted.status_code, 204, deleted.text)
        following = self.copies(origin).ensure_one()
        self.assertEqual((following.date, following.auto_post, following.liwan_recurring_author_id),
                         (origin.liwan_recurring_anchor_date + relativedelta(months=2), 'monthly', self.manager))
        skipped = self.env['liwan.finance.audit.event'].search([('res_id', '=', newest.id), ('action', '=', 'recurring_skipped')])
        self.assertEqual(skipped.outcome, f'next:{following.id}')
        bill = self.env['account.move'].browse(self.create_invoice(self.bill_body(invoice_date=str(self.today)))['id'])
        bill.with_user(self.manager).auto_post = 'monthly'
        self.run_cron()
        newest_bill = self.copies(bill).ensure_one()
        cancelled = self.api('POST', f'{INVOICES}/{newest_bill.id}/cancel', json={})
        self.assertEqual(cancelled.status_code, 200, cancelled.text)
        self.assertEqual(newest_bill.state, 'cancel')
        self.assertEqual(self.copies(bill).filtered(lambda move: move.state == 'draft').date, self.today + relativedelta(months=2))

    def test_newest_occurrence_without_a_next_one_is_refused_until_the_schedule_stops(self):
        origin, newest = self.newest_copy()
        with patch.object(type(newest), '_copy_recurring_entries', side_effect=UserError('Cannot copy')):
            self.assertRefused(self.api('DELETE', f'/api/v1/finance/entries/{newest.id}'), 422, 'schedule_stop_required')
        self.assertTrue(newest.exists())
        stopped = self.api('DELETE', f'/api/v1/finance/entries/{newest.id}/schedule')
        self.assertEqual(stopped.status_code, 200, stopped.text)
        self.assertEqual(self.api('DELETE', f'/api/v1/finance/entries/{newest.id}').status_code, 204)
        self.assertEqual(self.copies(origin), self.env['account.move'])
        # A draft origin with no occurrence yet is removed as before: nothing is created in its place.
        lone = self.draft_entry(self.today + timedelta(days=10), auto_post='monthly')
        before = self.env['account.move'].search_count([])
        lone.unlink()
        self.assertEqual(self.env['account.move'].search_count([]), before - 1)

    def test_concurrent_removal_of_the_newest_occurrence_gets_a_clean_conflict(self):
        origin, newest = self.newest_copy()
        busy = LiwanAccessRule('conflict', 'busy', status=409)
        original = approval_control.lock_documents

        def locked(docs):
            if newest in docs:
                raise busy
            return original(docs)

        with patch.object(approval_control, 'lock_documents', locked):
            self.assertRefused(self.api('DELETE', f'/api/v1/finance/entries/{newest.id}'), 409, 'conflict')
        with patch.object(type(newest), '_copy_recurring_entries', side_effect=busy):
            self.assertRefused(self.api('DELETE', f'/api/v1/finance/entries/{newest.id}'), 409, 'conflict')
        self.assertTrue(newest.exists())
        self.assertEqual(self.copies(origin), newest)

    def test_removing_a_series_with_its_origin_creates_no_further_occurrence(self):
        day = date(self.today.year - 1, 1, 31)
        origin = self.draft_entry(day)
        origin.with_user(self.manager).auto_post = 'monthly'
        with patch.object(type(origin), '_liwan_require_postable', side_effect=UserError('Archival refusal')), \
                patch.object(type(origin), '_copy_recurring_entries', side_effect=RuntimeError('copy failed')):
            self.run_cron()
        origin.with_user(self.manager).auto_post = 'monthly'
        self.assertEqual((origin.auto_post_origin_id, self.copies(origin)), (origin, self.env['account.move']))
        before = self.env['account.move'].search_count([])
        deleted = self.api('DELETE', f'/api/v1/finance/entries/{origin.id}')
        self.assertEqual(deleted.status_code, 204, deleted.text)
        self.assertEqual(self.env['account.move'].search_count([]), before - 1)
