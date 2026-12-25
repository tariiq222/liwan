# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""``finance.invoice.paid``: announced once per customer invoice that becomes paid, whatever created it."""
from datetime import date
from unittest.mock import patch

from odoo import Command
from odoo.tests import tagged

from .paid_event_common import CUSTOMER_REF, PaidEventMixin
from .write_common import INVOICES, PASSWORD, PAYMENTS, LiwanFinanceWriteCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_finance.models.payment_reminder import MAIL_KIND
from odoo.addons.liwan_payments.tests.common import PAYMOB_CREDENTIALS

UNDO = 'undo the transaction'
DATA_KEYS = {'invoice_id', 'customer_external_ref', 'lines'}
LINE_KEYS = {'product_code', 'quantity'}


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceInvoicePaidEvent(PaidEventMixin, LiwanFinanceWriteCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.vendor.country_id = cls.env.ref('base.sa')

    # --- the event -------------------------------------------------------------------------------------

    def test_paying_in_full_emits_one_event_with_the_exact_data(self):
        section = Command.create({'display_type': 'line_section', 'name': 'Section'})
        move = self.make_move(lines=[
            section, self.line(self.crm, 5), self.line(self.credit, 2), self.line(self.codeless, 1.5),
            self.line(None, 3), self.line(self.crm, 0), self.line(self.crm, -1),
        ])
        self.assertTrue(move.amount_total > 0)
        self.assertFalse(self.events())
        self.settle(move)
        self.assertIn(move.payment_state, ('paid', 'in_payment'))
        event = self.only_event()
        self.assertEqual(self.data_of(event), {
            'invoice_id': move.id,
            'customer_external_ref': CUSTOMER_REF,
            'lines': [
                {'product_code': 'APP-CRM', 'quantity': 5},
                {'product_code': 'AI-CREDIT-100', 'quantity': 2},
                {'product_code': None, 'quantity': 1.5},
                {'product_code': None, 'quantity': 3},
            ],
        })
        self.assertTrue(move.liwan_paid_announced_at)
        # Stock's payment registration marks the invoice itself, so the claim is checked on its own.
        self.unannounce(move)
        move.is_manually_modified = False
        move._liwan_announce_paid()
        self.assertTrue(move.liwan_paid_announced_at)
        self.assertFalse(move.is_manually_modified)

    def test_the_data_has_exactly_the_contract_keys_and_plain_numbers(self):
        move = self.make_move(lines=[self.line(self.crm, 5), self.line(self.codeless, 0.1)])
        self.settle(move)
        data = self.data_of(self.only_event())
        self.assertEqual(set(data), DATA_KEYS)
        self.assertEqual([set(entry) for entry in data['lines']], [LINE_KEYS, LINE_KEYS])
        self.assertEqual([entry['quantity'] for entry in data['lines']], [5, 0.1])
        self.assertIsInstance(data['lines'][0]['quantity'], int)
        self.assertIn('"quantity":5}', self.only_event().body)

    def test_a_customer_without_a_reference_is_sent_with_null(self):
        nameless = self.env['res.partner'].create({'name': 'No Ref', 'liwan_party': True})
        move = self.make_move(partner=nameless)
        self.settle(move)
        self.assertIsNone(self.data_of(self.only_event())['customer_external_ref'])

    def test_a_contact_reports_the_reference_of_its_commercial_party(self):
        contact = self.env['res.partner'].create({'name': 'Accounts desk', 'parent_id': self.customer.id})
        move = self.make_move(partner=contact)
        self.settle(move)
        self.assertEqual(self.data_of(self.only_event())['customer_external_ref'], CUSTOMER_REF)

    def test_the_payment_route_announces_it_too(self):
        created = self.api('POST', INVOICES, json=self.invoice_body(partner_id=self.customer.id))
        self.assertEqual(created.status_code, 201, created.text)
        posted = self.post_invoice(created.json()['id'])
        paid = self.api('POST', PAYMENTS, json=self.pay_body([posted]))
        self.assertEqual(paid.status_code, 201, paid.text)
        self.assertEqual(self.data_of(self.only_event())['invoice_id'], posted['id'])

    def test_a_payer_with_only_payment_capabilities_announces_it_too(self):
        move = self.make_move()
        payer = self.user_with('paid_event_payer', [
            'finance.payments.manage', 'finance.payments.post', 'finance.payments.read', 'finance.invoices.read',
        ])
        self.authenticate(payer.login, PASSWORD)
        body = self.pay_body([{'id': move.id, 'amount_residual': move.amount_residual}])
        self.assertEqual(self.api('POST', PAYMENTS, json=body).status_code, 201)
        self.assertEqual(self.data_of(self.only_event())['invoice_id'], move.id)

    def test_a_branch_payer_announces_an_invoice_that_uses_the_records_of_the_parent(self):
        """The payment is scoped to the branch: the invoice's journal and product belong to the parent, which the payer's
        request cannot read, and neither may refuse the payment or empty the event."""
        branch = self.env['res.company'].create({'name': 'Paid Event Branch', 'parent_id': self.company.id})
        self.manager.company_ids = [Command.link(branch.id)]
        self.env['liwan.access.assignment']._liwan_access_create({
            'user_id': self.manager.id, 'role_id': self.env.ref('liwan_finance.role_finance_manager').id, 'company_id': branch.id,
        })
        accounts = self.env['account.account'].search([('company_ids', 'in', self.company.ids)])
        self.customer.with_company(branch).property_account_receivable_id = accounts.filtered(
            lambda account: account.account_type == 'asset_receivable')[:1]
        bank = self.env['account.journal'].with_company(branch).create({
            'name': 'Paid Event Branch Bank', 'code': 'PEBB', 'type': 'bank', 'company_id': branch.id,
        })
        self.subscribe(branch)
        self.crm.company_id = self.company
        income = accounts.filtered(lambda account: account.account_type == 'income')[:1]
        # Recorded in the parent's journal by name, as a branch invoice could be before it took its branch's own one.
        move = self.make_move(
            company=branch, lines=[self.line(self.crm, 5, account_id=income.id)], journal_id=self._journal(self.company, 'sale').id,
        )
        self.assertEqual((move.company_id, move.journal_id.company_id), (branch, self.company))
        paid = self.api('POST', PAYMENTS, json={
            'invoice_ids': move.ids, 'amount': move.amount_residual, 'payment_date': '2026-11-01', 'journal_id': bank.id,
        })
        self.assertEqual(paid.status_code, 201, paid.text)
        self.assertEqual(self.data_of(self.only_event(branch)), {
            'invoice_id': move.id, 'customer_external_ref': CUSTOMER_REF,
            'lines': [{'product_code': 'APP-CRM', 'quantity': 5}],
        })
        self.assertEqual(self.announcements(move).company_id, branch)
        self.assertEqual(self.announcements(move).line_ids.company_id, branch)
        self.assertFalse(self.events(self.company))
        self.assertEqual(move.write_uid, self.manager)

    def test_an_online_payment_transaction_announces_it_once(self):
        move = self.make_move()
        provider = self.env['payment.provider'].sudo().search([('code', '=', 'paymob'), ('company_id', '=', self.company.id)])
        provider.write({**PAYMOB_CREDENTIALS, 'paymob_account_country_id': self.env.ref('base.sa').id, 'state': 'test'})
        transaction = self.env['payment.transaction'].sudo().create({
            'provider_id': provider.id, 'payment_method_id': self.env.ref('payment.payment_method_card').id,
            'currency_id': move.currency_id.id, 'partner_id': self.customer.id, 'reference': 'PAID-EVENT-1',
            'operation': 'online_redirect', 'amount': move.amount_total, 'invoice_ids': [Command.set(move.ids)],
        })
        transaction._set_done()
        transaction._post_process()
        self.assertEqual(transaction.payment_id.invoice_ids, move)
        self.assertIn(move.payment_state, ('paid', 'in_payment'))
        self.assertEqual(self.data_of(self.only_event())['invoice_id'], move.id)

    def test_a_debit_note_counts(self):
        origin = self.make_move()
        debit = self.make_move(debit_origin_id=origin.id)
        self.assertTrue(debit.debit_origin_id)
        self.settle(debit)
        self.assertEqual(self.data_of(self.only_event())['invoice_id'], debit.id)

    # --- net of credit notes ---------------------------------------------------------------------------

    def test_a_partial_credit_note_lowers_the_quantity(self):
        move = self.make_move(lines=[self.line(self.crm, 5), self.line(self.credit, 2)])
        self.credit_note(move, [self.line(self.crm, 2)])
        self.assertFalse(self.events())
        self.settle(move)
        self.assertEqual(self.quantities(), [('APP-CRM', 3), ('AI-CREDIT-100', 2)])

    def test_a_fully_credited_line_is_left_out(self):
        move = self.make_move(lines=[self.line(self.crm, 5), self.line(self.credit, 2)])
        self.credit_note(move, [self.line(self.credit, 2)])
        self.settle(move)
        self.assertEqual(self.quantities(), [('APP-CRM', 5)])

    def test_several_credit_notes_add_up(self):
        move = self.make_move(lines=[self.line(self.crm, 5)])
        self.credit_note(move, [self.line(self.crm, 1)])
        self.credit_note(move, [self.line(self.crm, 1.5)])
        self.settle(move)
        self.assertEqual(self.quantities(), [('APP-CRM', 2.5)])

    def test_a_credit_above_the_invoiced_quantity_stops_at_zero(self):
        move = self.make_move(lines=[self.line(self.crm, 2), self.line(self.credit, 3)])
        self.credit_note(move, [self.line(self.crm, 7, price_unit=1)])
        self.settle(move)
        self.assertEqual(self.quantities(), [('AI-CREDIT-100', 3)])

    def test_the_same_product_twice_is_consumed_in_line_order(self):
        move = self.make_move(lines=[
            self.line(self.crm, 4, sequence=20), self.line(self.crm, 3, sequence=10), self.line(self.credit, 1, sequence=30),
        ])
        self.credit_note(move, [self.line(self.crm, 5)])
        self.settle(move)
        self.assertEqual(self.quantities(), [('APP-CRM', 2), ('AI-CREDIT-100', 1)])

    def test_a_line_without_a_product_is_matched_by_its_label(self):
        move = self.make_move(lines=[self.line(None, 4, name='Setup'), self.line(None, 4, name='Training'), self.line(self.codeless, 4)])
        self.credit_note(move, [self.line(None, 1, name='Training'), self.line(None, 2, name='Something else'), self.line(self.codeless, 3)])
        self.settle(move)
        self.assertEqual(self.quantities(), [(None, 4), (None, 3), (None, 1)])

    def test_a_credit_in_another_unit_is_converted_to_the_invoice_unit(self):
        dozen, kilogram = self.env.ref('uom.product_uom_dozen'), self.env.ref('uom.product_uom_kgm')
        move = self.make_move(lines=[self.line(self.crm, 2, product_uom_id=dozen.id), self.line(self.credit, 30)])
        self.credit_note(move, [
            self.line(self.crm, 1, price_unit=1), self.line(self.credit, 1, product_uom_id=dozen.id),
            self.line(self.credit, 5, product_uom_id=kilogram.id, price_unit=1),
        ])
        self.settle(move)
        self.assertEqual(self.quantities(), [('APP-CRM', 1.92), ('AI-CREDIT-100', 18)])

    def test_a_price_only_note_counts_its_quantity_and_a_zero_or_negative_line_does_not(self):
        move = self.make_move(lines=[self.line(self.crm, 5), self.line(self.credit, 2)])
        self.credit_note(move, [
            self.line(self.crm, 1, price_unit=10), self.line(self.credit, 0), self.line(self.credit, -1, price_unit=1),
        ])
        self.settle(move)
        self.assertEqual(self.quantities(), [('APP-CRM', 4), ('AI-CREDIT-100', 2)])

    def test_a_draft_and_a_cancelled_note_do_not_count(self):
        move = self.make_move(lines=[self.line(self.crm, 5)])
        self.credit_note(move, [self.line(self.crm, 1)], post=False)
        self.credit_note(move, [self.line(self.crm, 2)], post=False).button_cancel()
        self.settle(move)
        self.assertEqual(self.quantities(), [('APP-CRM', 5)])

    def test_a_note_that_completes_the_settlement_announces_the_net(self):
        move = self.make_move(lines=[self.line(self.crm, 5)])
        self.settle(move, 300)
        self.assertFalse(self.events())
        self.credit_note(move, [self.line(self.crm, 2)])
        self.assertIn(move.payment_state, ('paid', 'in_payment'))
        self.assertEqual(self.quantities(), [('APP-CRM', 3)])

    def test_an_invoice_settled_by_credit_notes_alone_is_not_announced(self):
        move = self.make_move()
        self.credit_note(move)
        self.assertEqual(move.payment_state, 'reversed')
        self.assertFalse(self.events())
        self.assertFalse(move.liwan_paid_announced_at)

    def test_a_paid_invoice_with_every_line_credited_is_announced_without_lines(self):
        move = self.make_move(lines=[self.line(self.crm, 5)])
        self.credit_note(move, [self.line(self.crm, 5, price_unit=10)])
        self.settle(move)
        self.assertEqual(self.data_of(self.only_event()), {
            'invoice_id': move.id, 'customer_external_ref': CUSTOMER_REF, 'lines': [],
        })

    def test_a_note_after_the_event_emits_nothing_more(self):
        move = self.make_move(lines=[self.line(self.crm, 5)])
        self.settle(move)
        self.credit_note(move, [self.line(self.crm, 2)])
        self.assertEqual(self.quantities(), [('APP-CRM', 5)])

    # --- exactly once ----------------------------------------------------------------------------------

    def test_a_second_payment_call_or_reconcile_emits_nothing_more(self):
        move = self.make_move()
        self.settle(move)
        move._invoice_paid_hook()
        move._liwan_announce_paid()
        self.assertEqual(len(self.events()), 1)

    def test_paying_again_after_an_unreconcile_emits_nothing_more(self):
        move = self.make_move()
        self.settle(move)
        announced = move.liwan_paid_announced_at
        move.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable').remove_move_reconcile()
        self.assertEqual(move.payment_state, 'not_paid')
        self.settle(move)
        self.assertIn(move.payment_state, ('paid', 'in_payment'))
        self.assertEqual(len(self.events()), 1)
        self.assertEqual(move.liwan_paid_announced_at, announced)

    def test_a_partial_payment_emits_nothing_and_completing_it_emits_once(self):
        move = self.make_move()
        self.settle(move, 50)
        self.assertEqual(move.payment_state, 'partial')
        self.assertFalse(self.events())
        self.assertFalse(move.liwan_paid_announced_at)
        self.settle(move)
        self.assertEqual(len(self.events()), 1)

    def test_in_payment_turning_paid_after_the_statement_emits_nothing_more(self):
        move = self.make_move()
        self.settle(move)
        move.write({'payment_state': 'paid'})
        move._invoice_paid_hook()
        self.assertEqual(len(self.events()), 1)

    def test_a_zero_total_invoice_is_announced_when_it_is_posted(self):
        move = self.make_move(lines=[self.line(self.crm, 1, price_unit=0)])
        self.assertEqual(move.payment_state, 'paid')
        self.assertEqual(self.data_of(self.only_event())['invoice_id'], move.id)

    def test_two_invoices_paid_together_emit_in_id_order(self):
        first, second = self.make_move(), self.make_move()
        self.env['account.payment.register'].with_context(
            active_model='account.move', active_ids=(second | first).ids,
        ).create({
            'payment_date': '2026-11-01', 'journal_id': self._journal(self.company, 'bank').id, 'group_payment': True,
        }).action_create_payments()
        self.assertEqual([self.data_of(event)['invoice_id'] for event in self.events()], [first.id, second.id])

    # --- what is not announced -------------------------------------------------------------------------

    def test_a_bill_a_credit_note_and_a_draft_emit_nothing(self):
        bill = self.make_move('in_invoice', partner=self.vendor, lines=[
            self.line(self.crm, 2, tax_ids=[Command.set(self.purchase_vat.ids)]),
        ])
        refund = self.make_move('out_refund')
        draft = self.make_move(post=False)
        self.settle(bill)
        self.settle(refund)
        draft._invoice_paid_hook()
        self.assertFalse(self.events())
        self.assertFalse(any((bill | refund | draft).mapped('liwan_paid_announced_at')))

    def test_a_cancelled_invoice_emits_nothing(self):
        move = self.make_move()
        move.button_draft()
        move.button_cancel()
        move._invoice_paid_hook()
        self.assertFalse(move.liwan_paid_announced_at)
        self.assertFalse(self.events())

    # --- nobody listens --------------------------------------------------------------------------------

    def test_a_closed_feature_stores_nothing_but_decides_it_once(self):
        move = self.make_move()
        set_probe_feature(self, key='finance.enabled', enabled=False)
        self.settle(move)
        self.assertFalse(self.events())
        self.assertTrue(move.liwan_paid_announced_at)
        set_probe_feature(self, key='finance.enabled', enabled=True)
        move._invoice_paid_hook()
        self.assertFalse(self.events())

    def test_closed_integrations_store_nothing_but_set_the_flag(self):
        move = self.make_move()
        set_probe_feature(self, key='integrations.enabled', enabled=False)
        self.settle(move)
        self.assertFalse(self.events())
        self.assertTrue(move.liwan_paid_announced_at)

    def test_without_a_subscriber_nothing_is_stored_and_the_flag_is_set(self):
        self.endpoints[self.company].unlink()
        move = self.make_move()
        self.settle(move)
        self.assertFalse(self.events())
        self.assertTrue(move.liwan_paid_announced_at)
        self.subscribe(self.company)
        move._invoice_paid_hook()
        self.assertFalse(self.events())

    # --- transaction and company -----------------------------------------------------------------------

    def test_a_rollback_leaves_neither_the_flag_nor_the_event(self):
        move = self.make_move()
        with self.assertRaises(RuntimeError), self.env.cr.savepoint():
            self.settle(move)
            self.assertEqual(len(self.events()), 1)
            raise RuntimeError(UNDO)
        self.env.invalidate_all()
        self.assertFalse(move.liwan_paid_announced_at)
        self.assertFalse(self.events())
        self.settle(move)
        self.assertEqual(len(self.events()), 1)

    def test_the_event_belongs_to_the_company_of_the_invoice(self):
        mine = self.make_move()
        theirs = self.make_move(company=self.other_company, partner=self.partner)
        self.settle(mine)
        self.settle(theirs)
        self.assertEqual(self.data_of(self.only_event(self.company))['invoice_id'], mine.id)
        self.assertEqual(self.data_of(self.only_event(self.other_company))['invoice_id'], theirs.id)

    def test_the_company_of_the_invoice_wins_over_the_company_of_the_user(self):
        theirs = self.make_move(company=self.other_company, partner=self.partner)
        self.settle(theirs)
        self.env['account.move'].with_company(self.company)._invoice_paid_hook()
        self.assertFalse(self.events(self.company))
        self.assertEqual(len(self.events(self.other_company)), 1)

    # --- the stored fact -------------------------------------------------------------------------------

    def test_a_copy_and_a_reversal_do_not_inherit_the_flag(self):
        move = self.make_move()
        self.settle(move)
        self.assertTrue(move.liwan_paid_announced_at)
        self.assertFalse(move.copy().liwan_paid_announced_at)
        reversal = move._reverse_moves([{'invoice_date': '2026-11-02'}])
        self.assertFalse(reversal.liwan_paid_announced_at)

    def test_the_backfill_marks_history_only_and_is_idempotent(self):
        paid = self.make_move()
        self.settle(paid)
        unpaid = self.make_move()
        for move in paid:
            self.env.cr.execute('UPDATE account_move SET liwan_paid_announced_at = NULL WHERE id = %s', (move.id,))
        self.env.invalidate_all()
        self.run_backfill(version=None)
        self.assertFalse(paid.liwan_paid_announced_at)
        self.run_backfill()
        stamp = paid.liwan_paid_announced_at
        self.assertTrue(stamp)
        self.assertFalse(unpaid.liwan_paid_announced_at)
        self.run_backfill()
        self.assertEqual(paid.liwan_paid_announced_at, stamp)

    # --- reminders -------------------------------------------------------------------------------------

    def test_a_payment_still_cancels_the_queued_payment_reminder(self):
        row = self.env['liwan.finance.settings'].search([('company_id', '=', self.company.id)])
        row.write({'payment_reminders_enabled': True})
        move = self.make_move(invoice_date_due='2026-11-20')
        reminders = self.env['liwan.finance.payment.reminder']
        with patch.object(type(reminders), '_liwan_today', lambda _self, _company: date(2026, 11, 20)), \
                patch.object(type(self.env['ir.cron']), '_commit_progress', return_value=float('inf')):
            reminders._liwan_run_payment_reminders()
        mail = self.env['mail.mail'].search([
            ('model', '=', 'account.move'), ('res_id', '=', move.id), ('liwan_kind', '=', MAIL_KIND),
        ])
        self.assertEqual(mail.state, 'outgoing')
        self.settle(move)
        self.assertEqual(mail.state, 'cancel')
        self.assertEqual(len(self.events()), 1)
