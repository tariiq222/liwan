# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Down payments by percent and by amount, the final invoice that deducts them, and their refusals."""
from odoo import Command
from odoo.tests import tagged

from .common import INVOICES, SalesFinanceCase


@tagged('post_install', '-at_install', 'liwan')
class TestDownPayments(SalesFinanceCase):

    def pay(self, user, order, body, expect=200):
        return self.invoice_order(user, order, body, expect=expect)

    def refused(self, body, code, field=None, order=None):
        order = order or self.confirmed(lines=[self.line(quantity=2)])
        response = self.pay(self.biller, order, body, expect=422)
        self.assertEqual((response['code'], response.get('field')), (code, field), response)
        self.assertFalse(self.env['sale.order'].browse(order.id).invoice_ids)
        return response

    def test_a_down_payment_by_percent_invoices_that_share_of_the_total(self):
        for mode in ('saas', 'non_saas'):
            with self.subTest(mode=mode):
                self.set_mode(mode)
                order = self.confirmed(lines=[self.line(quantity=2, discount=10)])
                block = self.pay(self.biller, order, {'method': 'percent', 'percent': 30})['invoicing']
                share = round(order.amount_total * 0.3, 2)
                self.assertEqual((block['invoices'][0]['kind'], block['invoices'][0]['amount_total']), ('down_payment', share))
                self.assertEqual(
                    (block['status'], block['amount_drafted'], block['amount_to_invoice']),
                    ('partial', share, round(order.amount_total - share, 2)),
                )
                self.assertTrue(block['can_invoice'] and block['can_down_payment'])
                invoice = self.env['account.move'].browse(block['invoices'][0]['id'])
                self.assertEqual((invoice.state, invoice.amount_total), ('draft', share))
                self.assertEqual(len(invoice.invoice_line_ids.filtered('is_downpayment')), 1)

    def test_a_down_payment_by_amount_is_the_taxed_total_typed(self):
        order = self.confirmed(lines=[self.line(quantity=2)])
        block = self.pay(self.biller, order, {'method': 'amount', 'amount': 57.5})['invoicing']
        self.assertEqual((block['invoices'][0]['kind'], block['invoices'][0]['amount_total']), ('down_payment', 57.5))
        self.assertEqual(block['amount_to_invoice'], round(order.amount_total - 57.5, 2))

    def test_the_final_invoice_deducts_the_down_payments_once_they_are_posted(self):
        order = self.confirmed(lines=[self.line(quantity=2, discount=10)])
        first = self.pay(self.biller, order, {'method': 'percent', 'percent': 30})['invoicing']['invoices'][0]['id']
        second = self.pay(self.biller, order, {'method': 'amount', 'amount': 50})['invoicing']['invoices'][0]['id']
        self.post_invoice(first)
        self.post_invoice(second)
        block = self.shape(self.biller, order)['invoicing']
        self.assertEqual((block['amount_invoiced'], block['amount_to_invoice'], block['status']), (104.0, 76.0, 'partial'))
        final = self.pay(self.biller, order, {'method': 'order'})['invoicing']
        self.assertEqual((final['status'], final['amount_to_invoice'], final['amount_drafted']), ('invoiced', 0.0, 76.0))
        newest = final['invoices'][0]
        self.assertEqual((newest['kind'], newest['amount_total']), ('invoice', 76.0))
        self.assertEqual(sorted(invoice['kind'] for invoice in final['invoices']), ['down_payment', 'down_payment', 'invoice'])
        invoice = self.env['account.move'].browse(newest['id'])
        self.assertEqual(invoice.amount_total, 76.0)
        self.assertEqual(len(invoice.invoice_line_ids.filtered('is_downpayment')), 2)
        self.post_invoice(newest['id'])
        done = self.shape(self.biller, order)['invoicing']
        self.assertEqual((done['amount_invoiced'], done['amount_to_invoice'], done['status']), (order.amount_total, 0.0, 'invoiced'))

    def test_down_payments_that_would_pass_what_is_left_are_refused(self):
        order = self.confirmed(lines=[self.line(quantity=2)])
        self.pay(self.biller, order, {'method': 'percent', 'percent': 60})
        too_much = self.pay(self.biller, order, {'method': 'percent', 'percent': 60}, expect=422)
        self.assertEqual((too_much['code'], too_much['field']), ('invalid', 'percent'))
        self.assertEqual(too_much['details'], {'max_amount': round(order.amount_total * 0.4, 2)})
        by_amount = self.pay(self.biller, order, {'method': 'amount', 'amount': round(order.amount_total * 0.4, 2) + 0.01}, expect=422)
        self.assertEqual((by_amount['code'], by_amount['field']), ('invalid', 'amount'))
        last = self.pay(self.biller, order, {'method': 'amount', 'amount': round(order.amount_total * 0.4, 2)})['invoicing']
        self.assertEqual((last['status'], last['amount_to_invoice']), ('invoiced', 0.0))
        self.assertEqual(self.pay(self.biller, order, {'method': 'percent', 'percent': 1}, expect=422)['code'], 'nothing_to_invoice')

    def test_a_malformed_body_is_refused_before_anything_is_made(self):
        cases = (
            ({}, 'method'), ({'method': 'half'}, 'method'), ({'method': 'percent'}, 'percent'),
            ({'method': 'percent', 'percent': 0}, 'percent'), ({'method': 'percent', 'percent': 0.5}, 'percent'),
            ({'method': 'percent', 'percent': 100.5}, 'percent'), ({'method': 'percent', 'percent': -5}, 'percent'),
            ({'method': 'percent', 'percent': '30'}, 'percent'), ({'method': 'percent', 'percent': True}, 'percent'),
            ({'method': 'amount'}, 'amount'), ({'method': 'amount', 'amount': 0}, 'amount'),
            ({'method': 'amount', 'amount': -1}, 'amount'), ({'method': 'amount', 'amount': '9'}, 'amount'),
            ({'method': 'amount', 'amount': 10**13}, 'amount'), ({'method': 'amount', 'amount': 0.001}, 'amount'),
            ({'method': 'order', 'percent': 10}, 'percent'), ({'method': 'percent', 'percent': 10, 'amount': 5}, 'amount'),
            ({'method': 'order', 'extra': 1}, 'extra'),
        )
        order = self.confirmed(lines=[self.line(quantity=2)])
        for body, field in cases:
            with self.subTest(body=body):
                response = self.pay(self.biller, order, body, expect=422)
                self.assertEqual((response['code'], response['field']), ('invalid', field))
        self.assertFalse(self.env['sale.order'].browse(order.id).invoice_ids)
        edge = self.pay(self.biller, order, {'method': 'percent', 'percent': 1})['invoicing']
        self.assertEqual(edge['invoices'][0]['amount_total'], round(order.amount_total * 0.01, 2))
        full = self.confirmed(lines=[self.line(quantity=1)])
        self.assertEqual(self.pay(self.biller, full, {'method': 'percent', 'percent': 100})['invoicing']['status'], 'invoiced')

    def test_the_setting_that_refuses_down_payments_leaves_the_whole_order(self):
        self.env['liwan.sales.settings']._liwan_current().invoice_down_payment = 'refuse'
        order = self.confirmed()
        shape = self.shape(self.biller, order)['invoicing']
        self.assertEqual((shape['can_invoice'], shape['can_down_payment']), (True, False))
        for body in ({'method': 'percent', 'percent': 30}, {'method': 'amount', 'amount': 10}):
            with self.subTest(body=body):
                response = self.pay(self.biller, order, body, expect=422)
                self.assertEqual((response['code'], response['field']), ('down_payment_refused', 'method'))
        self.assertEqual(self.pay(self.biller, order, {'method': 'order'})['invoicing']['status'], 'invoiced')

    def test_a_cancelled_draft_down_payment_gives_its_amount_back(self):
        order = self.confirmed(lines=[self.line(quantity=2)])
        draft = self.pay(self.biller, order, {'method': 'percent', 'percent': 50})['invoicing']
        self.assertEqual(draft['amount_to_invoice'], round(order.amount_total / 2, 2))
        self.env['account.move'].browse(draft['invoices'][0]['id']).button_cancel()
        block = self.shape(self.biller, order)['invoicing']
        self.assertEqual(
            (block['status'], block['amount_drafted'], block['amount_to_invoice'], block['invoices'][0]['state']),
            ('to_invoice', 0.0, order.amount_total, 'cancel'),
        )
        self.assertEqual(self.pay(self.biller, order, {'method': 'order'})['invoicing']['status'], 'invoiced')

    def credit_note(self, invoice_id):
        """A draft credit note of ``invoice_id`` through finance's own route."""
        response = self.api_as(self.finance_manager, 'POST', f'{INVOICES}/{invoice_id}/credit-note', {})
        self.assertIn(response.status_code, (200, 201), response.text)
        return self.env['account.move'].browse(response.json()['id'])

    def refused_credit(self, invoice_id, amount=None):
        """The 422 ``invalid`` of a credit attempt on ``invoice_id``, whether it is refused where the note is made or
        where it is posted; a note left in draft is neither posted nor reversed."""
        response = self.api_as(self.finance_manager, 'POST', f'{INVOICES}/{invoice_id}/credit-note', {})
        if response.status_code != 422:
            note = self.env['account.move'].browse(response.json()['id'])
            if amount is not None:
                note.invoice_line_ids.filtered('is_downpayment').price_unit = amount
                note.invalidate_recordset()
            response = self.api_as(self.finance_manager, 'POST', f'{INVOICES}/{note.id}/post')
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()['code'], 'invalid')
        return response

    def posted_refunds(self, invoice):
        """The posted credit notes that reverse ``invoice``."""
        return self.env['account.move'].search([
            ('move_type', '=', 'out_refund'), ('state', '=', 'posted'), ('reversed_entry_id', '=', invoice.id),
        ])

    def assert_refusal_names(self, response, *moves):
        """The refusal names every one of ``moves``: its number or its id appears in the answer."""
        for move in moves:
            name = move.name if move.name and move.name != '/' else None
            named = (name and name in response.text) or str(move.id) in response.text
            self.assertTrue(named, f'{move.display_name!r} is not named by {response.text}')

    def deposit_and_final(self, posted=True):
        """An order of 200 with a posted deposit of 100, and the final invoice of 100 that deducts it, posted or draft."""
        order = self.confirmed(lines=[self.line(self.item, 2)])
        deposit = self.pay(self.biller, order, {'method': 'amount', 'amount': 100.0})['invoicing']['invoices'][0]['id']
        self.post_invoice(deposit)
        final = self.pay(self.biller, order, {'method': 'order'})['invoicing']['invoices'][0]['id']
        if posted:
            self.post_invoice(final)
        return order, deposit, final

    def test_a_deposit_deducted_by_a_posted_final_cannot_be_reset_to_draft(self):
        """The final keeps a deduction the reset would remove from the ledger: the deposit stays posted.

        Resetting it to draft would leave the posted final deducting money the ledger no longer holds, so the order
        would read as invoiced while the customer is short by the deposit. The refusal names both documents.
        """
        _order, deposit, final = self.deposit_and_final()
        response = self.api_as(self.finance_manager, 'POST', f'{INVOICES}/{deposit}/reset-to-draft')
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()['code'], 'invalid')
        self.assert_refusal_names(response, self.env['account.move'].browse(deposit), self.env['account.move'].browse(final))
        self.env.invalidate_all()
        self.assertEqual(self.env['account.move'].browse(deposit).state, 'posted')
        self.assertEqual(self.env['account.move'].browse(final).state, 'posted')

    def test_a_deposit_deducted_by_a_draft_final_cannot_be_reset_to_draft(self):
        """A draft final deducts the deposit too: resetting the deposit would leave that draft on dead backing."""
        _order, deposit, final = self.deposit_and_final(posted=False)
        response = self.api_as(self.finance_manager, 'POST', f'{INVOICES}/{deposit}/reset-to-draft')
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()['code'], 'invalid')
        self.assert_refusal_names(response, self.env['account.move'].browse(deposit), self.env['account.move'].browse(final))
        self.env.invalidate_all()
        self.assertEqual(self.env['account.move'].browse(deposit).state, 'posted')
        self.assertEqual(self.env['account.move'].browse(final).state, 'draft')

    def test_a_deposit_deducted_by_a_final_cannot_be_cancelled(self):
        """Cancelling is the same door as resetting: the final keeps its deduction and the ledger goes short."""
        _order, deposit, final = self.deposit_and_final()
        response = self.api_as(self.finance_manager, 'POST', f'{INVOICES}/{deposit}/cancel')
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()['code'], 'invalid')
        self.env.invalidate_all()
        self.assertEqual(self.env['account.move'].browse(deposit).state, 'posted')
        self.assertEqual(self.env['account.move'].browse(final).state, 'posted')

    def test_the_final_refusal_names_the_deposit_reset_recovery(self):
        """The refusal of a final whose deposit left the ledger names the deposit and the way back.

        The final draft is made while the deposit stands and the deposit is cancelled behind the guard (the route
        refuses that cancellation, as the cases above pin), which is the only state where a final deducts a cancelled
        deposit. Posting then refuses and the message must name the deposit invoice and say to reset it to draft and
        post it again; this test pins the word "reset" and the deposit's number in that message.
        """
        order = self.confirmed(lines=[self.line(self.item, 2)])
        deposit = self.pay(self.biller, order, {'method': 'amount', 'amount': 20.0})['invoicing']['invoices'][0]['id']
        self.post_invoice(deposit)
        final = self.pay(self.biller, order, {'method': 'order'})['invoicing']['invoices'][0]['id']
        self.assertTrue(
            self.env['account.move'].browse(final).invoice_line_ids.filtered('is_downpayment'),
            'the draft deducts the deposit',
        )
        self.env['account.move'].browse(deposit).button_cancel()
        response = self.api_as(self.finance_manager, 'POST', f'{INVOICES}/{final}/post')
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()['code'], 'invalid')
        message = response.json()['message']
        self.assertIn(self.env['account.move'].browse(deposit).name, message)
        self.assertIn('reset', message.lower())
        self.assertEqual(self.env['account.move'].browse(final).state, 'draft')

    def test_a_posted_final_blocks_crediting_the_deposit_it_deducted(self):
        """A deposit a posted final deducts is still in use: crediting it would leave the final deducting money gone.

        The note is refused and nothing is posted or reversed: the deposit stays posted with its 100, the final stays
        posted, and no posted credit note reverses the deposit.
        """
        order = self.confirmed(lines=[self.line(self.item, 2)])
        deposit = self.pay(self.biller, order, {'method': 'amount', 'amount': 100.0})['invoicing']['invoices'][0]['id']
        self.post_invoice(deposit)
        final = self.pay(self.biller, order, {'method': 'order'})['invoicing']['invoices'][0]['id']
        self.post_invoice(final)
        response = self.refused_credit(deposit)
        self.assert_refusal_names(response, self.env['account.move'].browse(deposit), self.env['account.move'].browse(final))
        self.env.invalidate_all()
        deposit_move = self.env['account.move'].browse(deposit)
        self.assertEqual((deposit_move.state, deposit_move.amount_residual), ('posted', 100.0))
        self.assertEqual(self.env['account.move'].browse(final).state, 'posted')
        self.assertFalse(self.posted_refunds(deposit_move))

    def test_a_draft_final_blocks_crediting_the_deposit_it_deducts(self):
        """A draft final reserves the deposit it deducts, so the deposit is in use before the final is posted too."""
        order = self.confirmed(lines=[self.line(self.item, 2)])
        deposit = self.pay(self.biller, order, {'method': 'amount', 'amount': 100.0})['invoicing']['invoices'][0]['id']
        self.post_invoice(deposit)
        final = self.pay(self.biller, order, {'method': 'order'})['invoicing']['invoices'][0]['id']
        self.assertEqual(self.env['account.move'].browse(final).state, 'draft')
        response = self.refused_credit(deposit)
        self.assert_refusal_names(response, self.env['account.move'].browse(deposit), self.env['account.move'].browse(final))
        self.env.invalidate_all()
        deposit_move = self.env['account.move'].browse(deposit)
        self.assertEqual((deposit_move.state, deposit_move.amount_residual), ('posted', 100.0))
        self.assertEqual(self.env['account.move'].browse(final).state, 'draft')
        self.assertFalse(self.posted_refunds(deposit_move))

    def test_a_partial_credit_of_a_deposit_is_refused_while_the_sale_stands(self):
        """A credit note may not touch a deposit the standing sale still uses, not even for part of it.

        A partial credit leaves the order deducting the full deposit while the ledger keeps less, so no final could
        ever be invoiced on it and the customer would be under-billed; the full credit of a standing sale's deposit is
        refused for the same reason. The order keeps its 100 to invoice either way.
        """
        order = self.confirmed(lines=[self.line(self.item, 2)])
        deposit = self.pay(self.biller, order, {'method': 'amount', 'amount': 100.0})['invoicing']['invoices'][0]['id']
        self.post_invoice(deposit)
        self.refused_credit(deposit, amount=20.0)
        self.env.invalidate_all()
        partial = self.env['account.move'].browse(deposit)
        self.assertEqual((partial.state, partial.amount_residual), ('posted', 100.0))
        self.assertFalse(self.posted_refunds(partial))
        self.refused_credit(deposit)
        self.env.invalidate_all()
        self.assertEqual(self.shape(self.biller, order)['invoicing']['amount_to_invoice'], 100.0)
        self.assertFalse(self.posted_refunds(self.env['account.move'].browse(deposit)))

    def test_a_deposit_may_be_credited_once_the_sale_is_cancelled(self):
        """The escape: a cancelled sale no longer deducts the deposit, so finance may credit it and reverse it."""
        order = self.confirmed(lines=[self.line(self.item, 2)])
        deposit = self.pay(self.biller, order, {'method': 'amount', 'amount': 100.0})['invoicing']['invoices'][0]['id']
        self.post_invoice(deposit)
        self.env['sale.order'].browse(order.id).action_cancel()
        note = self.credit_note(deposit)
        self.post_invoice(note.id)
        self.env.invalidate_all()
        self.assertEqual(self.env['account.move'].browse(note.id).state, 'posted')
        self.assertEqual(self.env['account.move'].browse(deposit).amount_residual, 0.0)
        self.assertEqual(self.posted_refunds(self.env['account.move'].browse(deposit)).ids, [note.id])

    def test_a_posted_deposit_of_100_still_yields_a_zero_total_final_invoice(self):
        """A sale of 100 paid in full in advance is delivered: the final invoice clears the deposit on the ledger.

        No money is left to invoice, the quantity is: the final invoice must carry the sale at +100 and the deposit at
        -100, and a second final must be refused because nothing is left to invoice.
        """
        order = self.confirmed(lines=[self.line(self.item, 1)])
        deposit = self.pay(self.biller, order, {'method': 'amount', 'amount': 100.0})['invoicing']['invoices'][0]['id']
        self.post_invoice(deposit)
        self.assertEqual(self.shape(self.biller, order)['invoicing']['amount_to_invoice'], 0.0)
        final = self.pay(self.biller, order, {'method': 'order'})['invoicing']
        newest = final['invoices'][0]
        self.assertEqual((newest['kind'], newest['amount_total'], newest['state']), ('invoice', 0.0, 'draft'))
        invoice = self.env['account.move'].browse(newest['id'])
        cleared = invoice.invoice_line_ids.filtered(lambda line: line.display_type == 'product')
        self.assertEqual(
            sorted((line.is_downpayment, line.price_total) for line in cleared), [(False, 100.0), (True, -100.0)],
        )
        self.assertEqual((final['amount_invoiced'], final['amount_to_invoice'], final['status']), (100.0, 0.0, 'invoiced'))
        self.post_invoice(newest['id'])
        self.assertEqual((invoice.state, invoice.payment_state, invoice.amount_residual), ('posted', 'paid', 0.0))
        again = self.pay(self.biller, order, {'method': 'order'}, expect=422)
        self.assertEqual(again['code'], 'nothing_to_invoice')

    def test_a_posted_deposit_of_99_99_leaves_a_final_invoice_of_0_01(self):
        order = self.confirmed(lines=[self.line(self.item, 1)])
        deposit = self.pay(self.biller, order, {'method': 'amount', 'amount': 99.99})['invoicing']['invoices'][0]['id']
        self.post_invoice(deposit)
        final = self.pay(self.biller, order, {'method': 'order'})['invoicing']
        newest = final['invoices'][0]
        self.assertEqual((newest['kind'], newest['amount_total']), ('invoice', 0.01))
        invoice = self.env['account.move'].browse(newest['id'])
        cleared = invoice.invoice_line_ids.filtered(lambda line: line.display_type == 'product')
        self.assertEqual(
            sorted((line.is_downpayment, line.price_total) for line in cleared), [(False, 100.0), (True, -99.99)],
        )
        self.assertEqual((final['amount_to_invoice'], final['status']), (0.0, 'invoiced'))
        self.post_invoice(newest['id'])
        self.assertEqual((invoice.state, invoice.amount_total, invoice.amount_residual), ('posted', 0.01, 0.01))

    def test_an_undelivered_100_good_has_no_final_invoice_even_when_the_deposit_covers_it(self):
        """A good invoiced on delivery is not invoiced because its deposit was paid: the quantity is what allows it."""
        goods = self.env['product.template'].create({
            'name': 'Good invoiced on delivery', 'type': 'consu', 'list_price': 100.0, 'invoice_policy': 'delivery',
            'taxes_id': [Command.clear()],
        })
        order = self.confirmed(lines=[self.line(goods, 1)])
        deposit = self.pay(self.biller, order, {'method': 'amount', 'amount': 100.0})['invoicing']['invoices'][0]['id']
        self.post_invoice(deposit)
        refused = self.pay(self.biller, order, {'method': 'order'}, expect=422)
        self.assertEqual(refused['code'], 'nothing_to_invoice')
        self.assertEqual(len(self.env['account.move'].browse(deposit).invoice_line_ids.filtered('is_downpayment')), 1)

    def test_a_final_made_after_a_cancelled_draft_deposit_of_20_bills_the_whole_200(self):
        order = self.confirmed(lines=[self.line(self.item, 2)])
        draft = self.pay(self.biller, order, {'method': 'amount', 'amount': 20.0})['invoicing']
        self.env['account.move'].browse(draft['invoices'][0]['id']).button_cancel()
        final = self.pay(self.biller, order, {'method': 'order'})['invoicing']
        newest = final['invoices'][0]
        self.assertEqual((newest['kind'], newest['amount_total']), ('invoice', 200.0))
        self.assertFalse(self.env['account.move'].browse(newest['id']).invoice_line_ids.filtered('is_downpayment'))

    def test_a_final_draft_that_deducted_a_cancelled_deposit_of_20_cannot_post(self):
        """A draft final built while the deposit stood deducts it: once the deposit is cancelled the deduction is dead."""
        order = self.confirmed(lines=[self.line(self.item, 2)])
        deposit = self.pay(self.biller, order, {'method': 'amount', 'amount': 20.0})['invoicing']['invoices'][0]['id']
        final = self.pay(self.biller, order, {'method': 'order'})['invoicing']['invoices'][0]
        self.assertEqual((final['kind'], final['amount_total']), ('invoice', 180.0))
        self.env['account.move'].browse(deposit).button_cancel()
        invoice = self.env['account.move'].browse(final['id'])
        self.assertEqual((invoice.state, invoice.amount_total), ('draft', 180.0))
        response = self.api_as(self.finance_manager, 'POST', f'{INVOICES}/{final["id"]}/post')
        self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'), response.text)
        self.assertEqual(self.env['account.move'].browse(final['id']).state, 'draft')

    def test_a_branch_session_makes_down_payments_and_the_final_invoice_with_the_root_tax(self):
        order = self.confirmed(user=self.branch_biller, company=self.fin_branch, lines=[self.line(quantity=2)])
        self.assertEqual(order.order_line.tax_ids, self.vat)
        first = self.pay(self.branch_biller, order, {'method': 'percent', 'percent': 40})['invoicing']
        self.assertEqual((first['invoices'][0]['amount_total'], first['amount_to_invoice']), (80.0, 120.0))
        down = self.env['account.move'].browse(first['invoices'][0]['id'])
        self.assertEqual((down.company_id, down.invoice_line_ids.tax_ids), (self.fin_branch, self.vat))
        self.pay(self.branch_biller, order, {'method': 'amount', 'amount': 20})
        final = self.pay(self.branch_biller, order, {'method': 'order'})['invoicing']
        self.assertEqual((final['status'], final['invoices'][0]['kind'], final['invoices'][0]['amount_total']), ('invoiced', 'invoice', 100.0))

    def test_a_member_of_sales_and_finance_without_project_access_still_invoices(self):
        if 'project.project' in self.env:
            self.assertFalse(self.env['project.project'].with_user(self.biller).has_access('read'))
        order = self.confirmed(lines=[self.line(quantity=1)])
        self.assertEqual(self.pay(self.biller, order, {'method': 'order'})['invoicing']['status'], 'invoiced')
