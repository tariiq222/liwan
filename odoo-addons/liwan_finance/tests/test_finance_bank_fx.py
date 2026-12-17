# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Bank statements in a foreign currency: the lines, the open items they match and the rules that book them."""
from odoo.tests import tagged

from .fx_common import FxRevaluationCase
from .oca_common import BANK, BANK_LINES

RULES = '/api/v1/finance/reconcile-models'
PAID = '2025-02-28'
OPENED = '2025-01-01'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceBankFx(FxRevaluationCase):
    fixture_item = False

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.fees = cls.env['account.account'].with_company(cls.company).create({
            'code': '600941', 'name': 'Bank charges USD', 'account_type': 'expense',
        })

    def setUp(self):
        super().setUp()
        self.rate_row(self.company, PAID, 4.1)

    def statement(self, lines, journal=None):
        body = {
            'journal_id': (journal or self.bank).id, 'date': '2025-03-31', 'balance_start': 0,
            'balance_end_real': sum(line['amount'] for line in lines), 'lines': lines,
        }
        result = self.api('POST', BANK, json=body)
        self.assertEqual(result.status_code, 201, result.text)
        return result.json()

    def usd_line(self, amount=420, foreign=100, **extra):
        return {'date': PAID, 'payment_ref': 'USD payment', 'partner_id': self.partner.id, 'amount': amount,
                'foreign_currency': 'USD', 'amount_currency': foreign, **extra}

    def usd_journal(self):
        suspense = self.bank.suspense_account_id
        cash = self.env['account.account'].with_company(self.company).create({
            'code': '101099', 'name': 'USD bank', 'account_type': 'asset_cash',
        })
        return self.env['account.journal'].create({
            'name': 'USD bank', 'code': 'BUSD', 'type': 'bank', 'company_id': self.company.id, 'currency_id': self.usd.id,
            'default_account_id': cash.id, 'suspense_account_id': suspense.id,
        })

    def exchange_result(self):
        accounts = self.company.income_currency_exchange_account_id | self.company.expense_currency_exchange_account_id
        lines = self.env['account.move.line'].search([
            ('account_id', 'in', accounts.ids), ('parent_state', '=', 'posted'), ('company_id', '=', self.company.id),
        ])
        return self.company.currency_id.round(sum(lines.mapped('balance'))) + 0.0

    # --- the lines -------------------------------------------------------------------------------------

    def test_a_line_paid_in_a_foreign_currency_is_created_and_read_back(self):
        body = self.statement([self.usd_line()])
        line = body['lines'][0]
        self.assertEqual((line['amount'], line['foreign_currency'], line['amount_currency']), (420, 'USD', 100))
        plain = self.statement([{'date': PAID, 'payment_ref': 'Plain', 'amount': 5}])['lines'][0]
        self.assertEqual((plain['foreign_currency'], plain['amount_currency']), (None, None))

    def test_a_bad_foreign_amount_is_422_invalid(self):
        for override, field in (
            ({'foreign_currency': 'SAR'}, 'lines[0].foreign_currency'),
            ({'foreign_currency': 'XXX'}, 'lines[0].foreign_currency'),
            ({'amount_currency': -100}, 'lines[0].amount_currency'),
            ({'amount_currency': 0}, 'lines[0].amount_currency'),
            ({'amount_currency': '100'}, 'lines[0].amount_currency'),
        ):
            with self.subTest(override=override):
                result = self.api('POST', BANK, json={
                    'journal_id': self.bank.id, 'date': '2025-03-31', 'lines': [self.usd_line(**override)],
                })
                self.assertRefused(result, 422, 'invalid', field)
        for lonely in ({'foreign_currency': 'USD'}, {'amount_currency': 100}):
            line = {'date': PAID, 'payment_ref': 'x', 'amount': 420, **lonely}
            result = self.api('POST', BANK, json={'journal_id': self.bank.id, 'date': '2025-03-31', 'lines': [line]})
            self.assertRefused(result, 422, 'invalid', 'lines[0].amount_currency')

    def test_a_foreign_line_needs_the_multi_currency_section(self):
        self.settings(modules={'multi_currency': False})
        result = self.api('POST', BANK, json={'journal_id': self.bank.id, 'date': '2025-03-31', 'lines': [self.usd_line()]})
        self.assertRefused(result, 403, 'module_disabled')

    # --- open items ------------------------------------------------------------------------------------

    def test_the_proposals_show_the_foreign_residual_and_the_estimated_difference(self):
        item = self.entry(100, 375, OPENED)
        other = self.entry(50, 190, OPENED)
        body = self.statement([self.usd_line()])
        result = self.api('GET', f'{BANK_LINES}/{body["lines"][0]["id"]}/reconcile-proposals')
        self.assertEqual(result.status_code, 200, result.text)
        by_id = {proposal['id']: proposal for proposal in result.json()['items']}
        exact = by_id[item.id]
        self.assertEqual(
            (exact['currency'], exact['amount_residual'], exact['amount_residual_currency'], exact['exact'], exact['estimated_exchange_difference']),
            ('USD', 375, 100, True, 45),
        )
        part = by_id[other.id]
        # 50 of the 100 USD paid are worth 210 at the bank's rate and 190 on the books
        self.assertEqual((part['exact'], part['estimated_exchange_difference']), (False, 20))
        self.assertTrue(result.json()['items'][0]['exact'])

    def figures(self, line_id, items):
        """``{item: amount_residual_line_currency}`` of the open items the line is offered, and the line's own residual."""
        result = self.api('GET', f'{BANK_LINES}/{line_id}/reconcile-proposals')
        self.assertEqual(result.status_code, 200, result.text)
        by_id = {proposal['id']: proposal for proposal in result.json()['items']}
        return {name: by_id[item.id]['amount_residual_line_currency'] for name, item in items.items()}

    def booked_as(self, line_id, item):
        """What the booking counts of ``item`` in the transaction currency of the line, in the sign of the item."""
        line = self.env['account.bank.statement.line'].browse(line_id)
        data = line._get_reconcile_line(item, 'other', is_counterpart=True, move=True)[1][0]
        return -line._get_amount_currency(data, line._get_reconcile_currency())

    def test_an_item_shows_what_is_left_of_it_in_the_currency_of_the_line_as_the_booking_counts_it(self):
        eur = self.env.ref('base.EUR')
        eur.active = True
        items = {
            'usd': self.entry(100, 375, OPENED),
            'sar': self.entry(205, 205, OPENED, currency=self.company.currency_id),
            'eur': self.entry(50, 225, OPENED, currency=eur),
        }
        # a SAR journal with a line paid in USD: the USD item is as it is, the others are worth their SAR at 4.10
        foreign = self.statement([self.usd_line()])['lines'][0]
        self.assertEqual(foreign['amount_residual'], 100)
        self.assertEqual(self.figures(foreign['id'], items), {'usd': 100, 'sar': 50, 'eur': 54.88})
        # a journal in USD: the same, the line is in USD whatever the company's currency is
        usd_line = self.statement([{'date': PAID, 'payment_ref': 'USD journal', 'partner_id': self.partner.id, 'amount': 100}], journal=self.usd_journal())['lines'][0]
        self.assertEqual(usd_line['amount_residual'], 100)
        self.assertEqual(self.figures(usd_line['id'], items), {'usd': 100, 'sar': 50, 'eur': 54.88})
        # a line in the company currency: every item is its company-currency residual
        plain = self.statement([{'date': PAID, 'payment_ref': 'Plain SAR', 'partner_id': self.partner.id, 'amount': 420}])['lines'][0]
        self.assertEqual(plain['amount_residual'], 420)
        self.assertEqual(self.figures(plain['id'], items), {'usd': 375, 'sar': 205, 'eur': 225})
        for line_id in (foreign['id'], usd_line['id'], plain['id']):
            with self.subTest(line=line_id):
                shown = self.figures(line_id, items)
                self.assertEqual(shown, {name: self.booked_as(line_id, item) for name, item in items.items()})

    def test_a_payment_in_the_item_currency_books_the_rate_difference_and_unreconciling_reverses_it(self):
        item = self.entry(100, 375, OPENED)
        body = self.statement([self.usd_line()])
        line_id = body['lines'][0]['id']
        result = self.api('POST', f'{BANK_LINES}/{line_id}/reconcile', json={'move_line_ids': item.ids})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual((result.json()['is_reconciled'], self.exchange_result()), (True, -45))
        item.invalidate_recordset()
        self.assertEqual((item.amount_residual, item.amount_residual_currency), (0, 0))
        undone = self.api('POST', f'{BANK_LINES}/{line_id}/unreconcile', json={})
        self.assertEqual(undone.status_code, 200, undone.text)
        self.assertEqual(self.exchange_result(), 0)
        item.invalidate_recordset()
        self.assertEqual((item.amount_residual, item.amount_residual_currency), (375, 100))

    def test_a_foreign_reconciliation_needs_the_exchange_accounts(self):
        item = self.entry(100, 375, OPENED)
        body = self.statement([self.usd_line()])
        self.company.currency_exchange_journal_id = False
        result = self.api('POST', f'{BANK_LINES}/{body["lines"][0]["id"]}/reconcile', json={'move_line_ids': item.ids})
        self.assertRefused(result, 422, 'exchange_config_missing', 'currency_exchange_journal_id')

    def test_a_revalued_item_settled_by_a_statement_line_costs_the_realised_difference_once(self):
        self.settings(fx_reversal='none')
        item = self.entry(100, 375, OPENED)
        self.post()
        body = self.statement([self.usd_line()])
        result = self.api('POST', f'{BANK_LINES}/{body["lines"][0]["id"]}/reconcile', json={'move_line_ids': item.ids})
        self.assertEqual(result.status_code, 200, result.text)
        # the revaluation to 4.00 gave 25, the settlement at 4.20 the other 20, whatever order they were booked in
        self.assertEqual(self.exchange_result(), -45)

    # --- rules -----------------------------------------------------------------------------------------

    def rule(self, **overrides):
        body = {
            'name': 'Fees', 'match_label': 'contains', 'match_label_param': 'fee',
            'lines': [{'account_id': self.fees.id, 'amount_type': 'percentage', 'amount_string': 100}], **overrides,
        }
        result = self.api('POST', RULES, json=body)
        self.assertEqual(result.status_code, 201, result.text)
        return result.json()

    def review(self):
        self.settings(auto_match_scope='rules_with_review')

    def test_a_fee_in_a_foreign_currency_is_proposed_and_booked_without_converting_twice(self):
        self.review()
        rule = self.rule()
        body = self.statement([
            {'date': PAID, 'payment_ref': 'USD fee', 'amount': -420, 'foreign_currency': 'USD', 'amount_currency': -100},
        ])
        line_id = body['lines'][0]['id']
        plan = self.api('POST', f'{BANK}/{body["id"]}/auto-reconcile', json={'apply': True}).json()
        [proposed] = plan['proposed']
        self.assertEqual(proposed['rule']['id'], rule['id'])
        [booked] = proposed['lines']
        self.assertEqual((booked['amount'], booked['company_amount'], proposed['total'], proposed['company_total']), (100, 420, 100, 420))
        result = self.api('POST', f'{BANK_LINES}/{line_id}/proposal/confirm', json={'proposal_id': proposed['proposal_id']})
        self.assertEqual(result.status_code, 200, result.text)
        items = self.env['account.bank.statement.line'].browse(line_id).move_id.line_ids
        fee = items.filtered(lambda item: item.account_id == self.fees)
        self.assertEqual((fee.balance, fee.amount_currency, fee.currency_id), (420, 100, self.usd))
        self.assertEqual(sum(items.mapped('balance')), 0)
        self.assertEqual(self.exchange_result(), 0)

    def test_a_fixed_amount_does_not_apply_to_a_line_in_another_currency(self):
        self.review()
        self.rule(name='Fixed fee', sequence=1, lines=[{'account_id': self.fees.id, 'amount_type': 'fixed', 'amount_string': 5}])
        rest = self.rule(name='Whole fee', sequence=2)
        body = self.statement([{'date': PAID, 'payment_ref': 'USD fee', 'amount': -420, 'foreign_currency': 'USD', 'amount_currency': -100}])
        [proposed] = self.api('POST', f'{BANK}/{body["id"]}/auto-reconcile', json={}).json()['proposed']
        self.assertEqual(proposed['rule']['id'], rest['id'])

    def test_a_fixed_amount_applies_to_a_journal_of_its_own_currency(self):
        self.review()
        journal = self.usd_journal()
        fixed = self.rule(
            name='Fixed USD fee', match_journal_ids=[journal.id],
            lines=[
                {'account_id': self.fees.id, 'amount_type': 'fixed', 'amount_string': 5},
                {'account_id': self.fees.id, 'amount_type': 'percentage', 'amount_string': 100},
            ],
        )
        body = self.statement([{'date': PAID, 'payment_ref': 'USD bank fee', 'amount': -100}], journal=journal)
        [proposed] = self.api('POST', f'{BANK}/{body["id"]}/auto-reconcile', json={'apply': True}).json()['proposed']
        self.assertEqual(proposed['rule']['id'], fixed['id'])
        # 100 USD at the 4.10 of the day: every USD amount carries its share of the 410 the bank line is worth
        self.assertEqual([(item['amount'], item['company_amount']) for item in proposed['lines']], [(5, 20.5), (95, 389.5)])
        self.assertEqual(proposed['company_total'], 410)
        line_id = body['lines'][0]['id']
        result = self.api('POST', f'{BANK_LINES}/{line_id}/proposal/confirm', json={'proposal_id': proposed['proposal_id']})
        self.assertEqual(result.status_code, 200, result.text)
        items = self.env['account.bank.statement.line'].browse(line_id).move_id.line_ids
        self.assertEqual(sum(items.mapped('balance')), 0)
        self.assertEqual(sorted(items.filtered(lambda item: item.account_id == self.fees).mapped('amount_currency')), [5, 95])

    def test_a_fixed_amount_rule_is_refused_for_a_line_in_another_currency_whichever_way_it_is_booked(self):
        self.review()
        self.rule(name='Fee in USD', sequence=1)
        body = self.statement([
            {'date': PAID, 'payment_ref': 'USD fee', 'amount': -420, 'foreign_currency': 'USD', 'amount_currency': -100},
            {'date': PAID, 'payment_ref': 'USD other fee', 'amount': -420, 'foreign_currency': 'USD', 'amount_currency': -100},
        ])
        confirm_line, manual_line = (line['id'] for line in body['lines'])
        plan = self.api('POST', f'{BANK}/{body["id"]}/auto-reconcile', json={'apply': True}).json()
        proposal_id = next(item['proposal_id'] for item in plan['proposed'] if item['line_id'] == confirm_line)
        fixed = [{'account_id': self.fees.id, 'amount_type': 'fixed', 'amount_string': 100}]
        rule = self.rule(name='Fixed SAR fee', match_label_param='nothing here', lines=fixed)
        # reconciling by hand with a rule whose fixed amount is in the company currency
        result = self.api('POST', f'{BANK_LINES}/{manual_line}/reconcile', json={'reconcile_model_id': rule['id']})
        self.assertRefused(result, 422, 'invalid', 'reconcile_model_id')
        self.assertFalse(self.env['account.bank.statement.line'].browse(manual_line).is_reconciled)
        # the rule of a pending proposal rewritten to fixed amounts behind the API's back is no longer usable for it
        proposed_rule = self.env['account.reconcile.model'].browse(plan['proposed'][0]['rule']['id'])
        proposed_rule.line_ids.write({'amount_type': 'fixed', 'amount_string': '100'})
        result = self.api('POST', f'{BANK_LINES}/{confirm_line}/proposal/confirm', json={'proposal_id': proposal_id})
        self.assertRefused(result, 422, 'rule_inactive')
        self.assertFalse(self.env['account.bank.statement.line'].browse(confirm_line).is_reconciled)

    def test_a_rule_patched_to_fixed_amounts_loses_the_proposals_it_made_for_a_line_in_another_currency(self):
        self.review()
        rule = self.rule()
        body = self.statement([{'date': PAID, 'payment_ref': 'USD fee', 'amount': -420, 'foreign_currency': 'USD', 'amount_currency': -100}])
        line_id = body['lines'][0]['id']
        [proposed] = self.api('POST', f'{BANK}/{body["id"]}/auto-reconcile', json={'apply': True}).json()['proposed']
        fixed = [{'account_id': self.fees.id, 'amount_type': 'fixed', 'amount_string': 100}]
        self.assertEqual(self.api('PATCH', f'{RULES}/{rule["id"]}', json={'lines': fixed}).status_code, 200)
        result = self.api('POST', f'{BANK_LINES}/{line_id}/proposal/confirm', json={'proposal_id': proposed['proposal_id']})
        self.assertRefused(result, 409, 'conflict')
        self.assertFalse(self.env['account.bank.statement.line'].browse(line_id).is_reconciled)

    # --- the preview: what the booking will settle, from the booking's own code -------------------------

    def reconcile_preview(self, line_id, **body):
        result = self.api('POST', f'{BANK_LINES}/{line_id}/reconcile-preview', json=body)
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def book(self, line_id, **body):
        result = self.api('POST', f'{BANK_LINES}/{line_id}/reconcile', json=body)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(result.json()['is_reconciled'])

    def settled(self, answer):
        """``{item id: (settled, settled_company, open_residual)}`` of a preview."""
        return {item['id']: (item['settled'], item['settled_company'], item['open_residual']) for item in answer['items']}

    def write_off(self, line_id):
        """The balance the leftover of a booked line put on the fees account."""
        items = self.env['account.bank.statement.line'].browse(line_id).move_id.line_ids
        return self.company.currency_id.round(sum(items.filtered(lambda item: item.account_id == self.fees).mapped('balance'))) + 0.0

    def receipt(self, amount=100):
        body = self.statement([{'date': PAID, 'payment_ref': 'SAR receipt', 'partner_id': self.partner.id, 'amount': amount}])
        return body['lines'][0]['id']

    def residuals(self, *items):
        self.env.invalidate_all()
        return [item.amount_residual_currency for item in items]

    def test_an_item_larger_than_the_line_settles_the_line_and_stays_open_for_the_rest(self):
        sar = self.company.currency_id
        item = self.entry(150, 150, OPENED, currency=sar)
        line_id = self.receipt()
        before = self.env['account.bank.statement.line'].browse(line_id).reconcile_data
        answer = self.reconcile_preview(line_id, move_line_ids=item.ids)
        self.assertEqual((answer['currency'], answer['company_currency']), ('SAR', 'SAR'))
        self.assertEqual(self.settled(answer), {item.id: (100, 100, 50)})
        self.assertEqual((answer['left'], answer['left_company'], answer['balanced']), (0, 0, True))
        # an account sent with nothing left over is not used, as the booking does not use it
        self.assertTrue(self.reconcile_preview(line_id, move_line_ids=item.ids, account_id=self.fees.id)['balanced'])
        # a rule has nothing to book: the booking refuses it, the preview says it does not clear the line
        rule = self.rule(match_label_param='nothing')
        body = {'move_line_ids': item.ids, 'reconcile_model_id': rule['id']}
        self.assertFalse(self.reconcile_preview(line_id, **body)['balanced'])
        self.assertRefused(self.api('POST', f'{BANK_LINES}/{line_id}/reconcile', json=body), 422, 'invalid', 'reconcile_model_id')
        # the preview wrote nothing
        line = self.env['account.bank.statement.line'].browse(line_id)
        self.env.invalidate_all()
        self.assertEqual((line.is_reconciled, line.reconcile_data, self.residuals(item)), (False, before, [150]))
        self.book(line_id, move_line_ids=item.ids, account_id=self.fees.id)
        self.assertEqual((self.residuals(item), self.write_off(line_id)), ([50], 0))

    def test_items_settle_in_the_order_given_and_the_last_one_keeps_what_the_line_cannot_take(self):
        sar = self.company.currency_id
        first, second = self.entry(96, 96, OPENED, currency=sar), self.entry(40, 40, OPENED, currency=sar)
        line_id = self.receipt()
        answer = self.reconcile_preview(line_id, move_line_ids=[first.id, second.id])
        self.assertEqual(self.settled(answer), {first.id: (96, 96, 0), second.id: (4, 4, 36)})
        self.assertEqual((answer['left'], answer['left_company'], answer['balanced']), (0, 0, True))
        self.assertEqual([item['id'] for item in answer['items']], [first.id, second.id])
        reverse = self.reconcile_preview(line_id, move_line_ids=[second.id, first.id])
        self.assertEqual(self.settled(reverse), {second.id: (40, 40, 0), first.id: (60, 60, 36)})
        self.book(line_id, move_line_ids=[first.id, second.id])
        self.assertEqual(self.residuals(first, second), [0, 36])

    def test_an_item_in_the_company_currency_leaves_what_the_bank_rate_adds_in_the_company_currency_only(self):
        # 100 USD that the bank turned into 420 SAR, against a 410 SAR item: at the table rate of 4.10 nothing is left in
        # USD, but 10 SAR are, and the booking refuses the line until an account takes them
        item = self.entry(410, 410, OPENED, currency=self.company.currency_id)
        line_id = self.statement([self.usd_line()])['lines'][0]['id']
        answer = self.reconcile_preview(line_id, move_line_ids=item.ids)
        self.assertEqual((answer['currency'], answer['company_currency']), ('USD', 'SAR'))
        self.assertEqual(self.settled(answer), {item.id: (100, 410, 0)})
        self.assertEqual((answer['left'], answer['left_company'], answer['balanced']), (0, 10, False))
        refused = self.api('POST', f'{BANK_LINES}/{line_id}/reconcile', json={'move_line_ids': item.ids})
        self.assertRefused(refused, 422, 'not_balanced')
        self.assertTrue(self.reconcile_preview(line_id, move_line_ids=item.ids, account_id=self.fees.id)['balanced'])
        self.book(line_id, move_line_ids=item.ids, account_id=self.fees.id)
        self.assertEqual((self.residuals(item), self.write_off(line_id)), ([0], -10))

    def test_a_usd_journal_caps_a_larger_usd_item_and_the_booking_agrees(self):
        item = self.entry(150, 600, OPENED)
        line = {'date': PAID, 'payment_ref': 'USD journal receipt', 'partner_id': self.partner.id, 'amount': 100}
        line_id = self.statement([line], journal=self.usd_journal())['lines'][0]['id']
        answer = self.reconcile_preview(line_id, move_line_ids=item.ids)
        self.assertEqual((answer['currency'], answer['company_currency']), ('USD', 'SAR'))
        [preview] = answer['items']
        self.assertEqual((preview['settled'], preview['open_residual'], answer['left'], answer['balanced']), (100, 50, 0, True))
        self.assertEqual(answer['left_company'], 0)
        self.book(line_id, move_line_ids=item.ids)
        self.assertEqual(self.residuals(item), [50])

    def test_an_item_in_a_third_currency_is_previewed_as_the_booking_counts_it(self):
        eur = self.env.ref('base.EUR')
        eur.active = True
        item = self.entry(50, 225, OPENED, currency=eur)
        line_id = self.statement([self.usd_line()])['lines'][0]['id']
        answer = self.reconcile_preview(line_id, move_line_ids=item.ids)
        [preview] = answer['items']
        self.assertEqual((preview['currency'], preview['settled'], preview['open_residual']), ('EUR', 54.88, 0))
        # what the item clears and the exchange difference it books leave the rest of the line in both currencies
        self.assertAlmostEqual(answer['left'], 100 - 54.88, places=2)
        self.assertAlmostEqual(answer['left_company'], 420 - preview['settled_company'] - preview['exchange_difference'], places=2)
        self.assertFalse(answer['balanced'])
        chosen = self.reconcile_preview(line_id, move_line_ids=item.ids, account_id=self.fees.id)
        self.assertEqual((chosen['left'], chosen['left_company'], chosen['balanced']), (answer['left'], answer['left_company'], True))
        self.book(line_id, move_line_ids=item.ids, account_id=self.fees.id)
        self.assertEqual((self.residuals(item), self.write_off(line_id)), ([0], -answer['left_company']))

    def test_an_item_in_the_line_currency_shows_the_exchange_difference_the_booking_books(self):
        item = self.entry(100, 375, OPENED)
        line_id = self.statement([self.usd_line()])['lines'][0]['id']
        answer = self.reconcile_preview(line_id, move_line_ids=item.ids)
        [preview] = answer['items']
        self.assertEqual((preview['settled'], preview['settled_company'], preview['exchange_difference']), (100, 375, 45))
        self.assertEqual((answer['left'], answer['left_company'], answer['balanced']), (0, 0, True))
        self.book(line_id, move_line_ids=item.ids)
        self.assertEqual(self.exchange_result(), -preview['exchange_difference'])

    # --- an item after the line is settled --------------------------------------------------------------

    def assert_refused_after_settled(self, line_id, settled, extra):
        """``[settled, extra]`` is refused on ``extra`` by the booking and the preview alike, and books nothing."""
        body = {'move_line_ids': [settled.id, extra.id]}
        for path in ('reconcile-preview', 'reconcile'):
            with self.subTest(path=path):
                result = self.api('POST', f'{BANK_LINES}/{line_id}/{path}', json=body)
                self.assertRefused(result, 422, 'invalid', 'move_line_ids')
                self.assertEqual(result.json()['details'], {'move_line_id': extra.id})
        self.env.invalidate_all()
        self.assertFalse(self.env['account.bank.statement.line'].browse(line_id).is_reconciled)
        self.assertEqual(self.residuals(extra), [extra.amount_currency])

    def test_an_item_after_a_receipt_is_settled_is_refused_with_or_without_a_partner(self):
        sar = self.company.currency_id
        for partner in (self.partner, None):
            with self.subTest(partner=bool(partner)):
                first, extra = self.entry(100, 100, OPENED, currency=sar), self.entry(50, 50, OPENED, currency=sar)
                line = {'date': PAID, 'payment_ref': 'SAR receipt', 'amount': 100, **({'partner_id': partner.id} if partner else {})}
                line_id = self.statement([line])['lines'][0]['id']
                self.assert_refused_after_settled(line_id, first, extra)
                # in the other order the smaller item goes first and the larger one keeps what the line cannot take
                answer = self.reconcile_preview(line_id, move_line_ids=[extra.id, first.id])
                self.assertEqual(self.settled(answer), {extra.id: (50, 50, 0), first.id: (50, 50, 50)})
                self.assertTrue(answer['balanced'])

    def test_an_item_after_a_payment_is_settled_is_refused(self):
        sar = self.company.currency_id
        payable = self.partner.with_company(self.company).property_account_payable_id
        first = self.entry(-100, -100, OPENED, currency=sar, account=payable)
        extra = self.entry(-50, -50, OPENED, currency=sar, account=payable)
        line = {'date': PAID, 'payment_ref': 'SAR payment', 'partner_id': self.partner.id, 'amount': -100}
        line_id = self.statement([line])['lines'][0]['id']
        self.assert_refused_after_settled(line_id, first, extra)
        answer = self.reconcile_preview(line_id, move_line_ids=[extra.id, first.id])
        self.assertEqual(self.settled(answer), {extra.id: (-50, -50, 0), first.id: (-50, -50, -50)})

    def test_an_item_after_a_foreign_line_is_settled_in_its_currency_is_refused(self):
        # a USD journal: 100 USD worth 410 SAR at the table rate, settled in USD by a 100 USD item booked at 375 SAR; what
        # is left of it is company money only, and OCA would take the next item whole
        first, extra = self.entry(100, 375, OPENED), self.entry(50, 190, OPENED)
        line = {'date': PAID, 'payment_ref': 'USD journal receipt', 'partner_id': self.partner.id, 'amount': 100}
        line_id = self.statement([line], journal=self.usd_journal())['lines'][0]['id']
        self.assert_refused_after_settled(line_id, first, extra)

    # --- a third-currency item whose conversions pass the line's sign by a cent ----------------------------

    def eur_at(self, quotation):
        """The EUR quoted at ``quotation`` SAR on the day the lines are paid."""
        eur = self.env.ref('base.EUR')
        eur.active = True
        self.env['res.currency.rate'].create({'currency_id': eur.id, 'company_id': self.company.id, 'name': PAID, 'rate': 1 / quotation})
        return eur

    def overshot_line(self, sign):
        """A USD journal line of 100.07 USD (at 4.10) and a larger EUR item (at 4.05): OCA caps the item at 101.31 EUR, worth
        410.31 SAR, which is 100.08 USD back, one cent past the line. ``sign`` is 1 for a receipt, -1 for a payment."""
        eur = self.eur_at(4.05)
        account = None if sign > 0 else self.partner.with_company(self.company).property_account_payable_id
        item = self.entry(sign * 200, sign * 810, OPENED, currency=eur, account=account)
        extra = self.entry(sign * 50, sign * 50, OPENED, currency=self.company.currency_id, account=account)
        line = {'date': PAID, 'payment_ref': 'USD journal', 'partner_id': self.partner.id, 'amount': sign * 100.07}
        return self.statement([line], journal=self.usd_journal())['lines'][0]['id'], item, extra

    def check_overshot(self, sign):
        line_id, item, extra = self.overshot_line(sign)
        answer = self.reconcile_preview(line_id, move_line_ids=item.ids)
        [settled] = answer['items']
        # reproduced: what is left has passed the line's sign, in USD and in SAR
        self.assertEqual((settled['settled'], settled['open_residual']), (sign * 100.08, sign * 98.69))
        self.assertEqual((answer['left'], answer['left_company'], answer['balanced']), (sign * -0.01, sign * -0.02, False))
        # the item alone: the cent is not put on the partner silently, the booking asks for an account
        refused = self.api('POST', f'{BANK_LINES}/{line_id}/reconcile', json={'move_line_ids': item.ids})
        self.assertRefused(refused, 422, 'not_balanced')
        # a further item would be taken whole by OCA: it is refused, in the preview and the booking
        self.assert_refused_after_settled(line_id, item, extra)
        self.book(line_id, move_line_ids=item.ids, account_id=self.fees.id)
        self.assertEqual((self.residuals(item), self.write_off(line_id)), ([sign * 98.69], sign * 0.02))

    def test_a_receipt_a_third_currency_item_passes_by_a_cent_shows_the_cent_and_refuses_a_further_item(self):
        self.check_overshot(1)

    def test_a_payment_a_third_currency_item_passes_by_a_cent_shows_the_cent_and_refuses_a_further_item(self):
        self.check_overshot(-1)

    # --- a SAR journal with a line paid in USD -------------------------------------------------------------

    def test_a_sar_item_of_the_banks_sar_amount_settles_what_the_table_rate_gives(self):
        # 420 SAR paid as 100 USD, a table rate of 4.10, against a 420 SAR invoice
        item = self.entry(420, 420, OPENED, currency=self.company.currency_id)
        line_id = self.statement([self.usd_line()])['lines'][0]['id']
        answer = self.reconcile_preview(line_id, move_line_ids=item.ids)
        self.assertEqual(self.settled(answer), {item.id: (100, 410, 10)})
        self.assertEqual((answer['left'], answer['left_company'], answer['balanced']), (0, 10, False))
        self.book(line_id, move_line_ids=item.ids, account_id=self.fees.id)
        self.assertEqual((self.residuals(item), self.write_off(line_id)), ([10], -10))

    def test_two_sar_items_settle_a_line_paid_in_usd_in_the_order_given(self):
        sar = self.company.currency_id
        first, second = self.entry(205, 205, OPENED, currency=sar), self.entry(300, 300, OPENED, currency=sar)
        line_id = self.statement([self.usd_line()])['lines'][0]['id']
        answer = self.reconcile_preview(line_id, move_line_ids=[first.id, second.id])
        figures = self.settled(answer)
        self.assertEqual([figures[first.id][1:], figures[second.id][1:]], [(205, 0), (205, 95)])
        self.assertEqual((answer['left_company'], answer['balanced']), (10, False))
        self.book(line_id, move_line_ids=[first.id, second.id], account_id=self.fees.id)
        self.assertEqual((self.residuals(first, second), self.write_off(line_id)), ([0, 95], -10))
