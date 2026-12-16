# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .oca_common import ASSETS, LiwanFinanceOcaCase
from .write_common import INVOICES
from odoo.addons.liwan_core.models.protected_write import marked
from odoo.addons.liwan_finance.controllers import finance_bank, finance_invoices
from odoo.addons.liwan_finance.models.account_move import _CASH_BASIS
from odoo.addons.liwan_finance.models.posting_gate import PostingKind, PostingRefused

LOCKED_DAY = '2026-10-10'
OPEN_DAY = '2026-11-02'
LOCK = '2026-10-31'
IMPORT = '/api/v1/finance/bank-statements/import'
SETUP = '/api/v1/finance/setup'
YEARS = '/api/v1/finance/fiscal-years'
CSV = 'Date,Description,Amount\n{rows}\n'
MAPPING = {'date': 'Date', 'payment_ref': 'Description', 'amount': 'Amount'}


@tagged('post_install', '-at_install', 'liwan')
class TestPostingGate(LiwanFinanceOcaCase):
    """Odoo posts into a closed period by moving the date; ``account.move._post`` refuses it for every origin a user
    can act through and keeps Odoo's behaviour for the entries Odoo itself posts for them."""

    def lock(self):
        self.company.fiscalyear_lock_date = LOCK

    def draft_entry(self, day=LOCKED_DAY, **values):
        moves = self.env['account.move'].with_company(self.company)
        create = moves._liwan_closing_entry if 'liwan_closing_year' in values else moves.create
        return create({
            'move_type': 'entry', 'date': day, 'journal_id': self._journal(self.company, 'general').id,
            'line_ids': [
                Command.create({'account_id': self.account('101001').id, 'debit': 10, 'credit': 0, 'name': 'gate'}),
                Command.create({'account_id': self.account('500001').id, 'debit': 0, 'credit': 10, 'name': 'gate'}),
            ],
            **values,
        })

    def draft_invoice(self, move_type='out_invoice', day=LOCKED_DAY):
        return self.env['account.move'].with_company(self.company).create({
            'move_type': move_type, 'partner_id': self.partner.id, 'invoice_date': day,
            'invoice_line_ids': [Command.create({
                'name': 'Service', 'quantity': 1, 'price_unit': 100, 'tax_ids': [Command.set(self.sale_vat.ids)],
            })],
        })

    def draft_payment(self, day=LOCKED_DAY):
        return self.env['account.payment'].with_company(self.company).create({
            'payment_type': 'inbound', 'partner_type': 'customer', 'partner_id': self.partner.id,
            'amount': 10, 'date': day, 'journal_id': self.bank.id,
        })

    def assertGateRefuses(self, post):  # noqa: N802
        with self.assertRaises(PostingRefused) as refusal:
            post()
        self.assertEqual((refusal.exception.code, refusal.exception.field), ('period_locked', 'date'))
        self.assertIsInstance(refusal.exception, UserError)

    # --- origins a user acts through: refused ---------------------------------------------------------------

    def test_an_invoice_is_refused_in_a_locked_period(self):
        invoice = self.draft_invoice()
        self.lock()
        self.assertGateRefuses(invoice.action_post)
        self.assertEqual(invoice.state, 'draft')
        self.company.fiscalyear_lock_date = False
        invoice.action_post()
        self.assertEqual(invoice.state, 'posted')

    def test_a_credit_note_is_refused_in_a_locked_period(self):
        note = self.draft_invoice('out_refund')
        self.assertEqual(note._liwan_posting_kind().name, 'customer_credit_note')
        self.lock()
        self.assertGateRefuses(note.action_post)

    def test_an_entry_is_refused_in_a_locked_period(self):
        entry = self.draft_entry()
        self.assertEqual(entry._liwan_posting_kind().name, 'entry')
        self.lock()
        self.assertGateRefuses(entry.action_post)
        self.assertEqual(entry.state, 'draft')

    def test_a_payment_is_refused_in_a_locked_period(self):
        payment = self.draft_payment()
        self.lock()
        self.assertGateRefuses(payment.action_post)
        self.assertEqual(payment.state, 'draft')

    def test_a_payment_without_an_outstanding_account_is_refused_in_a_locked_period(self):
        payment = self.draft_payment()
        payment.outstanding_account_id = False
        self.lock()
        self.assertGateRefuses(payment.action_post)
        self.assertEqual(payment.state, 'draft')
        self.company.fiscalyear_lock_date = False
        payment.action_post()
        self.assertFalse(payment.move_id)

    def test_the_payment_register_wizard_is_refused_in_a_locked_period(self):
        self.lock()
        wizard = self.env['account.payment.register'].with_context(
            active_model='account.move', active_ids=self.invoice.ids,
        ).create({'payment_date': LOCKED_DAY, 'journal_id': self.bank.id, 'amount': 100})
        self.assertGateRefuses(wizard.action_create_payments)

    def test_a_year_end_closing_entry_is_refused_in_a_locked_period(self):
        closing = self.draft_entry(liwan_closing_year=2024)
        self.assertEqual(closing._liwan_posting_kind().name, 'closing')
        self.lock()
        self.assertGateRefuses(closing.action_post)

    def test_the_auto_post_cron_holds_a_locked_draft_and_notifies_posters(self):
        entry = self.draft_entry()
        entry.with_user(self.manager).auto_post = 'at_date'
        self.lock()
        # Keep the cron in the test transaction.
        with patch.object(type(self.env['ir.cron']), '_commit_progress'), patch.object(self.env.cr, 'rollback'):
            self.env['account.move']._autopost_draft_entries()
        self.assertEqual((entry.state, entry.auto_post), ('draft', 'no'))
        self.assertEqual(entry.liwan_hold_reason, 'period_locked')
        self.assertTrue(self.env['mail.message'].search_count([
            ('liwan_notification_kind', '=', 'finance.recurring_held'), ('res_id', '=', entry.id),
        ]))

    def test_a_statement_import_with_a_line_in_a_locked_period_is_refused_whole(self):
        self.lock()
        before = self.env['account.bank.statement.line'].search_count([])
        rows = f'{OPEN_DAY},Open line,10\n{LOCKED_DAY},Locked line,5'
        body = {
            'journal_id': self.bank.id, 'content': CSV.format(rows=rows), 'mapping': MAPPING,
            'balance_start': 0, 'balance_end_real': 15,
        }
        self.assertRefused(self.api('POST', IMPORT, json=body), 422, 'period_locked', 'lines[1].date')
        # Without the route's own check the gate still refuses the whole file.
        with patch.object(finance_bank, 'require_open_period'):
            self.assertRefused(self.api('POST', IMPORT, json=body), 422, 'period_locked', 'date')
        self.assertEqual(self.env['account.bank.statement.line'].search_count([]), before)

    def test_a_statement_line_move_is_refused_in_a_locked_period(self):
        statement = self.env['account.bank.statement'].with_company(self.company).create({
            'line_ids': [Command.create({
                'journal_id': self.bank.id, 'date': OPEN_DAY, 'payment_ref': 'Line', 'amount': 10,
            })],
        })
        self.assertEqual(statement.line_ids.move_id._liwan_posting_kind().name, 'bank_statement_line')
        self.lock()
        self.assertGateRefuses(lambda: self.env['account.bank.statement.line'].with_company(self.company).create({
            'journal_id': self.bank.id, 'date': LOCKED_DAY, 'payment_ref': 'Late', 'amount': 5,
        }))

    def test_depreciation_in_a_locked_period_lands_in_the_error_log(self):
        profile = self.asset_profile(self.company)
        asset = self.env['account.asset'].with_company(self.company).create({
            'profile_id': profile.id, 'name': 'Table', 'purchase_value': 12000, 'date_start': '2024-01-01',
        })
        asset.validate()
        self.lock()
        moves, error_log = asset._compute_entries('2025-12-31', check_triggers=True)
        self.assertFalse(moves)
        self.assertIn('locked', error_log)

    def asset(self, start):
        return self.env['account.asset'].with_company(self.company).create({
            'profile_id': self.asset_profile(self.company).id, 'name': 'Table', 'purchase_value': 12000, 'date_start': start,
        })

    def test_a_due_depreciation_line_in_a_hard_locked_period_refuses_the_whole_computation(self):
        locked, open_asset = self.asset('2024-01-01'), self.asset('2025-01-01')
        locked.validate()
        open_asset.validate()
        self.force_lock('2024-12-31', 'hard_lock_date')
        # The hard lock came after the board: OCA left its 2024 line due, and the gate refuses its entry.
        result = self.api('POST', f'{ASSETS}/compute-depreciation', json={'date': '2025-12-31'})
        self.assertRefused(result, 422, 'period_locked', 'date')
        lines = result.json()['details']['lines']
        self.assertEqual([(line['asset_id'], line['date']) for line in lines], [(locked.id, '2024-12-31')])
        self.assertFalse(self.env['account.asset.line'].search([('asset_id', 'in', (locked | open_asset).ids), ('move_check', '=', True)]))

    def test_a_board_made_under_a_hard_lock_carries_locked_depreciation_to_the_first_open_line(self):
        asset = self.asset('2022-01-01')
        self.force_lock('2024-12-31', 'hard_lock_date')
        asset.validate()
        dated = {
            line.line_date.isoformat(): (line.amount, line.init_entry)
            for line in asset.depreciation_line_ids if line.type == 'depreciate'
        }
        self.assertEqual(
            dated,
            {
                '2022-12-31': (0.0, True), '2023-12-31': (0.0, True), '2024-12-31': (0.0, True),
                '2025-12-31': (9600.0, False), '2026-12-31': (2400.0, False),
            },
        )
        result = self.api('POST', f'{ASSETS}/compute-depreciation', json={'date': '2026-01-01'})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(len(result.json()['entries']), 1)
        posted = asset.depreciation_line_ids.filtered('move_check')
        self.assertEqual((posted.line_date.isoformat(), posted.amount), ('2025-12-31', 9600.0))

    def test_the_disposal_of_an_asset_is_refused_in_a_locked_period(self):
        profile = self.asset_profile(self.company)
        asset = self.env['account.asset'].with_company(self.company).create({
            'profile_id': profile.id, 'name': 'Table', 'purchase_value': 12000, 'date_start': '2024-01-01',
        })
        asset.validate()
        move = self.draft_entry()
        move.line_ids.with_context(allow_asset=True).write({'asset_id': asset.id})
        self.assertEqual(move._liwan_posting_kind().name, 'entry', 'An asset tag alone is not a disposal')
        move = move._liwan_as_posting_kind('asset')
        self.assertEqual(move._liwan_posting_kind().name, 'asset')
        self.lock()
        self.assertGateRefuses(move.action_post)

    def test_unreconciling_a_payment_in_a_locked_period_reverses_its_rate_difference_on_the_first_open_day(self):
        """Odoo unlinks the partials first and then reverses the exchange difference entry, dated on the first open day
        (it is not a stored fact of the reversal that it belongs to a rate difference). The gate sees an open date."""
        usd = self.env.ref('base.USD')
        usd.active = True
        for day, rate in (('2026-10-01', 3.75), ('2026-10-20', 3.80)):
            self.env['res.currency.rate'].create({
                'currency_id': usd.id, 'name': day, 'rate': 1 / rate, 'company_id': self.company.id,
            })
        invoice = self.env['account.move'].with_company(self.company).create({
            'move_type': 'out_invoice', 'partner_id': self.partner.id, 'invoice_date': '2026-10-01', 'currency_id': usd.id,
            'invoice_line_ids': [Command.create({'name': 'Export', 'quantity': 1, 'price_unit': 1000, 'tax_ids': [Command.clear()]})],
        })
        invoice.action_post()
        self.env['account.payment.register'].with_context(
            active_model='account.move', active_ids=invoice.ids,
        ).create({'payment_date': '2026-10-20', 'journal_id': self.bank.id}).action_create_payments()
        partials = (invoice.line_ids.matched_debit_ids | invoice.line_ids.matched_credit_ids)
        exchange = partials.exchange_move_id
        self.assertEqual(exchange.state, 'posted')
        self.lock()
        partials.unlink()
        reversal = exchange.reversal_move_ids
        self.assertEqual(reversal.state, 'posted')
        self.assertGreater(reversal.date.isoformat(), LOCK)

    def test_the_reversal_of_a_user_entry_is_refused_in_a_locked_period(self):
        entry = self.draft_entry(OPEN_DAY)
        entry.action_post()
        reversal = entry._reverse_moves([{'date': LOCKED_DAY}])
        self.assertEqual(reversal._liwan_posting_kind().name, 'entry')
        self.lock()
        self.assertGateRefuses(reversal.action_post)

    def statement_line(self, day):
        statement = self.env['account.bank.statement'].with_company(self.company).create({
            'line_ids': [Command.create({
                'journal_id': self.bank.id, 'date': day, 'payment_ref': 'Deposit', 'amount': 750,
                'partner_id': self.partner.id,
            })],
        })
        return statement.line_ids

    def reconcile(self, line):
        receivable = self.invoice.line_ids.filtered(lambda item: item.account_id.account_type == 'asset_receivable')
        line.reconcile_data_info = line._default_reconcile_data()
        line._add_account_move_line(receivable)
        line.reconcile_bank_line()

    def test_odoo_refuses_to_reconcile_a_statement_line_of_a_locked_period_before_the_gate(self):
        """In edit mode the reconciliation rewrites the posted entry of the line, which Odoo's own lock check
        refuses before the entry is posted again: the gate is not what stops this origin."""
        line = self.statement_line('2026-10-26')
        self.force_lock(LOCK)
        with self.assertRaises(UserError) as refusal:
            self.reconcile(line)
        self.assertNotIsInstance(refusal.exception, PostingRefused)

    # --- entries Odoo posts for a user action: unchanged -----------------------------------------------------

    def test_a_system_kind_keeps_odoos_behaviour_and_moves_the_date(self):
        kinds = self.env['account.move']._liwan_posting_kinds()
        for name in ('exchange_difference', 'cash_basis', 'gateway_payment'):
            with self.subTest(kind=name):
                entry = self.draft_entry()
                self.assertTrue(kinds[name].system)
                self.lock()
                entry._liwan_as_posting_kind(name).action_post()
                self.assertEqual(entry.state, 'posted')
                self.assertGreater(entry.date.isoformat(), LOCK)
                self.company.fiscalyear_lock_date = False

    def test_the_rate_difference_of_a_reconciliation_is_posted_as_the_exchange_difference_kind(self):
        usd = self.env.ref('base.USD')
        usd.active = True
        for day, rate in (('2026-10-01', 3.75), ('2026-10-20', 3.80)):
            self.env['res.currency.rate'].create({
                'currency_id': usd.id, 'name': day, 'rate': 1 / rate, 'company_id': self.company.id,
            })
        invoice = self.env['account.move'].with_company(self.company).create({
            'move_type': 'out_invoice', 'partner_id': self.partner.id, 'invoice_date': '2026-10-01',
            'currency_id': usd.id,
            'invoice_line_ids': [Command.create({'name': 'Export', 'quantity': 1, 'price_unit': 1000, 'tax_ids': [Command.clear()]})],
        })
        invoice.action_post()
        with self.kinds_seen() as seen:
            wizard = self.env['account.payment.register'].with_context(
                active_model='account.move', active_ids=invoice.ids,
            ).create({'payment_date': '2026-10-20', 'journal_id': self.bank.id})
            wizard.action_create_payments()
        self.assertIn('exchange_difference', seen)
        self.assertIn('payment', seen)

    def test_an_entry_of_the_cash_basis_is_a_system_kind(self):
        entry = self.draft_entry(OPEN_DAY)
        entry.action_post()
        receivable = self.invoice.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable')
        partial = self.env['account.partial.reconcile'].create({
            'debit_move_id': receivable.id, 'credit_move_id': entry.line_ids[1].id, 'amount': 1, 'debit_amount_currency': 1,
            'credit_amount_currency': 1,
        })
        with self.assertRaises(AccessError):
            self.draft_entry(tax_cash_basis_rec_id=partial.id)
        with self.assertRaises(AccessError):
            entry.with_context(default_tax_cash_basis_rec_id=partial.id).copy()
        with marked(self.env, {_CASH_BASIS: partial.ids}):
            cash_basis = self.draft_entry(tax_cash_basis_rec_id=partial.id)
        self.assertEqual(cash_basis._liwan_posting_kind().name, 'cash_basis')
        self.lock()
        cash_basis.action_post()
        self.assertEqual(cash_basis.state, 'posted')
        with self.assertRaises(AccessError):
            self.draft_entry(reversed_entry_id=cash_basis.id)
        reversal = cash_basis._reverse_moves([{'date': LOCKED_DAY}])
        self.assertEqual(reversal._liwan_posting_kind().name, 'cash_basis')
        reversal.action_post()
        self.assertEqual(reversal.state, 'posted')

    def gateway_transaction(self, **values):
        """An online transaction of 115 (the invoice of ``draft_invoice``) through a provider of the company."""
        method = self.env.ref('payment.payment_method_unknown')
        provider = self.env['payment.provider'].sudo().create({
            'name': 'Gate provider', 'code': 'none', 'state': 'test', 'company_id': self.company.id,
            'payment_method_ids': [Command.set(method.ids)],
        })
        return self.env['payment.transaction'].sudo().create({
            'provider_id': provider.id, 'payment_method_id': method.id, 'currency_id': self.company.currency_id.id,
            'partner_id': self.partner.id, 'reference': 'GATE-1', 'operation': 'online_redirect', 'amount': 115,
            **values,
        })

    def test_a_transaction_link_cannot_turn_a_human_payment_into_a_system_kind(self):
        payment = self.draft_payment()
        with self.assertRaises(UserError):
            payment.payment_transaction_id = self.gateway_transaction()
        self.assertEqual(payment._liwan_posting_kind().name, 'payment')
        self.lock()
        self.assertGateRefuses(payment.action_post)

    def test_an_online_payment_waits_for_the_draft_invoice_and_can_be_retried(self):
        invoice = self.draft_invoice(day=OPEN_DAY)
        transaction = self.gateway_transaction(invoice_ids=[Command.set(invoice.ids)], state='done')
        transaction.payment_id = self.draft_payment(OPEN_DAY)  # the payment the provider's journal would create
        self.lock()
        with self.assertRaises(PostingRefused):
            transaction._post_process()
        self.assertEqual(invoice.state, 'draft')
        invoice.action_post()
        transaction._post_process()
        self.assertEqual(invoice.state, 'posted')

    def test_done_provider_cannot_auto_post_a_preexisting_draft_even_in_an_open_period(self):
        invoice = self.draft_invoice(day=OPEN_DAY)
        transaction = self.gateway_transaction(invoice_ids=[Command.set(invoice.ids)], state='done')
        with self.assertRaises(PostingRefused) as caught, self.env.cr.savepoint():
            transaction._post_process()
        self.assertEqual(caught.exception.code, 'not_posted')
        self.assertFalse(transaction.is_post_processed or transaction.payment_id)
        self.assertEqual(invoice.state, 'draft')

    def refund_of_posted_invoice(self):
        invoice = self.draft_invoice(day=OPEN_DAY)
        invoice.action_post()
        tx = self.gateway_transaction(invoice_ids=[Command.set(invoice.ids)], state='done', is_post_processed=True)
        credit = invoice._reverse_moves([{'date': OPEN_DAY}])
        refund = tx._create_child_transaction(115, is_refund=True, provider_reference='R-GATE-1', invoice_ids=[Command.set(credit.ids)])
        refund._set_done()
        return refund, credit

    def test_done_refund_cannot_adopt_a_human_credit_note_or_forge_its_provenance(self):
        refund, credit = self.refund_of_posted_invoice()
        with self.assertRaises(PostingRefused) as caught, self.env.cr.savepoint():
            refund.with_context(liwan_refund_credits=[(refund.id, credit.id)])._post_process()
        self.assertEqual(caught.exception.code, 'not_posted')
        self.assertFalse(refund.is_post_processed or refund.payment_id)
        self.assertEqual(credit.state, 'draft')

    def test_only_the_generated_refund_credit_is_exempt_from_invoice_review(self):
        refund, credit = self.refund_of_posted_invoice()
        refund.payment_id = self.draft_payment(OPEN_DAY)
        settings = self.env['liwan.finance.settings'].with_user(self.manager).with_company(self.company)._liwan_current()
        settings._liwan_apply(settings.revision, modules={'approvals': True})
        settings.env['liwan.operation.process']._liwan_default_process('customer_invoice', settings.revision)
        settings._liwan_apply(settings.revision, policy={'customer_invoice': {'approval': 'always'}})
        manual = credit.reversed_entry_id._reverse_moves([{'date': OPEN_DAY}])
        with marked(self.env, {'liwan.payments.refund_credits': [(refund.id, credit.id)]}):
            refund._post_process()
        self.assertEqual(credit.state, 'posted')
        self.assertFalse(credit.liwan_approval_request_id)
        with self.assertRaises(PostingRefused) as caught:
            manual.action_post()
        self.assertEqual(caught.exception.code, 'approval_required')
        self.assertEqual(manual.state, 'draft')

    def test_generated_refund_credit_keeps_the_period_lock_and_loses_its_marker_on_refusal(self):
        refund, credit = self.refund_of_posted_invoice()
        self.force_lock('2099-12-31')
        with self.env.cr.savepoint(), marked(self.env, {'liwan.payments.refund_credits': [(refund.id, credit.id)]}):
            self.assertGateRefuses(refund._post_process)
        self.assertEqual(credit.state, 'draft')
        with self.assertRaises(PostingRefused) as caught:
            refund._post_process()
        self.assertEqual(caught.exception.code, 'not_posted')

    def test_an_online_payment_cannot_move_a_locked_invoice_to_an_open_period(self):
        invoice = self.draft_invoice()
        transaction = self.gateway_transaction(invoice_ids=[Command.set(invoice.ids)], state='done')
        transaction.payment_id = self.draft_payment(OPEN_DAY)
        self.lock()
        with self.assertRaises(PostingRefused):
            transaction._post_process()
        self.assertEqual(invoice.state, 'draft')

    def test_collection_refuses_a_draft_before_contacting_a_provider(self):
        invoice = self.draft_invoice()
        transaction = self.gateway_transaction(invoice_ids=[Command.set(invoice.ids)])
        with patch.object(type(transaction), '_send_payment_request') as send:
            with self.assertRaises(PostingRefused):
                transaction._get_processing_values()
            with self.assertRaises(PostingRefused):
                transaction._charge_with_token()
            send.assert_not_called()

    def test_a_soft_post_leaves_a_future_move_to_the_cron_and_a_hard_post_does_not(self):
        entry = self.draft_entry((fields.Date.context_today(self.env.user) + timedelta(days=30)).isoformat())
        self.force_lock('2099-12-31')
        entry._post(soft=True)
        self.assertEqual((entry.state, entry.auto_post), ('draft', 'at_date'))
        self.assertGateRefuses(lambda: entry._post(soft=False))

    def test_closing_entry_is_not_an_approval_target_even_with_approvals_disabled(self):
        entry = self.draft_entry(liwan_closing_year=2026)
        self.assertFalse(self.env['liwan.finance.settings']._liwan_module_enabled('approvals', self.company))
        self.assertRefused(self.api('GET', f'/api/v1/finance/entries/{entry.id}/approval'), 404, 'not_found')

    def draft_undated_sale(self, day):
        """A draft sale invoice dated ``day`` that carries no invoice date: Odoo dates it on the day it posts."""
        invoice = self.draft_invoice(day=OPEN_DAY)
        invoice.invoice_date = False
        invoice.date = day
        return invoice

    def test_a_sale_invoice_without_an_invoice_date_posts_today_though_its_date_is_now_locked(self):
        today = fields.Date.context_today(self.env.user)
        invoice = self.draft_undated_sale(today - timedelta(days=60))
        self.force_lock((today - timedelta(days=30)).isoformat())
        invoice.action_post()
        self.assertEqual((invoice.state, invoice.date), ('posted', today))

    def test_a_sale_invoice_without_an_invoice_date_is_refused_when_a_lock_covers_today(self):
        today = fields.Date.context_today(self.env.user)
        invoice = self.draft_undated_sale(today + timedelta(days=30))
        self.force_lock(today.isoformat())
        self.assertGateRefuses(invoice.action_post)
        self.assertEqual(invoice.state, 'draft')

    # --- depreciation due under a lock ------------------------------------------------------------------------

    def due_asset(self):
        """A running asset whose 2024 and 2025 lines are due and not posted."""
        asset = self.asset('2024-01-01')
        asset.validate()
        return asset

    def refused_lock(self, result, field):
        self.assertRefused(result, 422, 'unposted_depreciation', field)
        self.assertEqual(result.json()['details'], {'count': 2})

    def post_depreciation(self):
        self.assertEqual(self.api('POST', f'{ASSETS}/compute-depreciation', json={'date': '2025-12-31'}).status_code, 200)

    def test_a_hard_lock_over_unposted_depreciation_is_refused_until_it_is_posted(self):
        self.due_asset()
        lock = {'hard_lock_date': '2025-12-31', 'confirm': True}
        route = f'{SETUP}/fiscal/lock'
        self.refused_lock(self.setup_api('POST', route, user=self.manager, company=self.company, json=lock), 'hard_lock_date')
        self.post_depreciation()
        self.assertEqual(self.setup_api('POST', route, user=self.manager, company=self.company, json=lock).status_code, 200)

    def test_a_fiscal_year_lock_over_unposted_depreciation_is_refused_until_it_is_posted(self):
        self.due_asset()
        body = {'fiscalyear_lock_date': '2025-12-31'}
        route = f'{SETUP}/fiscal'
        self.refused_lock(self.setup_api('PATCH', route, user=self.manager, company=self.company, json=body), 'fiscalyear_lock_date')
        self.post_depreciation()
        self.assertEqual(self.setup_api('PATCH', route, user=self.manager, company=self.company, json=body).status_code, 200)

    def test_closing_a_year_with_unposted_depreciation_is_refused_until_it_is_posted(self):
        self.due_asset()

        def codes():
            return [item['code'] for item in self.api('GET', f'{YEARS}/2025/closing-preview').json()['blockers']]

        self.assertIn('unposted_depreciation', codes())
        self.assertIn(self.api('POST', f'{YEARS}/2025/close', json={}).json()['code'], codes())
        self.post_depreciation()
        self.assertNotIn('unposted_depreciation', codes())

    def test_disposing_of_an_asset_with_a_locked_depreciation_line_names_the_lines(self):
        asset = self.due_asset()
        self.force_lock('2024-12-31', 'hard_lock_date')
        result = self.api('POST', f'{ASSETS}/{asset.id}/dispose', json={
            'date_remove': '2026-01-01', 'min_account_id': self.account('500001').id,
        })
        self.assertRefused(result, 422, 'period_locked', 'date_remove')
        self.assertEqual([line['date'] for line in result.json()['details']['lines']], ['2024-12-31'])

    def test_an_asset_starting_in_a_locked_period_carries_forward_under_default_setting(self):
        body = {'profile_id': self.asset_profile(self.company).id, 'name': 'Table', 'purchase_value': 12000, 'date_start': '2024-01-01'}
        self.lock()
        result = self.api('POST', ASSETS, json=body)
        self.assertEqual(result.status_code, 201, result.text)
        asset = self.env['account.asset'].browse(result.json()['id'])
        asset.validate()
        dated = {
            line.line_date.isoformat(): (line.amount, line.init_entry)
            for line in asset.depreciation_line_ids if line.type == 'depreciate'
        }
        self.assertEqual(
            dated,
            {
                '2024-12-31': (0.0, True), '2025-12-31': (0.0, True),
                '2026-12-31': (7200.0, False), '2027-12-31': (2400.0, False), '2028-12-31': (2400.0, False),
            },
        )

    def test_a_branch_asset_with_unposted_depreciation_blocks_a_hard_lock_set_from_the_parent(self):
        """The lock covers every branch whether or not the user who sets it can read the branch's assets."""
        branch = self.env['res.company'].create({'name': 'Gate branch', 'parent_id': self.company.id})
        asset = self.env['account.asset'].create({
            'profile_id': self.asset_profile(self.company).id, 'name': 'Branch table', 'purchase_value': 12000,
            'date_start': '2024-01-01', 'company_id': branch.id,
        })
        asset.validate()
        self.assertEqual(asset.company_id, branch)
        lock = {'hard_lock_date': '2025-12-31', 'confirm': True}
        self.refused_lock(
            self.setup_api('POST', f'{SETUP}/fiscal/lock', user=self.manager, company=self.company, json=lock), 'hard_lock_date',
        )

    # --- the registry -----------------------------------------------------------------------------------------

    def test_a_kind_named_by_a_string_is_refused(self):
        entry = self.draft_entry(OPEN_DAY)
        with self.assertRaises(PostingRefused) as refusal:
            entry.with_context(liwan_posting_kind='cash_basis').action_post()
        self.assertEqual(refusal.exception.code, 'invalid')
        self.assertEqual(entry.state, 'draft')

    def test_a_registered_kind_extends_the_registry_through_super(self):
        original = type(self.env['account.move'])._liwan_posting_kinds

        def kinds(record):
            return {**original(record), 'custom': PostingKind('custom')}

        with patch.object(type(self.env['account.move']), '_liwan_posting_kinds', kinds):
            entry = self.draft_entry(OPEN_DAY)
            self.assertEqual(entry._liwan_as_posting_kind('custom')._liwan_posting_kind().name, 'custom')
            self.lock()
            self.assertGateRefuses(self.draft_entry(LOCKED_DAY)._liwan_as_posting_kind('custom').action_post)

    def test_posting_a_draft_invoice_of_a_locked_period_through_the_route_is_refused_by_the_gate_too(self):
        """``TestFinanceLockDates.test_posting_a_draft_in_a_locked_period_is_refused_and_it_stays_a_draft`` covers the
        route's own check (field ``invoice_date``); with that check out the gate answers the same code on ``date``."""
        draft = self.create_invoice(self.invoice_body(invoice_date=LOCKED_DAY))
        self.lock()
        with patch.object(finance_invoices, 'require_open_period'):
            result = self.api('POST', f'{INVOICES}/{draft["id"]}/post', json={})
        self.assertRefused(result, 422, 'period_locked', 'date')
        self.assertEqual(self.api('GET', f'{INVOICES}/{draft["id"]}').json()['state'], 'draft')

    def test_an_invoice_posted_through_the_route_in_an_open_period_still_posts(self):
        draft = self.create_invoice(self.invoice_body(invoice_date=OPEN_DAY))
        self.lock()
        self.assertEqual(self.api('POST', f'{INVOICES}/{draft["id"]}/post', json={}).status_code, 200)
