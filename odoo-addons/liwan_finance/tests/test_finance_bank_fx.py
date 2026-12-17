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
