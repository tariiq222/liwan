# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.models import Model
from odoo.tests import tagged

from .write_common import PASSWORD, PAYMENTS, LiwanFinanceWriteCase
from odoo.addons.liwan_finance.models.posting_gate import PostingRefused

TRANSFERS = f'{PAYMENTS}/transfer'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceTransfers(LiwanFinanceWriteCase):
    """Money moved between two of the company's liquidity journals through its transfer account."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.cash = cls._journal(cls.company, 'cash') or cls.env['account.journal'].create({
            'name': 'Petty cash', 'type': 'cash', 'code': 'PCSH', 'company_id': cls.company.id,
        })
        cls.reader = cls.user_with('transfer_reader', ['finance.payments.read'])

    def body(self, **overrides):
        return {'from_journal_id': self.bank.id, 'to_journal_id': self.cash.id, 'amount': 500, 'payment_date': '2026-10-20', **overrides}

    def move(self, amount=500, **overrides):
        result = self.api('POST', TRANSFERS, json=self.body(amount=amount, **overrides))
        self.assertEqual(result.status_code, 201, result.text)
        return result.json()

    def test_a_transfer_posts_two_paired_payments_and_nets_the_transfer_account(self):
        body = self.move(memo='Petty cash top-up')
        out, inn = body['outbound'], body['inbound']
        self.assertEqual((out['payment_type'], out['journal']['id'], out['amount']), ('outbound', self.bank.id, 500))
        self.assertEqual((inn['payment_type'], inn['journal']['id'], inn['amount']), ('inbound', self.cash.id, 500))
        outbound = self.env['account.payment'].browse(out['id'])
        inbound = self.env['account.payment'].browse(inn['id'])
        self.assertEqual(outbound.paired_internal_transfer_payment_id, inbound)
        self.assertEqual(inbound.paired_internal_transfer_payment_id, outbound)
        account = self.company.transfer_account_id
        lines = (outbound | inbound).move_id.line_ids.filtered(lambda line: line.account_id == account)
        self.assertEqual((len(lines), sum(lines.mapped('balance')), all(lines.mapped('reconciled'))), (2, 0, True))

    def test_the_same_or_a_non_liquidity_journal_is_refused(self):
        same = self.api('POST', TRANSFERS, json=self.body(to_journal_id=self.bank.id))
        self.assert_refusal(same, 422, 'invalid')
        sales = self._journal(self.company, 'sale')
        result = self.api('POST', TRANSFERS, json=self.body(to_journal_id=sales.id))
        self.assertEqual((result.status_code, result.json()['field']), (422, 'to_journal_id'))
        foreign = self.api('POST', TRANSFERS, json=self.body(to_journal_id=self.other_bank.id))
        self.assertEqual((foreign.status_code, foreign.json()['field']), (422, 'to_journal_id'))

    def test_a_company_without_a_transfer_account_is_refused(self):
        self.company.transfer_account_id = False
        self.assert_refusal(self.api('POST', TRANSFERS, json=self.body()), 422, 'transfer_account_missing')

    def test_an_amount_must_be_positive(self):
        for amount in (0, -5, 'x'):
            self.assertEqual(self.api('POST', TRANSFERS, json=self.body(amount=amount)).status_code, 422, amount)

    def test_a_reader_cannot_transfer(self):
        self.authenticate('transfer_reader', PASSWORD)
        self.assert_refusal(self.api('POST', TRANSFERS, json=self.body()), 403, 'forbidden')

    def test_cancelling_one_leg_cancels_both_and_returns_the_transfer_account_to_zero(self):
        body = self.move()
        out_id, in_id = body['outbound']['id'], body['inbound']['id']
        cancelled = self.api('POST', f"{PAYMENTS}/{out_id}/cancel", json={})
        self.assertEqual(cancelled.status_code, 200, cancelled.text)
        self.assertEqual(cancelled.json()['state'], 'canceled')
        self.assertEqual(set(self.env['account.payment'].browse([out_id, in_id]).mapped('state')), {'canceled'})
        account = self.company.transfer_account_id
        posted = self.env['account.move.line'].search([
            ('account_id', '=', account.id), ('parent_state', '=', 'posted'),
        ])
        self.assertEqual(sum(posted.mapped('balance')), 0)
        # Both legs are final: the other one is not cancelled a second time.
        self.assert_refusal(self.api('POST', f"{PAYMENTS}/{in_id}/cancel", json={}), 422, 'invalid_state')

    def test_cancelling_a_payment_of_no_transfer_leaves_the_other_payment_posted(self):
        body = self.move()
        standalone = self.api('POST', f'{PAYMENTS}/standalone', json={
            'partner_id': self.env['res.partner'].create({
                'name': 'Transfer bystander', 'liwan_party': True, 'company_id': self.company.id,
            }).id,
            'amount': 100, 'payment_date': '2026-10-20', 'journal_id': self.bank.id, 'payment_type': 'outbound',
        })
        self.assertEqual(standalone.status_code, 201, standalone.text)
        cancelled = self.api('POST', f"{PAYMENTS}/{standalone.json()['id']}/cancel", json={})
        self.assertEqual((cancelled.status_code, cancelled.json()['state']), (200, 'canceled'))
        self.assertTrue(self.env['account.payment'].search_count([
            ('id', 'in', (body['outbound']['id'], body['inbound']['id'])), ('state', '=', 'in_process'),
        ]) == 2)

    def test_a_transfer_is_audited_once_per_leg(self):
        events = self.env['liwan.finance.audit.event']
        before = set(events.search([]).ids)
        self.move()
        new = events.search([('id', 'not in', list(before))])
        self.assertEqual(new.mapped('action'), ['transfer_created'] * 2)

    def test_a_locked_period_is_refused_before_either_leg_is_posted(self):
        self.company.fiscalyear_lock_date = '2026-10-31'
        before = self.env['account.payment'].search_count([])
        result = self.api('POST', TRANSFERS, json=self.body())
        self.assert_refusal(result, 422, 'period_locked')
        self.assertEqual(self.env['account.payment'].search_count([]), before)

    def cancelled_transfer(self, amount=500):
        """``(outbound, inbound)`` of a transfer cancelled through the route."""
        body = self.move(amount=amount)
        out_id, in_id = body['outbound']['id'], body['inbound']['id']
        self.assertEqual(self.api('POST', f"{PAYMENTS}/{out_id}/cancel", json={}).status_code, 200)
        return self.env['account.payment'].browse([out_id, in_id])

    def draft_transfer(self, amount=500):
        """The legs of a transfer cancelled and reset to draft through the routes."""
        legs = self.cancelled_transfer(amount)
        self.assertEqual(self.api('POST', f"{PAYMENTS}/{legs[0].id}/reset-to-draft", json={}).status_code, 200)
        legs.invalidate_recordset()
        self.assertEqual(set(legs.mapped('state')), {'draft'})
        return legs

    def transfer_account_lines(self, legs):
        account = self.company.transfer_account_id
        return legs.move_id.line_ids.filtered(lambda line: line.account_id == account)

    def test_inbound_backing_move_edits_fence_the_outbound_payment_and_freeze_with_it(self):
        outbound, inbound = self.draft_transfer()
        move = inbound.move_id
        line = move.line_ids[0]
        revision = outbound.liwan_control_revision
        move.write({'ref': 'Transfer edit'})
        self.assertGreater(outbound.liwan_control_revision, revision)
        revision = outbound.liwan_control_revision
        line.write({'name': 'Transfer line'})
        self.assertGreater(outbound.liwan_control_revision, revision)
        reviewer = self.user_with('transfer_approver', ['finance.payments.read', 'finance.approvals.review'])
        settings = '/api/v1/finance/settings'
        current = self.api('GET', settings).json()
        enabled = self.api('PATCH', settings, json={
            'revision': current['revision'], 'modules': {'approvals': True}, 'payment_posting_mode': 'draft_then_post',
        })
        self.assertEqual(enabled.status_code, 200, enabled.text)
        created = self.api('POST', '/api/v1/finance/approval-processes/payment/default', json={'revision': enabled.json()['revision']})
        self.assertEqual(created.status_code, 201, created.text)
        configured = self.api('PATCH', settings, json={
            'revision': self.api('GET', settings).json()['revision'], 'policy': {'payment': {'approval': 'always'}},
        })
        self.assertEqual(configured.status_code, 200, configured.text)
        path = f'{PAYMENTS}/{outbound.id}/approval'
        result = self.api('POST', f'{path}/submit', json={'document_revision': outbound.liwan_control_revision})
        self.assertEqual(result.status_code, 201, result.text)
        for status in ('pending', 'approved'):
            with self.subTest(status=status):
                approval = result.json()['approval']
                self.assertEqual(approval['status'], status)
                for doc, vals in ((move, {'ref': 'Changed'}), (line, {'name': 'Changed'})):
                    with self.assertRaises(PostingRefused) as caught, self.env.cr.savepoint():
                        doc.write(vals)
                    self.assertEqual(caught.exception.code, 'approval_frozen')
                if status == 'pending':
                    self.authenticate(reviewer.login, PASSWORD)
                    result = self.api('POST', f'{path}/approve', json={k: approval[k] for k in ('request_id', 'revision')})
                    self.assertEqual(result.status_code, 200, result.text)

    def assert_refusal(self, result, status, code, field=None):
        """``assertRefused`` that reports an unexpected success by its status, not as a missing ``code`` key."""
        self.assertEqual(result.status_code, status, result.text)
        self.assertRefused(result, status, code, field)

    def assert_unchanged(self, legs, state):
        legs.invalidate_recordset()
        self.assertEqual(set(legs.mapped('state')), {state})
        self.assertEqual(set(legs.move_id.mapped('state')), {'cancel' if state == 'canceled' else 'posted'})

    def test_resetting_either_leg_to_draft_resets_both_and_leaves_no_posted_imbalance(self):
        for index, leg_name in enumerate(('outbound', 'inbound')):
            with self.subTest(reset_from=leg_name):
                legs = self.cancelled_transfer(amount=500 + index)
                leg = legs[index]
                events = self.env['liwan.finance.audit.event']
                before = set(events.search([]).ids)
                reset = self.api('POST', f"{PAYMENTS}/{leg.id}/reset-to-draft", json={})
                self.assertEqual((reset.status_code, reset.json()['id'], reset.json()['state']), (200, leg.id, 'draft'), reset.text)
                legs.invalidate_recordset()
                self.assertEqual(set(legs.mapped('state')), {'draft'})
                self.assertEqual(set(legs.move_id.mapped('state')), {'draft'})
                posted = self.env['account.move.line'].search([
                    ('account_id', '=', self.company.transfer_account_id.id), ('parent_state', '=', 'posted'),
                ])
                self.assertEqual((len(posted), sum(posted.mapped('balance'))), (0, 0))
                new = events.search([('id', 'not in', list(before))])
                self.assertEqual(sorted(new.mapped('action')), ['payment_reset_to_draft'] * 2)
                # Both legs are drafts now: neither is reset a second time.
                self.assert_refusal(self.api('POST', f"{PAYMENTS}/{legs[1 - index].id}/reset-to-draft", json={}), 422, 'invalid_state')

    def test_a_cancelled_leg_cannot_be_reset_independently(self):
        legs = self.cancelled_transfer()
        with self.assertRaises(UserError):
            legs[1].action_draft()
        self.assert_unchanged(legs, 'canceled')

    def test_a_period_lock_on_one_leg_refuses_the_reset_of_both(self):
        legs = self.cancelled_transfer()
        outbound, inbound = legs
        Model.write(inbound, {'date': '2026-09-15'})  # malformed legacy pair
        self.company.fiscalyear_lock_date = '2026-09-30'
        self.assert_refusal(self.api('POST', f"{PAYMENTS}/{outbound.id}/reset-to-draft", json={}), 422, 'period_locked', 'date')
        self.assert_unchanged(legs, 'canceled')

    def test_a_refusal_of_the_second_leg_rolls_the_first_leg_back(self):
        legs = self.cancelled_transfer()
        outbound, inbound = legs
        drafted = []
        original = type(outbound).action_draft

        def draft_then_refuse(payments):
            if drafted:
                message = 'the second leg refuses'
                raise UserError(message)
            drafted.append(payments.ids)
            return original(payments)

        with patch.object(type(outbound), 'action_draft', draft_then_refuse):
            self.assert_refusal(self.api('POST', f"{PAYMENTS}/{inbound.id}/reset-to-draft", json={}), 422, 'invalid')
        self.assertEqual(len(drafted), 1)
        self.assert_unchanged(legs, 'canceled')

    def test_a_pair_that_is_not_a_visible_transfer_of_the_same_company_is_refused(self):
        legs = self.cancelled_transfer()
        outbound = legs[0]
        with self.assertRaises(UserError):
            outbound.paired_internal_transfer_payment_id = self.other_payment
        Model.write(outbound, {'paired_internal_transfer_payment_id': self.other_payment.id})  # malformed legacy pair
        for action in ('reset-to-draft', 'cancel'):
            with self.subTest(action=action):
                self.assert_refusal(self.api('POST', f"{PAYMENTS}/{outbound.id}/{action}", json={}), 422, 'invalid')
        self.assert_unchanged(legs, 'canceled')

    # --- posting a transfer again -----------------------------------------------------------------------

    def test_posting_either_draft_leg_posts_both_and_reconciles_the_transfer_account(self):
        for index, leg_name in enumerate(('outbound', 'inbound')):
            with self.subTest(post_from=leg_name):
                legs = self.draft_transfer(amount=600 + index)
                leg = legs[index]
                events = self.env['liwan.finance.audit.event']
                before = set(events.search([]).ids)
                posted = self.api('POST', f"{PAYMENTS}/{leg.id}/post", json={})
                self.assertEqual(posted.status_code, 200, posted.text)
                self.assertEqual(posted.json()['id'], leg.id)
                legs.invalidate_recordset()
                self.assertEqual(set(legs.mapped('state')), {'in_process'})
                self.assertEqual(set(legs.move_id.mapped('state')), {'posted'})
                lines = self.transfer_account_lines(legs)
                self.assertEqual((len(lines), sum(lines.mapped('balance')), all(lines.mapped('reconciled'))), (2, 0, True))
                unmatched = self.env['account.move.line'].search([
                    ('account_id', '=', self.company.transfer_account_id.id),
                    ('parent_state', '=', 'posted'), ('reconciled', '=', False),
                ])
                self.assertFalse(unmatched)
                new = events.search([('id', 'not in', list(before))])
                self.assertEqual(sorted(new.mapped('action')), ['payment_posted'] * 2)
                self.assertEqual(set(new.mapped('res_id')), set(legs.ids))
                # Both legs are posted: neither is posted a second time.
                for replay in legs:
                    self.assert_refusal(self.api('POST', f"{PAYMENTS}/{replay.id}/post", json={}), 422, 'not_draft')

    def test_a_later_change_of_the_transfer_account_does_not_redirect_a_reposted_transfer(self):
        legs = self.draft_transfer()
        original = self.company.transfer_account_id
        self.company.transfer_account_id = self.env['account.account'].create({
            'name': 'Cash in transit 2', 'code': '100098', 'account_type': 'asset_current', 'reconcile': True,
            'company_ids': [(6, 0, self.company.ids)],
        })
        self.assertEqual(self.api('POST', f"{PAYMENTS}/{legs[1].id}/post", json={}).status_code, 200)
        legs.invalidate_recordset()
        lines = legs.move_id.line_ids.filtered(lambda line: line.account_id == original)
        self.assertEqual((len(lines), sum(lines.mapped('balance')), all(lines.mapped('reconciled'))), (2, 0, True))
        self.assertFalse(legs.move_id.line_ids.filtered(lambda line: line.account_id == self.company.transfer_account_id))

    def test_a_paired_draft_leg_is_not_editable(self):
        legs = self.draft_transfer()
        for leg in legs:
            with self.subTest(leg=leg.payment_type):
                shown = next(item for item in self.api('GET', PAYMENTS).json()['items'] if item['id'] == leg.id)
                self.assertEqual(set(shown['allowed_actions']), {'cancel', 'post'})
                self.assert_refusal(self.api('PATCH', f"{PAYMENTS}/{leg.id}", json={'amount': 40}), 422, 'transfer_leg')
        legs.invalidate_recordset()
        self.assertEqual(set(legs.mapped('amount')), {500})

    def test_a_split_pair_is_not_posted_and_nothing_changes(self):
        legs = self.draft_transfer()
        outbound, inbound = legs
        with self.assertRaises(UserError):
            inbound.action_post()
        Model.write(inbound, {'state': 'in_process'})  # malformed legacy pair
        self.assert_refusal(self.api('POST', f"{PAYMENTS}/{outbound.id}/post", json={}), 422, 'not_draft')
        self.assert_refusal(self.api('POST', f"{PAYMENTS}/{inbound.id}/post", json={}), 422, 'not_draft')
        outbound.invalidate_recordset()
        inbound.invalidate_recordset()
        self.assertEqual((outbound.state, inbound.state), ('draft', 'in_process'))
        self.assertEqual((outbound.move_id.state, inbound.move_id.state), ('draft', 'draft'))

    def test_a_period_lock_on_one_leg_refuses_the_post_of_both(self):
        legs = self.draft_transfer()
        outbound, inbound = legs
        with self.assertRaises(UserError):
            inbound.date = '2026-09-15'
        Model.write(inbound, {'date': '2026-09-15'})
        self.company.fiscalyear_lock_date = '2026-09-30'
        self.assert_refusal(self.api('POST', f"{PAYMENTS}/{outbound.id}/post", json={}), 422, 'period_locked', 'date')
        legs.invalidate_recordset()
        self.assertEqual(set(legs.mapped('state')), {'draft'})
        self.assertEqual(set(legs.move_id.mapped('state')), {'draft'})

    def test_a_refusal_after_the_legs_are_posted_rolls_both_back(self):
        legs = self.draft_transfer()
        posted = []
        original = type(legs).action_post

        def post_then_refuse(payments):
            result = original(payments)
            posted.extend(payments.ids)
            if len(posted) >= 2:
                message = 'the second leg refuses'
                raise UserError(message)
            return result

        with patch.object(type(legs), 'action_post', post_then_refuse):
            self.assert_refusal(self.api('POST', f"{PAYMENTS}/{legs[0].id}/post", json={}), 422, 'invalid')
        self.assertTrue(posted)
        legs.invalidate_recordset()
        self.assertEqual(set(legs.mapped('state')), {'draft'})
        self.assertEqual(set(legs.move_id.mapped('state')), {'draft'})

    def test_a_failed_reconciliation_does_not_report_the_post_as_successful(self):
        legs = self.draft_transfer()

        def refuse(lines):
            message = 'the transfer items do not reconcile'
            raise UserError(message)

        with patch.object(type(self.env['account.move.line']), 'reconcile', refuse):
            self.assert_refusal(self.api('POST', f"{PAYMENTS}/{legs[1].id}/post", json={}), 422, 'invalid')
        legs.invalidate_recordset()
        self.assertEqual(set(legs.mapped('state')), {'draft'})
        self.assertEqual(set(legs.move_id.mapped('state')), {'draft'})
