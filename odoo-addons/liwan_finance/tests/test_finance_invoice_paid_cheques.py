# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""``finance.invoice.paid`` for an invoice settled by a cheque: announced when the bank collects it, never before."""
from datetime import timedelta

from odoo import Command, fields
from odoo.tests import new_test_user, tagged

from .cheque_common import DAY, DEPOSITS, ChequeCase
from .oca_common import BANK, BANK_LINES
from .paid_event_common import BACKFILL, UNMARK, PaidEventMixin
from .write_common import PASSWORD
from odoo.addons.liwan_finance.models.account_payment_cheque import cheque_method
from odoo.addons.liwan_finance.models.invoice_paid_event import EVENT_TYPE
from odoo.addons.liwan_integrations_sa.models.constants import DELIVERY_RETENTION


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceInvoicePaidCheques(PaidEventMixin, ChequeCase):

    # --- helpers ---------------------------------------------------------------------------------------

    def record(self, *moves, amount=None, number='C-1'):
        """A received cheque of ``amount`` (the open amount by default) registered on ``moves``."""
        cheque = self.invoice_cheque(
            moves[0], self.receiving, amount=sum(move.amount_residual for move in moves) if amount is None else amount,
            invoice_ids=[move.id for move in moves], cheque_number=number, cheque_bank_name='Drawer Bank',
        )
        return self.env['account.payment'].browse(cheque['id'])

    def validated_deposit(self, *cheques):
        batch = self.deposit(*({'id': cheque.id} for cheque in cheques))
        self.answer('POST', f'{DEPOSITS}/{batch["id"]}/validate', {})
        return self.env['account.check.deposit'].browse(batch['id'])

    def bank_match(self, line, amount=None):
        """Match ``amount`` of the open transit ``line`` with money received at the bank."""
        amount = line.balance if amount is None else amount
        entry = self.env['account.move'].with_company(line.company_id).create({
            'journal_id': self.bank.id, 'date': DAY, 'line_ids': [
                Command.create({'account_id': line.account_id.id, 'credit': amount, 'name': 'bank match'}),
                Command.create({'account_id': self.bank.default_account_id.id, 'debit': amount, 'name': 'bank match'}),
            ],
        })
        entry.action_post()
        (line | entry.line_ids.filtered(lambda item: item.account_id == line.account_id)).reconcile()

    def transit(self, cheque):
        return cheque._seek_for_lines()[0]

    def branch_invoice(self):
        """A subscribed branch and its posted invoice of 500 on the journal, accounts and product of the parent."""
        branch = self.env['res.company'].create({'name': 'Paid Cheque Branch', 'parent_id': self.company.id})
        self.subscribe(branch)
        accounts = self.env['account.account'].search([('company_ids', 'in', self.company.ids)])
        self.customer.with_company(branch).property_account_receivable_id = (
            self.customer.with_company(self.company).property_account_receivable_id
        )
        self.crm.company_id = self.company
        income = accounts.filtered(lambda account: account.account_type == 'income')[:1]
        # Recorded in the parent's journal by name, as a branch invoice could be before it took its branch's own one.
        move = self.make_move(
            company=branch, lines=[self.line(self.crm, 5, account_id=income.id)], journal_id=self._journal(self.company, 'sale').id,
        )
        self.assertEqual((move.company_id, move.journal_id.company_id), (branch, self.company))
        return branch, move

    def allocate(self, move, cheque):
        (move.line_ids | cheque.move_id.line_ids).filtered(
            lambda line: line.account_id.account_type == 'asset_receivable',
        ).reconcile()

    def assertWaiting(self, *moves):  # noqa: N802
        self.assertFalse(self.events())
        self.assertFalse(any(move.liwan_paid_announced_at for move in moves))
        self.assertFalse(self.announcements(self.env['account.move'].union(*moves)))

    def announced(self):
        return [self.data_of(event)['invoice_id'] for event in self.events()]

    # --- one cheque ------------------------------------------------------------------------------------

    def test_recording_and_depositing_a_cheque_announce_nothing(self):
        move = self.make_move()
        cheque = self.record(move)
        self.assertEqual((move.payment_state, cheque._liwan_cheque_status()), ('paid', 'in_hand'))
        self.assertWaiting(move)
        batch = self.deposit({'id': cheque.id})
        self.assertWaiting(move)
        self.answer('POST', f'{DEPOSITS}/{batch["id"]}/validate', {})
        self.assertEqual(cheque._liwan_cheque_status(), 'deposited')
        self.assertWaiting(move)
        self.answer('POST', f'{DEPOSITS}/{batch["id"]}/reset-to-draft', {})
        self.assertWaiting(move)

    def test_matching_the_cheque_at_the_bank_announces_it_once(self):
        move = self.make_move()
        cheque = self.record(move)
        self.bank_match(self.transit(cheque))
        self.assertEqual(cheque._liwan_cheque_status(), 'cleared')
        self.assertEqual(self.announced(), [move.id])
        self.assertEqual(self.quantities(), [('APP-CRM', 2)])
        self.assertTrue(move.liwan_paid_announced_at)
        self.assertEqual(self.announcements(move).announced_at, move.liwan_paid_announced_at)

    def test_matching_the_deposit_announces_every_invoice_of_its_cheques(self):
        first, second = self.make_move(), self.make_move()
        deposit = self.validated_deposit(self.record(second, number='C-2'), self.record(first))
        self.bank_match(deposit._liwan_deposit_counterpart())
        self.assertEqual(self.announced(), [first.id, second.id])

    def test_a_partly_matched_deposit_announces_nothing_until_the_rest_is_matched(self):
        first, second = self.make_move(), self.make_move()
        counterpart = self.validated_deposit(self.record(first), self.record(second, number='C-2'))._liwan_deposit_counterpart()
        self.bank_match(counterpart, 200)
        self.assertWaiting(first, second)
        self.bank_match(counterpart, 200)
        self.assertEqual(self.announced(), [first.id, second.id])

    def test_a_closed_cheques_section_still_waits_for_the_collection(self):
        move = self.make_move()
        cheque = self.record(move)
        self.settings.write({'module_cheques': False})
        move._invoice_paid_hook()
        self.assertWaiting(move)
        self.bank_match(self.transit(cheque))
        self.assertEqual(self.announced(), [move.id])

    def test_a_collection_undone_and_repeated_announces_nothing_more(self):
        move = self.make_move()
        cheque = self.record(move)
        self.bank_match(self.transit(cheque))
        self.transit(cheque).remove_move_reconcile()
        self.assertEqual(cheque._liwan_cheque_status(), 'in_hand')
        self.bank_match(self.transit(cheque))
        self.assertEqual(self.announced(), [move.id])

    def test_a_collected_cheque_allocated_later_announces_the_invoice(self):
        move = self.make_move()
        cheque = self.env['account.payment'].browse(self.cheque(partner_id=self.customer.id, amount=200)['id'])
        self.bank_match(self.transit(cheque))
        self.assertWaiting(move)
        self.allocate(move, cheque)
        self.assertEqual(self.announced(), [move.id])

    # --- bounce ----------------------------------------------------------------------------------------

    def test_a_bounce_in_hand_or_after_the_deposit_announces_nothing(self):
        in_hand, deposited = self.make_move(), self.make_move()
        self.return_cheque({'id': self.record(in_hand).id})
        cheque = self.record(deposited, number='C-2')
        self.validated_deposit(cheque)
        self.return_cheque({'id': cheque.id})
        self.assertEqual((in_hand.payment_state, deposited.payment_state), ('not_paid', 'not_paid'))
        self.assertWaiting(in_hand, deposited)

    def test_a_deposit_cleared_after_one_of_its_cheques_bounced_announces_the_others(self):
        kept, returned = self.make_move(), self.make_move()
        cheque = self.record(returned, number='C-2')
        deposit = self.validated_deposit(self.record(kept), cheque)
        self.return_cheque({'id': cheque.id})
        self.bank_match(deposit._liwan_deposit_counterpart())
        self.assertEqual(self.announced(), [kept.id])
        self.assertFalse(returned.liwan_paid_announced_at)

    def test_a_bounced_cheque_replaced_by_a_card_payment_is_announced(self):
        move = self.make_move()
        self.return_cheque({'id': self.record(move).id})
        self.assertWaiting(move)
        self.settle(move)
        self.assertEqual(self.announced(), [move.id])

    # --- more than one payment -------------------------------------------------------------------------

    def test_a_cheque_collected_before_the_card_payment_waits_for_it(self):
        move = self.make_move()
        self.bank_match(self.transit(self.record(move, amount=150)))
        self.assertEqual(move.payment_state, 'partial')
        self.assertWaiting(move)
        self.settle(move)
        self.assertEqual(self.announced(), [move.id])

    def test_a_card_payment_before_the_collection_waits_for_the_cheque(self):
        move = self.make_move()
        cheque = self.record(move, amount=150)
        self.settle(move)
        self.assertEqual(move.payment_state, 'paid')
        self.assertWaiting(move)
        self.bank_match(self.transit(cheque))
        self.assertEqual(self.announced(), [move.id])

    def test_two_cheques_announce_the_invoice_with_the_last_one(self):
        move = self.make_move()
        first, second = self.record(move, amount=50), self.record(move, number='C-2')
        self.bank_match(self.transit(second))
        self.assertWaiting(move)
        self.bank_match(self.transit(first))
        self.assertEqual(self.announced(), [move.id])

    def test_one_cheque_over_two_invoices_announces_both(self):
        first, second = self.make_move(), self.make_move()
        cheque = self.record(second, first)
        self.assertWaiting(first, second)
        self.bank_match(self.transit(cheque))
        self.assertEqual(self.announced(), [first.id, second.id])

    # --- credit notes ----------------------------------------------------------------------------------

    def test_a_note_between_recording_and_collection_lowers_the_quantity(self):
        move = self.make_move(lines=[self.line(self.crm, 5)])
        cheque = self.record(move)
        note = self.credit_note(move, [self.line(self.crm, 2)])
        self.assertEqual(note.payment_state, 'not_paid')  # nothing is open on the invoice: the note stays unallocated
        self.assertWaiting(move)
        self.bank_match(self.transit(cheque))
        self.assertEqual(self.quantities(), [('APP-CRM', 3)])

    def test_a_note_completing_the_settlement_of_an_uncollected_cheque_waits_for_it(self):
        move = self.make_move(lines=[self.line(self.crm, 5)])
        cheque = self.record(move, amount=300)
        self.credit_note(move, [self.line(self.crm, 2)])
        self.assertEqual(move.payment_state, 'paid')
        self.assertWaiting(move)
        self.bank_match(self.transit(cheque))
        self.assertEqual(self.quantities(), [('APP-CRM', 3)])

    # --- who matches the bank --------------------------------------------------------------------------

    def bank_line(self, journal, amount):
        statement = self.answer('POST', BANK, {
            'journal_id': journal.id, 'date': '2026-10-31', 'balance_start': 0, 'balance_end_real': amount,
            'lines': [{'date': '2026-10-31', 'payment_ref': 'Cheque collected', 'amount': amount}],
        }, status=201)
        return f'{BANK_LINES}/{statement["lines"][0]["id"]}/reconcile'

    def test_a_user_who_only_matches_the_bank_announces_it(self):
        direct, deposited = self.make_move(), self.make_move()
        cheque = self.record(direct)
        counterpart = self.validated_deposit(self.record(deposited, number='C-2'))._liwan_deposit_counterpart()
        clerk = self.user_with('paid_event_bank_clerk', ['finance.bank.manage', 'finance.bank.read'])
        self.authenticate(clerk.login, PASSWORD)
        self.answer('POST', self.bank_line(self.bank, 200), {'move_line_ids': self.transit(cheque).ids})
        self.assertEqual(self.announced(), [direct.id])
        self.answer('POST', self.bank_line(self.bank, 200), {'move_line_ids': counterpart.ids})
        self.assertEqual(self.announced(), [direct.id, deposited.id])

    def test_a_branch_user_matching_the_bank_announces_an_invoice_that_uses_the_records_of_the_parent(self):
        branch, move = self.branch_invoice()
        self.env['liwan.finance.settings']._liwan_ensure(branch).write({'module_cheques': True})
        receiving = self.env['account.journal'].with_company(branch)._liwan_setup_cheque_journal()
        bank = self.env['account.journal'].with_company(branch).create({
            'name': 'Paid Cheque Branch Bank', 'code': 'PCBB', 'type': 'bank', 'company_id': branch.id,
        })
        cheque = self.env['account.payment'].with_company(branch).create({
            'liwan_is_cheque': True, 'liwan_cheque_number': 'BR-1', 'liwan_cheque_bank_name': 'Drawer Bank', 'amount': 500,
            'date': DAY, 'journal_id': receiving.id, 'partner_id': self.customer.id, 'payment_type': 'inbound',
            'partner_type': 'customer', 'payment_method_line_id': cheque_method(receiving, 'inbound').id,
        })
        cheque.action_post()
        self.allocate(move, cheque)
        self.assertEqual(move.payment_state, 'paid')
        self.assertFalse(self.events(branch))
        clerk = new_test_user(
            self.env, login='paid_event_branch_clerk', password=PASSWORD, name='Branch clerk', groups='liwan_core.group_employee',
            company_id=branch.id, company_ids=[Command.set(branch.ids)],
        )
        self.env['liwan.access.service']._liwan_replace_assignments(clerk, [
            {'role_id': self.env.ref('liwan_finance.role_finance_manager').id, 'company_id': branch.id},
        ])
        self.authenticate(clerk.login, PASSWORD)
        self.answer('POST', self.bank_line(bank, 500), {'move_line_ids': self.transit(cheque).ids})
        self.assertEqual(self.data_of(self.only_event(branch))['lines'], [{'product_code': 'APP-CRM', 'quantity': 5}])
        self.assertFalse(self.events(self.company))

    def test_a_user_of_the_parent_collecting_a_cheque_announces_the_branch_invoice_it_settles(self):
        """The clerk holds nothing in the branch: neither its invoice nor its company may refuse the bank match."""
        branch, move = self.branch_invoice()
        cheque = self.env['account.payment'].browse(self.cheque(partner_id=self.customer.id, amount=500)['id'])
        self.allocate(move, cheque)
        counterpart = self.validated_deposit(cheque)._liwan_deposit_counterpart()
        self.assertEqual(move.payment_state, 'paid')
        self.assertFalse(self.events(branch))
        clerk = self.user_with('paid_event_parent_clerk', ['finance.bank.manage', 'finance.bank.read'])
        self.authenticate(clerk.login, PASSWORD)
        self.answer('POST', self.bank_line(self.bank, 500), {'move_line_ids': counterpart.ids})
        self.assertEqual(self.data_of(self.only_event(branch))['invoice_id'], move.id)
        self.assertFalse(self.events(self.company))

    # --- history ---------------------------------------------------------------------------------------

    def test_the_upgrade_leaves_an_invoice_that_waits_for_its_cheque_and_is_idempotent(self):
        in_hand, deposited, collected, paid = (self.make_move() for _index in range(4))
        cheque = self.record(in_hand)
        self.validated_deposit(self.record(deposited, number='C-2'))
        self.bank_match(self.transit(self.record(collected, number='C-3')))
        self.settle(paid)
        self.unannounce(collected | paid)
        moves = in_hand | deposited | collected | paid
        self.run_migration(BACKFILL)
        self.assertEqual(len(moves.filtered('liwan_paid_announced_at')), 4)
        self.run_migration(UNMARK)
        self.assertEqual(moves.filtered('liwan_paid_announced_at'), collected | paid)
        stamps = moves.mapped('liwan_paid_announced_at')
        self.run_migration(UNMARK)
        self.assertEqual(moves.mapped('liwan_paid_announced_at'), stamps)
        before = len(self.events())
        self.bank_match(self.transit(cheque))
        self.assertEqual(self.announced()[before:], [in_hand.id])

    def test_the_upgrade_keeps_the_mark_of_a_waiting_invoice_whose_event_is_in_the_outbox(self):
        sent, unsent = self.make_move(), self.make_move()
        cheque = self.record(sent)
        self.record(unsent, number='C-2')
        # ``19.0.1.26.0`` as released sent the event when the cheque was recorded.
        events = self.env['liwan.integration.event'].with_company(sent.company_id)
        events._liwan_emit(EVENT_TYPE, sent._liwan_paid_event_data(), sent.commercial_partner_id)
        self.assertEqual(self.announced(), [sent.id])
        self.run_backfill()
        self.assertTrue(sent.liwan_paid_announced_at)
        self.assertFalse(unsent.liwan_paid_announced_at)
        self.bank_match(self.transit(cheque))
        self.assertEqual(self.announced(), [sent.id])

    def test_the_upgrade_keeps_a_mark_older_than_the_outbox(self):
        """Its event may have been sent and purged, so its absence proves nothing."""
        waiting, recent = (self.make_move() for _index in range(2))
        cheque = self.record(waiting)
        self.record(recent, number='C-2')
        self.run_migration(BACKFILL)
        now = fields.Datetime.now()
        waiting.write({'liwan_paid_announced_at': now - DELIVERY_RETENTION - timedelta(hours=1)})
        recent.write({'liwan_paid_announced_at': now - DELIVERY_RETENTION + timedelta(hours=1)})
        self.run_migration(UNMARK)
        self.assertEqual((waiting | recent).filtered('liwan_paid_announced_at'), waiting)
        self.bank_match(self.transit(cheque))
        self.assertFalse(self.events())
