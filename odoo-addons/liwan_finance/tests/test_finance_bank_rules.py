# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Matching a bank statement with reconciliation rules: proposals, their confirmation and rejection, and the gates around them."""
from contextlib import contextmanager
from functools import partial
from inspect import unwrap
from time import monotonic
from unittest.mock import patch
from uuid import uuid4

from odoo import SUPERUSER_ID, Command, api
from odoo.models import Model
from odoo.service import model as service_model
from odoo.tests import TransactionCase, new_test_user, tagged

from .common import MANAGER_LOGIN, MANAGER_PASSWORD
from .oca_common import BANK, BANK_LINES, LiwanFinanceOcaCase
from .write_common import PASSWORD
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_finance.controllers import finance_bank
from odoo.addons.liwan_finance.models import bank_rule_engine
from odoo.addons.liwan_finance.models.approval_control import lock as approval_lock

RULES = '/api/v1/finance/reconcile-models'
SETTINGS = '/api/v1/finance/settings'


def refresh_statistics(env):
    """ANALYZE the accounting tables inside the test transaction, which alone holds the rows a test writes.

    Statistics taken before the test (an autoanalyze of the nearly empty template tables) make PostgreSQL plan stock's
    payment-state query (``account.move._compute_reconciled_payment_ids``, run when lines are created) as nested loops
    over its OR joins: minutes for a statement of two thousand lines, or not at all, depending on when autoanalyze ran.
    """
    env.flush_all()
    env.cr.execute('ANALYZE account_move, account_move_line, account_partial_reconcile, account_payment')


@contextmanager
def slow_patterns(seconds):
    """Every rule pattern takes one second on the clock the matching time of a request reads, and a request has ``seconds``:
    it may run ``int(seconds) + 1`` patterns before the next one is refused."""
    clock = [0.0]
    original = bank_rule_engine.search

    def slow(compiled, text):
        clock[0] += 1.0
        return original(compiled, text)

    with (
        patch.object(bank_rule_engine, 'monotonic', lambda: clock[0]),
        patch.object(bank_rule_engine, 'search', slow),
        patch.object(bank_rule_engine, 'MATCH_SECONDS', seconds),
    ):
        yield


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceBankRules(LiwanFinanceOcaCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.fees = cls.env['account.account'].with_company(cls.company).create({
            'code': '600931', 'name': 'Bank charges', 'account_type': 'expense',
        })
        cls.vat_included = cls.purchase_vat.copy({'name': 'Purchase VAT 15% included', 'price_include_override': 'tax_included'})

    def configure(self, **payload):
        revision = self.api('GET', SETTINGS).json()['revision']
        result = self.api('PATCH', SETTINGS, json={'revision': revision, **payload})
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def review(self):
        self.configure(auto_match_scope='rules_with_review')

    def rule(self, **overrides):
        body = {
            'name': 'Bank fees', 'match_label': 'contains', 'match_label_param': 'fee',
            'lines': [{'account_id': self.fees.id, 'amount_type': 'percentage', 'amount_string': 100, 'label': 'Bank fee'}],
            **overrides,
        }
        result = self.api('POST', RULES, json=body)
        self.assertEqual(result.status_code, 201, result.text)
        return result.json()

    def taxed_rule(self, **overrides):
        line = {'account_id': self.fees.id, 'amount_type': 'percentage', 'amount_string': 100, 'tax_ids': [self.vat_included.id]}
        return self.rule(**{'name': 'Taxed fees', 'match_label_param': 'vatfee', 'sequence': 5, 'lines': [line], **overrides})

    def statement(self, lines=None):
        lines = lines or [
            {'date': '2026-10-27', 'payment_ref': 'Bank fee October', 'amount': -50},
            {'date': '2026-10-28', 'payment_ref': 'Unknown deposit', 'amount': 200},
        ]
        body = {
            'journal_id': self.bank.id, 'date': '2026-10-31', 'name': 'October rules', 'balance_start': 0,
            'balance_end_real': sum(line['amount'] for line in lines), 'lines': lines,
        }
        result = self.api('POST', BANK, json=body)
        self.assertEqual(result.status_code, 201, result.text)
        detail = result.json()
        return detail, {line['payment_ref']: line['id'] for line in detail['lines']}

    def auto(self, statement_id, **body):
        result = self.api('POST', f'{BANK}/{statement_id}/auto-reconcile', json=body)
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def proposals(self, line_id):
        return self.env['liwan.finance.bank.proposal'].search([('statement_line_id', '=', line_id)])

    def confirm(self, line_id, proposal_id):
        return self.api('POST', f'{BANK_LINES}/{line_id}/proposal/confirm', json={'proposal_id': proposal_id})

    def reject(self, line_id, proposal_id, **body):
        return self.api('POST', f'{BANK_LINES}/{line_id}/proposal/reject', json={'proposal_id': proposal_id, **body})

    def ledger(self, line_id):
        """``{account id: balance}`` of the entry of a statement line."""
        line = self.env['account.bank.statement.line'].browse(line_id)
        totals = {}
        for item in line.move_id.line_ids:
            totals[item.account_id.id] = totals.get(item.account_id.id, 0) + item.balance
        return totals

    def proposed_fee(self):
        """A statement with a fee line and a rule that proposes for it; ``(statement, line id, proposal)``."""
        self.review()
        self.rule()
        statement, lines = self.statement()
        self.auto(statement['id'], apply=True)
        line_id = lines['Bank fee October']
        return statement, line_id, self.proposals(line_id)

    # --- the scope ------------------------------------------------------------------------------------

    def test_certain_only_ignores_the_rules_and_proposes_nothing(self):
        self.rule()
        statement, lines = self.statement()
        for apply in (False, True):
            plan = self.auto(statement['id'], apply=apply)
            self.assertEqual((plan['scope'], plan['proposed'], plan['matched']), ('certain_only', [], []))
            self.assertEqual({item['line_id']: item['reason'] for item in plan['review']}, {line: 'no_match' for line in lines.values()})
        self.assertFalse(self.proposals(lines['Bank fee October']))

    def test_the_scope_is_per_company_and_defaults_to_certain_only(self):
        self.assertEqual(self.api('GET', SETTINGS).json()['auto_match_scope'], 'certain_only')
        self.review()
        self.assertEqual(self.api('GET', SETTINGS).json()['auto_match_scope'], 'rules_with_review')
        other = self.env['liwan.finance.settings']._liwan_row(self.other_company)
        self.assertEqual(other.auto_match_scope, 'certain_only')

    def test_a_dry_run_reports_the_proposal_and_writes_nothing(self):
        self.review()
        rule = self.rule()
        statement, lines = self.statement()
        plan = self.auto(statement['id'])
        self.assertEqual((plan['scope'], plan['applied'], plan['matched']), ('rules_with_review', False, []))
        [proposed] = plan['proposed']
        self.assertEqual((proposed['line_id'], proposed['proposal_id'], proposed['rule']), (lines['Bank fee October'], None, {'id': rule['id'], 'name': 'Bank fees'}))
        self.assertEqual((proposed['total'], proposed['company_total'], proposed['balanced']), (50, 50, True))
        [booked] = proposed['lines']
        self.assertEqual(
            (booked['account']['id'], booked['amount'], booked['company_amount'], booked['label'], booked['taxes']),
            (self.fees.id, 50, 50, 'Bank fee', []),
        )
        self.assertEqual([item['reason'] for item in plan['review']], ['no_match'])
        self.assertFalse(self.proposals(lines['Bank fee October']))

    def test_applying_writes_one_pending_proposal_and_reconciles_nothing(self):
        statement, line_id, proposals = self.proposed_fee()
        self.assertEqual((len(proposals), proposals.state), (1, 'pending'))
        again = self.auto(statement['id'], apply=True)
        self.assertEqual(again['proposed'][0]['proposal_id'], proposals.id)
        self.assertEqual(len(self.proposals(line_id)), 1)
        detail = self.api('GET', f'{BANK}/{statement["id"]}').json()
        by_ref = {line['payment_ref']: line for line in detail['lines']}
        fee = by_ref['Bank fee October']
        self.assertEqual((fee['is_reconciled'], fee['proposal']['id'], fee['proposal']['state'], fee['proposal']['balanced']), (False, proposals.id, 'pending', True))
        self.assertEqual(set(fee['proposal']), {'id', 'state', 'rule', 'lines', 'total', 'company_total', 'balanced'})
        self.assertIsNone(by_ref['Unknown deposit']['proposal'])

    def test_a_certain_match_wins_over_a_rule_and_an_ambiguous_line_stays_for_review(self):
        self.review()
        self.rule(match_label='contains', match_label_param='Gulf', name='Anything Gulf')
        statement, lines = self.statement(lines=[
            {'date': '2026-10-26', 'payment_ref': 'Gulf Supplies bill', 'partner_id': self.vendor.id, 'amount': -460},
        ])
        plan = self.auto(statement['id'], apply=True)
        self.assertEqual((len(plan['matched']), plan['proposed'], plan['review']), (1, [], []))
        for _ in range(2):
            self.sale(self.partner, 100, '2026-11-30')
        ambiguous, ambiguous_lines = self.statement(lines=[
            {'date': '2026-10-28', 'payment_ref': 'Gulf receipt', 'partner_id': self.partner.id, 'amount': 115},
        ])
        plan = self.auto(ambiguous['id'], apply=True)
        self.assertEqual([(item['line_id'], item['reason']) for item in plan['review']], [(next(iter(ambiguous_lines.values())), 'ambiguous')])
        self.assertEqual(plan['proposed'], [])
        self.assertTrue(lines)

    def test_the_first_rule_by_sequence_that_fits_wins(self):
        self.review()
        broad = self.rule(name='Broad', match_label_param='fee', sequence=20)
        narrow = self.rule(name='Narrow', match_label_param='October', sequence=10)
        statement, _lines = self.statement()
        [proposed] = self.auto(statement['id'])['proposed']
        self.assertEqual(proposed['rule']['id'], narrow['id'])
        self.assertNotEqual(narrow['id'], broad['id'])

    def test_a_rule_that_does_not_clear_the_line_is_left_for_review(self):
        self.review()
        self.rule(lines=[{'account_id': self.fees.id, 'amount_type': 'percentage', 'amount_string': 60}])
        statement, lines = self.statement()
        plan = self.auto(statement['id'], apply=True)
        self.assertEqual(plan['proposed'], [])
        self.assertIn((lines['Bank fee October'], 'rule_unbalanced'), [(item['line_id'], item['reason']) for item in plan['review']])
        self.assertFalse(self.proposals(lines['Bank fee October']))

    def test_rule_conditions_choose_the_lines(self):
        self.review()
        for name, conditions, payment_ref, amount, fits in (
            ('lower', {'match_label': None, 'match_amount': 'lower', 'match_amount_max': -20}, 'Anything', -30, True),
            ('lower miss', {'match_label': None, 'match_amount': 'lower', 'match_amount_max': -40}, 'Anything', -30, False),
            ('greater', {'match_label': None, 'match_amount': 'greater', 'match_amount_min': 100}, 'Deposit A', 100, True),
            ('between', {'match_label': None, 'match_amount': 'between', 'match_amount_min': -60, 'match_amount_max': -40}, 'Anything', -50, True),
            ('between miss', {'match_label': None, 'match_amount': 'between', 'match_amount_min': -60, 'match_amount_max': -40}, 'Anything', -70, False),
            ('not contains', {'match_label': 'not_contains', 'match_label_param': 'refund'}, 'Plain fee', -10, True),
            ('not contains miss', {'match_label': 'not_contains', 'match_label_param': 'refund'}, 'Fee refund', -10, False),
            ('regex', {'match_label': 'match_regex', 'match_label_param': r'^FEE-\d+$'}, 'fee-123', -10, True),
            ('regex miss', {'match_label': 'match_regex', 'match_label_param': r'^FEE-\d+$'}, 'FEE-12 x', -10, False),
            ('wildcard text', {'match_label': 'contains', 'match_label_param': '%'}, 'A 100% fee', -10, True),
            ('wildcard miss', {'match_label': 'contains', 'match_label_param': '%'}, 'No sign', -10, False),
            ('partner', {'match_label': None, 'match_partner_ids': [self.vendor.id]}, 'Gulf', -10, True),
        ):
            with self.subTest(name=name):
                created = self.rule(name=name, **conditions)
                lines = [{'date': '2026-10-27', 'payment_ref': payment_ref, 'amount': amount}]
                if name == 'partner':
                    lines[0]['partner_id'] = self.vendor.id
                statement, _ = self.statement(lines)
                plan = self.auto(statement['id'])
                self.assertEqual([item['rule']['id'] for item in plan['proposed']], [created['id']] if fits else [])
                self.api('POST', f'{RULES}/{created["id"]}/archive', json={})

    def test_a_rule_for_a_journal_does_not_fit_another(self):
        self.review()
        other = self.env['account.journal'].create({
            'name': 'Second bank', 'code': 'BNK9', 'type': 'bank', 'company_id': self.company.id,
        })
        self.rule(match_journal_ids=[other.id])
        statement, _lines = self.statement()
        self.assertEqual(self.auto(statement['id'])['proposed'], [])

    def test_every_amount_type_books_its_share(self):
        self.review()
        self.rule(lines=[
            {'account_id': self.fees.id, 'amount_type': 'fixed', 'amount_string': 2.5, 'label': 'Fixed'},
            {'account_id': self.fees.id, 'amount_type': 'percentage_st_line', 'amount_string': 10, 'label': 'Share of line'},
            {'account_id': self.fees.id, 'amount_type': 'percentage', 'amount_string': 100, 'label': 'Rest'},
        ])
        statement, _lines = self.statement()
        [proposed] = self.auto(statement['id'])['proposed']
        self.assertEqual([(item['label'], item['amount']) for item in proposed['lines']], [('Fixed', 2.5), ('Share of line', 5), ('Rest', 42.5)])
        self.assertTrue(proposed['balanced'])

    def test_a_line_reads_its_amount_from_the_label(self):
        self.review()
        self.rule(lines=[
            {'account_id': self.fees.id, 'amount_type': 'regex', 'amount_string': r'FEE (\d+[.,]\d+)', 'label': 'Read'},
            {'account_id': self.fees.id, 'amount_type': 'percentage', 'amount_string': 100, 'label': 'Rest'},
        ])
        statement, _lines = self.statement(lines=[{'date': '2026-10-27', 'payment_ref': 'Bank fee FEE 12,50', 'amount': -50}])
        [proposed] = self.auto(statement['id'])['proposed']
        self.assertEqual([(item['label'], item['amount']) for item in proposed['lines']], [('Read', 12.5), ('Rest', 37.5)])

    def test_a_thousands_separator_in_the_label_is_not_read_as_a_decimal_mark(self):
        self.review()
        self.rule(lines=[
            {'account_id': self.fees.id, 'amount_type': 'regex', 'amount_string': 'FEE ([\\d.,\u066b\u066c]+)', 'label': 'Read'},
            {'account_id': self.fees.id, 'amount_type': 'percentage', 'amount_string': 100, 'label': 'Rest'},
        ])
        for text, read in (('FEE 1,250', 1250), ('FEE 1.250,50', 1250.5), ('FEE 1,250.50', 1250.5), ('FEE 12,50', 12.5), ('FEE \u0661\u066c\u0662\u0665\u0660\u066b\u0665', 1250.5)):
            with self.subTest(text=text):
                statement, _lines = self.statement(lines=[{'date': '2026-10-27', 'payment_ref': f'Bank fee {text}', 'amount': -1300}])
                [proposed] = self.auto(statement['id'])['proposed']
                self.assertEqual([(item['label'], item['amount']) for item in proposed['lines']], [('Read', read), ('Rest', 1300 - read)])

    def test_an_amount_in_the_label_that_can_be_read_two_ways_proposes_nothing(self):
        self.review()
        self.rule(lines=[
            {'account_id': self.fees.id, 'amount_type': 'regex', 'amount_string': r'FEE ([\d.,]+)', 'label': 'Read'},
            {'account_id': self.fees.id, 'amount_type': 'percentage', 'amount_string': 100, 'label': 'Rest'},
        ])
        for text in ('FEE 1,2,3', 'FEE 1.234,567,8', 'FEE 1,25.0.0', 'FEE 12.500'):
            with self.subTest(text=text):
                statement, _lines = self.statement(lines=[{'date': '2026-10-27', 'payment_ref': f'Bank fee {text}', 'amount': -1300}])
                plan = self.auto(statement['id'])
                self.assertEqual(plan['proposed'], [])
                self.assertEqual([item['reason'] for item in plan['review']], ['no_match'])

    def test_a_later_rule_still_proposes_when_an_earlier_one_cannot_read_the_amount(self):
        self.review()
        self.rule(name='Reads', sequence=1, lines=[
            {'account_id': self.fees.id, 'amount_type': 'regex', 'amount_string': r'FEE ([\d.,]+)', 'label': 'Read'},
            {'account_id': self.fees.id, 'amount_type': 'percentage', 'amount_string': 100, 'label': 'Rest'},
        ])
        whole = self.rule(name='Whole', sequence=2)
        statement, _lines = self.statement(lines=[{'date': '2026-10-27', 'payment_ref': 'Bank fee FEE 12.500', 'amount': -50}])
        [proposed] = self.auto(statement['id'])['proposed']
        self.assertEqual(proposed['rule']['id'], whole['id'])

    # --- the time of matching and what a statement shows ----------------------------------------------

    def test_a_request_matches_rules_for_a_bounded_time_and_says_which_lines_are_left(self):
        self.review()
        self.rule()
        statement, lines = self.statement(lines=[{'date': '2026-10-27', 'payment_ref': f'Bank fee {number}', 'amount': -10 - number} for number in range(6)])
        original, tried = finance_bank.first_match, []

        def first_match(*args, **kwargs):
            tried.append(True)
            if len(tried) > 2:
                raise bank_rule_engine.MatchTimeSpentError
            return original(*args, **kwargs)

        with patch.object(finance_bank, 'first_match', first_match):
            plan = self.auto(statement['id'], apply=True)
        self.assertEqual(len(plan['proposed']), 2)
        left = [item for item in plan['review'] if item['reason'] == 'failed']
        self.assertEqual(len(left), 4)
        self.assertTrue(all('time' in item['message'] for item in left))
        self.assertEqual(len(self.env['liwan.finance.bank.proposal'].search([('statement_line_id', 'in', list(lines.values()))])), 2)
        # nothing was lost: the lines left are matched by the next run
        again = self.auto(statement['id'], apply=True)
        self.assertEqual((len(again['proposed']), [item['reason'] for item in again['review']]), (6, []))

    def test_two_thousand_worst_case_lines_are_answered_within_the_time_of_a_request(self):
        self.review()
        self.rule(match_label='match_regex', match_label_param='a*a*b', name='Worst accepted')
        lines = [
            Command.create({'journal_id': self.bank.id, 'date': '2026-10-28', 'payment_ref': 'a' * 128, 'amount': -10 - number})
            for number in range(2000)
        ]
        statement = self.env['account.bank.statement'].with_company(self.company).create({'date': '2026-10-31', 'line_ids': lines[:100]})
        refresh_statistics(self.env)
        statement.write({'line_ids': lines[100:]})
        started = monotonic()
        with patch.object(bank_rule_engine, 'MATCH_SECONDS', 1.0):
            plan = self.auto(statement.id)
        self.assertLess(monotonic() - started, 60)
        self.assertEqual(plan['proposed'], [])
        reasons = {item['reason'] for item in plan['review']}
        self.assertEqual(len(plan['review']), 2000)
        self.assertTrue(reasons <= {'no_match', 'failed'} and 'failed' in reasons, reasons)
        self.assertTrue(all('time' in item['message'] for item in plan['review'] if item['reason'] == 'failed'))

    def test_a_statement_too_large_for_one_run_is_finished_by_the_next_ones_and_loses_no_proposal(self):
        self.review()
        self.rule()
        detail, _lines = self.statement(lines=[
            {'date': '2026-10-27', 'payment_ref': f'Bank fee {number}', 'amount': -10 - number} for number in range(6)
        ])
        # the order a statement's lines are matched in
        ids = sorted((line['id'] for line in detail['lines']), reverse=True)
        original = finance_bank.first_match

        def run(allowed):
            """An apply run in which only ``allowed`` lines are matched before the time is spent; the lines it tried in order."""
            tried = []

            def first_match(line, *args, **kwargs):
                tried.append(line.id)
                if len(tried) > allowed:
                    raise bank_rule_engine.MatchTimeSpentError
                return original(line, *args, **kwargs)

            with patch.object(finance_bank, 'first_match', first_match):
                return self.auto(detail['id'], apply=True), tried

        first, tried = run(2)
        self.assertEqual((tried, [item['line_id'] for item in first['proposed']]), (ids, ids[:2]))
        self.assertEqual([(item['line_id'], item['reason']) for item in first['review']], [(line_id, 'failed') for line_id in ids[2:]])
        kept = {line_id: self.proposals(line_id).id for line_id in ids[:2]}
        # the lines without a proposal go first; the two that have one wait behind them and keep it, unreported
        second, tried = run(2)
        self.assertEqual((tried, [item['line_id'] for item in second['proposed']]), (ids[2:] + ids[:2], ids[2:4]))
        self.assertEqual([(item['line_id'], item['reason']) for item in second['review']], [(line_id, 'failed') for line_id in ids[4:]])
        self.assertEqual({line_id: self.proposals(line_id).id for line_id in ids[:2]}, kept)
        kept |= {line_id: self.proposals(line_id).id for line_id in ids[2:4]}
        third, tried = run(2)
        self.assertEqual((tried, [item['line_id'] for item in third['proposed']], third['review']), (ids[4:] + ids[:4], ids[4:], []))
        self.assertEqual({line_id: self.proposals(line_id).id for line_id in ids[:4]}, kept)
        self.assertEqual([self.proposals(line_id).state for line_id in ids], ['pending'] * 6)

    def test_the_patterns_of_a_rule_are_checked_one_by_one_against_the_time_of_the_request(self):
        self.review()
        self.rule(lines=[
            {'account_id': self.fees.id, 'amount_type': 'regex', 'amount_string': rf'{name} (\d+)', 'label': name} for name in 'ABC'
        ])
        statement, lines = self.statement(lines=[{'date': '2026-10-27', 'payment_ref': 'Bank fee A 10 B 20 C 30', 'amount': -60}])
        with slow_patterns(1):  # two patterns run, the third is refused inside the one rule that holds them
            plan = self.auto(statement['id'], apply=True)
        self.assertEqual(plan['proposed'], [])
        self.assertEqual([(item['reason'], 'time' in item['message']) for item in plan['review']], [('failed', True)])
        self.assertFalse(self.proposals(next(iter(lines.values()))))
        with slow_patterns(2):
            [proposed] = self.auto(statement['id'], apply=True)['proposed']
        self.assertEqual([item['amount'] for item in proposed['lines']], [10, 20, 30])

    def proposed_with_read_amounts(self, count, **rule):
        """A statement of ``count`` fee lines whose amount is read from the label, each with a pending proposal."""
        self.review()
        self.rule(lines=[
            {'account_id': self.fees.id, 'amount_type': 'regex', 'amount_string': r'FEE (\d+[.,]\d+)', 'label': 'Read'},
            {'account_id': self.fees.id, 'amount_type': 'percentage', 'amount_string': 100, 'label': 'Rest'},
        ], **rule)
        statement, _lines = self.statement(lines=[
            {'date': '2026-10-27', 'payment_ref': f'Bank fee FEE {10 + number}.50', 'amount': -50 - number} for number in range(count)
        ])
        self.assertEqual(len(self.auto(statement['id'], apply=True)['proposed']), count)
        return statement, [line['id'] for line in statement['lines']]

    def test_a_statement_shows_the_proposals_it_could_compute_in_the_time_of_the_request_and_the_rest_as_clearing_nothing(self):
        statement, _ids = self.proposed_with_read_amounts(4)
        with slow_patterns(1):
            shown = self.api('GET', f'{BANK}/{statement["id"]}').json()['lines']
        self.assertEqual([line['proposal']['balanced'] for line in shown], [True, True, False, False])
        self.assertEqual([len(line['proposal']['lines']) for line in shown], [2, 2, 0, 0])
        shown = self.api('GET', f'{BANK}/{statement["id"]}').json()['lines']
        self.assertEqual([line['proposal']['balanced'] for line in shown], [True] * 4)

    def test_a_batch_confirmation_shares_the_time_of_the_request_and_names_the_proposals_left(self):
        statement, ids = self.proposed_with_read_amounts(3, match_label='match_regex', match_label_param='fee')
        proposals = {line_id: self.proposals(line_id).id for line_id in ids}
        with slow_patterns(1):  # the label and the amount of the first line use the two patterns of the request
            result = self.api('POST', f'{BANK}/{statement["id"]}/proposals/confirm', json={'proposal_ids': list(proposals.values())})
        self.assertEqual(result.status_code, 200, result.text)
        body = result.json()
        self.assertEqual([line['id'] for line in body['confirmed']], ids[:1])
        self.assertEqual([(item['line_id'], item['code']) for item in body['failed']], [(line_id, 'time_spent') for line_id in ids[1:]])
        self.assertTrue(all('time' in item['message'] for item in body['failed']))
        self.assertEqual([self.proposals(line_id).state for line_id in ids], ['confirmed', 'pending', 'pending'])
        again = self.api('POST', f'{BANK}/{statement["id"]}/proposals/confirm', json={'proposal_ids': list(proposals.values())[1:]})
        self.assertEqual([line['id'] for line in again.json()['confirmed']], ids[1:])

    def test_one_confirmation_or_manual_booking_whose_patterns_find_the_time_spent_is_503_and_leaves_nothing_behind(self):
        _statement, ids = self.proposed_with_read_amounts(1, match_label='match_regex', match_label_param='fee')
        rule_id = self.proposals(ids[0]).reconcile_model_id.id
        with slow_patterns(0):  # the label pattern runs, the amount pattern is refused
            self.assertRefused(self.confirm(ids[0], self.proposals(ids[0]).id), 503, 'time_spent')
        with patch.object(bank_rule_engine, 'MATCH_SECONDS', -1.0):
            self.assertRefused(self.api('POST', f'{BANK_LINES}/{ids[0]}/reconcile', json={'reconcile_model_id': rule_id}), 503, 'time_spent')
        self.assertEqual(self.proposals(ids[0]).mapped('state'), ['pending'])
        self.assertEqual(self.confirm(ids[0], self.proposals(ids[0]).id).status_code, 200)

    def test_a_line_whose_rule_changes_gets_a_new_proposal_and_the_old_id_is_409(self):
        _statement, line_id, old = self.proposed_fee()
        old_id = old.id
        self.rule(name='Earlier rule', sequence=1)
        statement = self.proposals(line_id).statement_line_id.statement_id
        [proposed] = self.auto(statement.id, apply=True)['proposed']
        [new] = self.proposals(line_id)
        self.assertEqual((new.state, new.reconcile_model_id.name, proposed['proposal_id']), ('pending', 'Earlier rule', new.id))
        self.assertNotEqual(new.id, old_id)
        self.assertRefused(self.confirm(line_id, old_id), 409, 'conflict')
        self.assertEqual(self.confirm(line_id, new.id).status_code, 200)

    def test_a_statement_shows_no_proposal_outside_review_and_shows_one_whose_rule_cannot_propose_as_clearing_nothing(self):
        statement, line_id, proposal = self.proposed_fee()
        shown = self.api('GET', f'{BANK}/{statement["id"]}').json()['lines']
        self.assertEqual({line['id']: line['proposal'] is not None for line in shown}[line_id], True)
        proposal.reconcile_model_id.match_label = 'match_regex'
        proposal.reconcile_model_id.match_label_param = r'(a+)+$'
        result = self.api('GET', f'{BANK}/{statement["id"]}')
        self.assertEqual(result.status_code, 200, result.text)
        [kept] = [line['proposal'] for line in result.json()['lines'] if line['id'] == line_id]
        self.assertEqual((kept['id'], kept['balanced'], kept['lines']), (proposal.id, False, []))
        proposal.reconcile_model_id.match_label = 'contains'
        self.env['liwan.finance.settings']._liwan_row(self.company).auto_match_scope = 'certain_only'
        shown = self.api('GET', f'{BANK}/{statement["id"]}').json()['lines']
        self.assertEqual([line['proposal'] for line in shown], [None, None])
        self.assertRefused(self.confirm(line_id, proposal.id), 422, 'rules_disabled')

    # --- confirming and rejecting ---------------------------------------------------------------------

    def test_confirming_books_the_rule_and_the_line_is_reconciled(self):
        statement, line_id, proposal = self.proposed_fee()
        result = self.confirm(line_id, proposal.id)
        self.assertEqual(result.status_code, 200, result.text)
        body = result.json()
        self.assertEqual((body['is_reconciled'], body['amount_residual'], body['proposal']), (True, 0, None))
        self.assertEqual(proposal.state, 'confirmed')
        self.assertEqual((proposal.decided_by_id, bool(proposal.decided_at)), (self.manager, True))
        self.assertEqual(self.ledger(line_id)[self.fees.id], 50)
        events = self.env['liwan.finance.audit.event'].search([('res_id', '=', line_id), ('action', '=', 'bank_proposal_confirmed')])
        self.assertEqual(len(events), 1)
        self.assertEqual(self.confirm(line_id, proposal.id).status_code, 422)
        self.assertEqual(statement['id'], self.env['account.bank.statement.line'].browse(line_id).statement_id.id)

    def test_a_confirmed_line_can_be_unreconciled_and_reopens(self):
        _statement, line_id, proposal = self.proposed_fee()
        self.confirm(line_id, proposal.id)
        result = self.api('POST', f'{BANK_LINES}/{line_id}/unreconcile', json={})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertFalse(result.json()['is_reconciled'])
        self.assertNotIn(self.fees.id, self.ledger(line_id))
        self.assertEqual(proposal.state, 'confirmed')

    def test_a_taxed_rule_books_the_base_the_tax_and_its_cost_center(self):
        self.review()
        plan = self.env['account.analytic.plan'].create({'name': 'Rules plan taxed'})
        center = self.env['account.analytic.account'].create({'name': 'Rules HQ taxed', 'plan_id': plan.id, 'company_id': self.company.id})
        self.taxed_rule(lines=[{
            'account_id': self.fees.id, 'amount_type': 'percentage', 'amount_string': 100, 'tax_ids': [self.vat_included.id],
            'analytic_distribution': {str(center.id): 100},
        }])
        statement, lines = self.statement(lines=[{'date': '2026-10-27', 'payment_ref': 'Bank vatfee', 'amount': -115}])
        [proposed] = self.auto(statement['id'], apply=True)['proposed']
        self.assertEqual([item['amount'] for item in proposed['lines']], [100, 15])
        self.assertEqual(proposed['lines'][0]['taxes'], [{'id': self.vat_included.id, 'name': self.vat_included.name}])
        self.assertEqual(proposed['lines'][0]['analytic_distribution'][0]['account']['id'], center.id)
        line_id = lines['Bank vatfee']
        result = self.confirm(line_id, proposed['proposal_id'])
        self.assertEqual(result.status_code, 200, result.text)
        items = self.env['account.bank.statement.line'].browse(line_id).move_id.line_ids
        self.assertEqual(sum(items.mapped('balance')), 0)
        base = items.filtered(lambda item: item.account_id == self.fees)
        self.assertEqual((base.balance, base.tax_ids, base.analytic_distribution), (100, self.vat_included, {str(center.id): 100}))
        tax_line = items.filtered('tax_line_id')
        self.assertEqual((tax_line.balance, tax_line.tax_line_id), (15, self.vat_included))

    def test_a_rule_that_does_not_clear_the_leftover_is_previewed_as_not_clearing_and_refused_at_booking(self):
        rule = self.taxed_rule(lines=[{
            'account_id': self.fees.id, 'amount_type': 'percentage', 'amount_string': 100, 'tax_ids': [self.purchase_vat.id],
        }])
        _statement, lines = self.statement(lines=[{'date': '2026-10-27', 'payment_ref': 'Bank vatfee', 'amount': -115}])
        line_id = lines['Bank vatfee']
        preview = self.api('POST', f'{BANK_LINES}/{line_id}/reconcile-preview', json={'reconcile_model_id': rule['id']})
        self.assertEqual((preview.status_code, preview.json()['balanced']), (200, False), preview.text)
        refused = self.api('POST', f'{BANK_LINES}/{line_id}/reconcile', json={'reconcile_model_id': rule['id']})
        self.assertRefused(refused, 422, 'not_balanced', 'reconcile_model_id')

    def test_a_tax_that_is_not_in_the_amount_leaves_the_rule_unbalanced(self):
        self.review()
        self.taxed_rule(lines=[{
            'account_id': self.fees.id, 'amount_type': 'percentage', 'amount_string': 100, 'tax_ids': [self.purchase_vat.id],
        }])
        statement, lines = self.statement(lines=[{'date': '2026-10-27', 'payment_ref': 'Bank vatfee', 'amount': -115}])
        plan = self.auto(statement['id'])
        self.assertEqual(plan['proposed'], [])
        self.assertEqual([(item['line_id'], item['reason']) for item in plan['review']], [(lines['Bank vatfee'], 'rule_unbalanced')])

    def test_rejecting_keeps_the_rule_from_being_proposed_again_and_the_next_rule_applies(self):
        statement, line_id, proposal = self.proposed_fee()
        second = self.rule(name='Second', match_label_param='Bank', sequence=50)
        result = self.reject(line_id, proposal.id, reason='not a fee')
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual((result.json()['proposal'], result.json()['is_reconciled']), (None, False))
        self.assertEqual((proposal.state, proposal.rejection_reason, proposal.decided_by_id), ('rejected', 'not a fee', self.manager))
        plan = self.auto(statement['id'], apply=True)
        [proposed] = plan['proposed']
        self.assertEqual(proposed['rule']['id'], second['id'])
        self.assertEqual(sorted(self.proposals(line_id).mapped('state')), ['pending', 'rejected'])
        pending = self.proposals(line_id).filtered(lambda item: item.state == 'pending')
        self.assertEqual(self.reject(line_id, pending.id).status_code, 200)
        plan = self.auto(statement['id'], apply=True)
        self.assertEqual(plan['proposed'], [])
        self.assertEqual(sorted(self.proposals(line_id).mapped('state')), ['rejected', 'rejected'])
        self.assertEqual(self.env['liwan.finance.audit.event'].search_count([('res_id', '=', line_id), ('action', '=', 'bank_proposal_rejected')]), 2)

    def test_a_stale_or_unknown_proposal_is_409_and_a_reconciled_line_422(self):
        _statement, line_id, proposal = self.proposed_fee()
        self.assertRefused(self.confirm(line_id, proposal.id + 1000), 409, 'conflict')
        self.assertRefused(self.reject(line_id, proposal.id + 1000), 409, 'conflict')
        self.assertRefused(self.api('POST', f'{BANK_LINES}/{line_id}/proposal/confirm', json={}), 422, 'invalid', 'proposal_id')
        self.assertRefused(self.api('POST', f'{BANK_LINES}/{line_id}/proposal/confirm', json={'proposal_id': proposal.id, 'x': 1}), 422, 'invalid', 'x')
        self.assertRefused(self.reject(line_id, proposal.id, reason=5), 422, 'invalid', 'reason')
        self.assertEqual(self.confirm(line_id, proposal.id).status_code, 200)
        self.assertRefused(self.confirm(line_id, proposal.id), 422, 'invalid_state')
        self.assertRefused(self.reject(line_id, proposal.id), 422, 'invalid_state')

    def test_an_archived_rule_loses_its_pending_proposals_and_a_rule_left_incomplete_is_refused(self):
        _statement, line_id, proposal = self.proposed_fee()
        rule = proposal.reconcile_model_id
        self.api('POST', f'{RULES}/{rule.id}/archive', json={})
        self.assertFalse(self.proposals(line_id))
        self.api('POST', f'{RULES}/{rule.id}/unarchive', json={})
        statement = self.env['account.bank.statement.line'].browse(line_id).statement_id
        self.auto(statement.id, apply=True)
        pending = self.proposals(line_id)
        rule.line_ids.account_id = False
        self.assertRefused(self.confirm(line_id, pending.id), 422, 'rule_inactive')

    def test_a_rule_that_no_longer_fits_the_line_is_refused_at_confirmation(self):
        _statement, line_id, proposal = self.proposed_fee()
        rule = proposal.reconcile_model_id
        rule.match_label_param = 'something else'
        self.assertRefused(self.confirm(line_id, proposal.id), 422, 'rule_inactive')
        rule.match_label_param = 'fee'
        rule.match_amount, rule.match_amount_min = 'greater', 0
        self.assertRefused(self.confirm(line_id, proposal.id), 422, 'rule_inactive')
        self.assertEqual(proposal.state, 'pending')
        self.assertFalse(self.env['account.bank.statement.line'].browse(line_id).is_reconciled)
        rule.match_amount = False
        self.assertEqual(self.confirm(line_id, proposal.id).status_code, 200)

    def test_changing_a_rule_through_the_api_removes_the_proposals_it_made(self):
        for change in ({'match_label_param': 'October'}, {'lines': [{'account_id': self.fees.id, 'amount_type': 'percentage', 'amount_string': 100}]}):
            with self.subTest(change=change):
                _statement, line_id, proposal = self.proposed_fee()
                rule_id, proposal_id = proposal.reconcile_model_id.id, proposal.id
                self.assertEqual(self.api('PATCH', f'{RULES}/{rule_id}', json={'name': 'Renamed'}).status_code, 200)
                self.assertEqual(self.proposals(line_id).state, 'pending')
                self.assertEqual(self.api('PATCH', f'{RULES}/{rule_id}', json=change).status_code, 200)
                self.assertFalse(self.proposals(line_id))
                self.assertRefused(self.confirm(line_id, proposal_id), 409, 'conflict')
                self.api('POST', f'{RULES}/{rule_id}/archive', json={})

    def test_a_line_that_became_ambiguous_loses_its_old_pending_proposal(self):
        self.review()
        self.rule(match_label_param='Gulf', name='Anything Gulf')
        statement, lines = self.statement(lines=[
            {'date': '2026-10-28', 'payment_ref': 'Gulf receipt', 'partner_id': self.partner.id, 'amount': 115},
        ])
        line_id = next(iter(lines.values()))
        self.assertEqual(len(self.auto(statement['id'], apply=True)['proposed']), 1)
        self.assertEqual(self.proposals(line_id).state, 'pending')
        for _ in range(2):
            self.sale(self.partner, 100, '2026-11-30')
        dry = self.auto(statement['id'])
        self.assertEqual([item['reason'] for item in dry['review']], ['ambiguous'])
        self.assertEqual(self.proposals(line_id).state, 'pending')
        applied = self.auto(statement['id'], apply=True)
        self.assertEqual([(item['line_id'], item['reason']) for item in applied['review']], [(line_id, 'ambiguous')])
        self.assertFalse(self.proposals(line_id))

    def test_a_stored_rule_with_an_unsafe_pattern_proposes_nothing_and_is_refused_by_hand(self):
        self.review()
        record = self.env['account.reconcile.model'].browse(self.rule(match_label='match_regex', match_label_param=r'^Bank fee')['id'])
        statement, lines = self.statement()
        self.assertEqual(len(self.auto(statement['id'])['proposed']), 1)
        record.match_label_param = r'(a+)+$'
        self.assertEqual(self.auto(statement['id'])['proposed'], [])
        record.match_label_param = r'^Bank fee'
        record.line_ids.write({'amount_type': 'regex', 'amount_string': r'((\d+)+)x'})
        self.assertEqual(self.auto(statement['id'])['proposed'], [])
        result = self.api('POST', f'{BANK_LINES}/{lines["Bank fee October"]}/reconcile', json={'reconcile_model_id': record.id})
        self.assertRefused(result, 422, 'invalid', 'reconcile_model_id')

    def test_leaving_review_rejects_a_confirmation_and_clears_pending_proposals(self):
        _statement, line_id, proposal = self.proposed_fee()
        self.configure(auto_match_scope='certain_only')
        self.assertFalse(self.proposals(line_id))
        self.assertRefused(self.confirm(line_id, proposal.id), 422, 'rules_disabled')

    def test_a_manual_reconciliation_clears_the_pending_proposal(self):
        _statement, line_id, proposal = self.proposed_fee()
        result = self.api('POST', f'{BANK_LINES}/{line_id}/reconcile', json={'account_id': self.fees.id})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertFalse(proposal.exists())

    def test_a_rule_books_the_leftover_of_a_manual_reconciliation(self):
        rule = self.rule(match_label_param='nothing')
        invoice = self.sale(self.partner, 100, '2026-11-30')
        item = self.receivable(invoice)
        statement, lines = self.statement(lines=[
            {'date': '2026-10-28', 'payment_ref': 'Receipt with extra', 'partner_id': self.partner.id, 'amount': 130},
        ])
        # the invoice is 115: the 15 over it is booked by the rule on the fees account, as a credit
        result = self.api('POST', f'{BANK_LINES}/{lines["Receipt with extra"]}/reconcile', json={'move_line_ids': item.ids, 'reconcile_model_id': rule['id']})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()['is_reconciled'], True)
        self.assertEqual(self.ledger(lines['Receipt with extra'])[self.fees.id], -15)
        self.assertEqual(statement['id'], self.env['account.bank.statement.line'].browse(lines['Receipt with extra']).statement_id.id)

    def receivable(self, invoice):
        return invoice.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable')

    def test_a_rule_alone_on_a_line_and_the_refusals_of_the_rule_option(self):
        rule = self.rule(match_label_param='nothing')
        _statement, lines = self.statement()
        line_id = lines['Bank fee October']
        result = self.api('POST', f'{BANK_LINES}/{line_id}/reconcile', json={'reconcile_model_id': rule['id']})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(self.ledger(line_id)[self.fees.id], 50)
        other = lines['Unknown deposit']
        for body, field in (
            ({'reconcile_model_id': rule['id'], 'account_id': self.fees.id}, 'reconcile_model_id'),
            ({'reconcile_model_id': 999999}, 'reconcile_model_id'),
        ):
            with self.subTest(body=body):
                self.assertRefused(self.api('POST', f'{BANK_LINES}/{other}/reconcile', json=body), 422, 'invalid', field)
        # a rule of 100 percent books a 200 deposit as a credit on the fees account, which still clears it
        self.assertEqual(self.api('POST', f'{BANK_LINES}/{other}/reconcile', json={'reconcile_model_id': rule['id']}).status_code, 200)
        self.assertEqual(self.ledger(other)[self.fees.id], -200)

    # --- the gates ------------------------------------------------------------------------------------

    def test_a_tax_lock_refuses_a_taxed_rule_but_not_an_untaxed_one(self):
        self.review()
        self.rule(match_label_param='plain')
        self.taxed_rule()
        statement, lines = self.statement(lines=[
            {'date': '2026-10-27', 'payment_ref': 'Bank fee plain', 'amount': -50},
            {'date': '2026-10-27', 'payment_ref': 'Bank vatfee', 'amount': -115},
        ])
        plan = self.auto(statement['id'], apply=True)
        proposals = {item['line_id']: item['proposal_id'] for item in plan['proposed']}
        self.assertEqual(len(proposals), 2)
        self.force_lock('2026-10-31', field='tax_lock_date')
        taxed = self.confirm(lines['Bank vatfee'], proposals[lines['Bank vatfee']])
        self.assertRefused(taxed, 422, 'period_locked')
        self.assertEqual(self.proposals(lines['Bank vatfee']).state, 'pending')
        self.assertEqual(self.confirm(lines['Bank fee plain'], proposals[lines['Bank fee plain']]).status_code, 200)
        again = self.auto(statement['id'], apply=True)
        self.assertEqual([(item['line_id'], item['reason']) for item in again['review']], [(lines['Bank vatfee'], 'failed')])
        self.assertEqual(again['proposed'], [])
        self.assertFalse(self.proposals(lines['Bank vatfee']))

    def test_a_fiscal_lock_moved_after_the_proposal_blocks_the_confirmation_but_not_the_rejection(self):
        _statement, line_id, proposal = self.proposed_fee()
        self.force_lock('2026-10-31')
        self.assertRefused(self.confirm(line_id, proposal.id), 422, 'period_locked')
        self.assertEqual(self.reject(line_id, proposal.id).status_code, 200)

    def test_a_proposal_of_a_closed_period_is_not_made(self):
        self.review()
        self.rule()
        statement, lines = self.statement()
        self.force_lock('2026-10-31')
        plan = self.auto(statement['id'], apply=True)
        self.assertEqual(plan['proposed'], [])
        self.assertEqual(
            {item['line_id']: item['reason'] for item in plan['review']},
            {lines['Bank fee October']: 'failed', lines['Unknown deposit']: 'no_match'},
        )

    def test_bank_manage_is_needed_to_decide_and_bank_read_cannot(self):
        _statement, line_id, proposal = self.proposed_fee()
        self.user_with('proposal_reader', ['finance.bank.read'])
        self.authenticate('proposal_reader', PASSWORD)
        self.assertRefused(self.confirm(line_id, proposal.id), 403, 'forbidden')
        self.assertRefused(self.reject(line_id, proposal.id), 403, 'forbidden')
        self.assertRefused(self.api('POST', f'{BANK}/1/proposals/confirm', json={'proposal_ids': [1]}), 403, 'forbidden')
        detail = self.api('GET', f'{BANK}/{self.env["account.bank.statement.line"].browse(line_id).statement_id.id}')
        self.assertEqual(detail.status_code, 200)
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)

    def test_another_company_has_no_such_proposal_line(self):
        _statement, _line_id, proposal = self.proposed_fee()
        foreign = self.env['account.bank.statement'].with_company(self.other_company).create({
            'date': '2026-10-31', 'line_ids': [Command.create({'journal_id': self.other_bank.id, 'date': '2026-10-31', 'payment_ref': 'x', 'amount': -1})],
        })
        line = foreign.line_ids
        self.assertRefused(self.confirm(line.id, proposal.id), 404, 'not_found')
        self.assertRefused(self.reject(line.id, proposal.id), 404, 'not_found')
        self.assertRefused(self.api('POST', f'{BANK}/{foreign.id}/proposals/confirm', json={'proposal_ids': [proposal.id]}), 404, 'not_found')

    # --- the batch ------------------------------------------------------------------------------------

    def test_a_batch_confirms_what_it_can_and_names_the_rest(self):
        self.review()
        self.rule()
        statement, lines = self.statement(lines=[
            {'date': '2026-10-27', 'payment_ref': 'Bank fee one', 'amount': -50},
            {'date': '2026-10-27', 'payment_ref': 'Bank fee two', 'amount': -60},
            {'date': '2026-10-27', 'payment_ref': 'Bank fee three', 'amount': -70},
        ])
        self.auto(statement['id'], apply=True)
        proposals = {name: self.proposals(line_id) for name, line_id in lines.items()}
        self.reject(lines['Bank fee three'], proposals['Bank fee three'].id)
        ids = [proposal.id for proposal in proposals.values()]
        result = self.api('POST', f'{BANK}/{statement["id"]}/proposals/confirm', json={'proposal_ids': ids})
        self.assertEqual(result.status_code, 200, result.text)
        body = result.json()
        self.assertEqual(sorted(line['payment_ref'] for line in body['confirmed']), ['Bank fee one', 'Bank fee two'])
        self.assertEqual([(item['line_id'], item['code']) for item in body['failed']], [(lines['Bank fee three'], 'conflict')])
        self.assertEqual(set(body['failed'][0]), {'proposal_id', 'line_id', 'code', 'message'})
        self.assertEqual(self.env['liwan.finance.audit.event'].search_count([('res_id', '=', statement['id']), ('action', '=', 'bank_proposals_batch_confirmed')]), 1)
        for bad in ({'proposal_ids': []}, {'proposal_ids': [ids[0], ids[0]]}, {'proposal_ids': [999999]}, {'proposal_ids': 'x'}, {}):
            with self.subTest(body=bad):
                self.assertRefused(self.api('POST', f'{BANK}/{statement["id"]}/proposals/confirm', json=bad), 422, 'invalid')

    # --- switching the scope --------------------------------------------------------------------------

    def test_switching_to_review_turns_automatic_rules_into_manual_ones_without_sudo(self):
        active = self.env['account.reconcile.model'].browse(self.rule(name='Active')['id'])
        archived = self.env['account.reconcile.model'].browse(self.rule(name='Archived', match_label_param='x')['id'])
        archived.active = False
        (active | archived).write({'trigger': 'auto_reconcile'})
        self.user_with('setup_only', ['finance.setup.read', 'finance.setup.manage'])
        self.authenticate('setup_only', PASSWORD)
        revision = self.api('GET', SETTINGS).json()['revision']
        result = self.api('PATCH', SETTINGS, json={'auto_match_scope': 'rules_with_review', 'revision': revision})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual((active | archived).mapped('trigger'), ['manual', 'manual'])
        event = self.env['liwan.finance.audit.event'].search([('action', '=', 'finance_settings_changed')], order='id desc', limit=1)
        self.assertIn('auto_match_scope: certain_only>rules_with_review', event.outcome)
        self.assertIn('2 reconcile rules set to manual', event.outcome)
        # a stale revision refuses the switch and changes nothing
        stale = self.api('PATCH', SETTINGS, json={'auto_match_scope': 'certain_only', 'revision': revision})
        self.assertRefused(stale, 409, 'conflict')

    def test_switching_back_keeps_the_rules_and_removes_pending_proposals(self):
        statement, line_id, proposal = self.proposed_fee()
        rule = proposal.reconcile_model_id
        self.user_with('setup_only', ['finance.setup.read', 'finance.setup.manage'])
        self.authenticate('setup_only', PASSWORD)
        revision = self.api('GET', SETTINGS).json()['revision']
        result = self.api('PATCH', SETTINGS, json={'auto_match_scope': 'certain_only', 'revision': revision})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertFalse(self.proposals(line_id))
        self.assertTrue(rule.exists() and rule.active)
        event = self.env['liwan.finance.audit.event'].search([('action', '=', 'finance_settings_changed')], order='id desc', limit=1)
        self.assertIn('1 pending proposals removed', event.outcome)
        self.assertTrue(statement)

    def test_only_a_setup_manager_of_the_company_and_its_parent_switches_the_scope(self):
        self.user_with('rules_manager_only', ['finance.bank.read', 'finance.bank.manage'])
        self.authenticate('rules_manager_only', PASSWORD)
        self.assertRefused(self.api('PATCH', SETTINGS, json={'auto_match_scope': 'rules_with_review', 'revision': 1}), 403, 'forbidden')
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        self.assertRefused(self.api('PATCH', SETTINGS, json={'auto_match_scope': 'always', 'revision': 1}), 422, 'invalid', 'auto_match_scope')

    # --- OCA's silent reconciliation ------------------------------------------------------------------

    def test_creating_a_line_never_reconciles_it_by_itself(self):
        rule = self.env['account.reconcile.model'].browse(self.rule(match_label_param='Auto')['id'])
        rule.trigger = 'auto_reconcile'
        invoice = self.sale(self.partner, 100, '2026-11-30')
        statement = self.env['account.bank.statement'].with_company(self.company).with_context(_test_account_reconcile_oca=True).create({
            'date': '2026-10-31',
            'line_ids': [
                Command.create({'journal_id': self.bank.id, 'date': '2026-10-28', 'payment_ref': invoice.name, 'partner_id': self.partner.id, 'amount': 115}),
                Command.create({'journal_id': self.bank.id, 'date': '2026-10-28', 'payment_ref': 'Auto fee', 'amount': -20}),
            ],
        })
        self.assertEqual(statement.line_ids.mapped('is_reconciled'), [False, False])
        self.assertEqual(self.receivable(invoice).amount_residual, 115)

    # --- the preview of a reconciliation --------------------------------------------------------------

    def test_the_preview_needs_bank_manage_and_a_line_of_the_company(self):
        invoice = self.sale(self.partner, 100, '2026-11-30')
        _statement, lines = self.statement(lines=[
            {'date': '2026-10-28', 'payment_ref': 'Receipt', 'partner_id': self.partner.id, 'amount': 115},
        ])
        body = {'move_line_ids': self.receivable(invoice).ids}
        path = f'{BANK_LINES}/{lines["Receipt"]}/reconcile-preview'
        answer = self.api('POST', path, json=body)
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertEqual((answer.json()['left'], answer.json()['balanced']), (0, True))
        foreign = self.env['account.bank.statement'].with_company(self.other_company).create({
            'date': '2026-10-31', 'line_ids': [Command.create({'journal_id': self.other_bank.id, 'date': '2026-10-31', 'payment_ref': 'x', 'amount': 115})],
        })
        self.assertRefused(self.api('POST', f'{BANK_LINES}/{foreign.line_ids.id}/reconcile-preview', json=body), 404, 'not_found')
        self.assertRefused(self.api('POST', path, json={'move_line_ids': [999999]}), 422, 'invalid', 'move_line_ids')
        self.user_with('preview_reader', ['finance.bank.read'])
        self.authenticate('preview_reader', PASSWORD)
        self.assertRefused(self.api('POST', path, json=body), 403, 'forbidden')
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)

    # --- a branch user with bank rights only, and taxes they may not read -------------------------------

    def branch_with_taxed_rule(self):
        """A branch that matches with review, a rule of 100% with the root's VAT included in it, a statement with two
        115 fee lines, and a user of the branch who holds the bank keys only (signed in)."""
        branch = self.env['res.company'].create({
            'name': 'Bank Rules Branch', 'parent_id': self.company.id, 'country_id': self.company.country_id.id,
            'currency_id': self.company.currency_id.id,
        })
        self._unlink_zatca(branch)
        self.env['liwan.finance.settings']._liwan_ensure(branch).auto_match_scope = 'rules_with_review'
        self.env['account.reconcile.model'].with_company(branch).create({
            'name': 'Branch VAT fees', 'company_id': branch.id, 'match_label': 'contains', 'match_label_param': 'vatfee',
            'line_ids': [Command.create({
                'account_id': self.fees.id, 'amount_type': 'percentage', 'amount_string': '100',
                'tax_ids': [Command.set(self.vat_included.ids)],
            })],
        })
        user = new_test_user(
            self.env, login='bank_branch_only', password=PASSWORD, name='Bank branch only',
            groups='liwan_core.group_employee', company_id=branch.id, company_ids=[Command.set(branch.ids)],
        )
        role = self.env['liwan.access.role'].with_company(branch).create({
            'key': 'bank_branch_only', 'name_ar': 'بنك الفرع', 'name_en': 'Branch bank', 'type': 'custom',
            'permission_ids': [Command.set(self.env['liwan.access.permission'].search([
                ('key', 'in', ['finance.bank.read', 'finance.bank.manage']),
            ]).ids)],
        })
        self.env['liwan.access.service']._liwan_replace_assignments(user, [{'role_id': role.id, 'company_id': branch.id}])
        journal = self.env['account.journal'].search([('company_id', '=', branch.id), ('type', '=', 'bank')], limit=1)
        self.authenticate('bank_branch_only', PASSWORD)
        lines = [
            {'date': '2026-10-27', 'payment_ref': 'Branch vatfee one', 'amount': -115},
            {'date': '2026-10-27', 'payment_ref': 'Branch vatfee two', 'amount': -115},
        ]
        result = self.api('POST', BANK, json={'journal_id': journal.id, 'date': '2026-10-31', 'balance_start': 0, 'balance_end_real': -230, 'lines': lines})
        self.assertEqual(result.status_code, 201, result.text)
        detail = result.json()
        return detail, {line['payment_ref']: line['id'] for line in detail['lines']}

    def vat_booked(self, line_id):
        items = self.env['account.bank.statement.line'].browse(line_id).move_id.line_ids
        return [(item.balance, item.tax_line_id) for item in items.filtered('tax_line_id')]

    def test_a_branch_user_with_bank_rights_only_previews_proposes_and_books_the_vat_of_a_rule_of_the_root(self):
        statement, lines = self.branch_with_taxed_rule()
        one, two = lines['Branch vatfee one'], lines['Branch vatfee two']
        plan = self.auto(statement['id'], apply=True)
        self.assertEqual([[item['amount'] for item in proposed['lines']] for proposed in plan['proposed']], [[100, 15], [100, 15]])
        detail = self.api('GET', f'{BANK}/{statement["id"]}').json()
        self.assertEqual([[item['amount'] for item in line['proposal']['lines']] for line in detail['lines']], [[100, 15], [100, 15]])
        rule_id = plan['proposed'][0]['rule']['id']
        preview = self.api('POST', f'{BANK_LINES}/{two}/reconcile-preview', json={'reconcile_model_id': rule_id})
        self.assertEqual((preview.status_code, preview.json()['balanced'], preview.json()['left']), (200, True, -115), preview.text)
        proposal_id = next(item['proposal_id'] for item in plan['proposed'] if item['line_id'] == one)
        self.assertEqual(self.confirm(one, proposal_id).status_code, 200)
        self.assertEqual(self.vat_booked(one), [(15, self.vat_included)])
        manual = self.api('POST', f'{BANK_LINES}/{two}/reconcile', json={'reconcile_model_id': rule_id})
        self.assertEqual(manual.status_code, 200, manual.text)
        self.assertEqual(self.vat_booked(two), [(15, self.vat_included)])
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)

    def forget_access(self):
        """Drops the record rules and branch reads already computed, so the next request computes them again."""
        self.env.registry.clear_cache()
        self.env['liwan.access.service']._liwan_clear_branch_cache()

    def test_a_rule_whose_taxes_the_caller_may_not_read_is_refused_and_never_booked_without_them(self):
        statement, lines = self.branch_with_taxed_rule()
        one, two = lines['Branch vatfee one'], lines['Branch vatfee two']
        plan = self.auto(statement['id'], apply=True)
        rule_id = plan['proposed'][0]['rule']['id']
        proposal_id = next(item['proposal_id'] for item in plan['proposed'] if item['line_id'] == one)
        service = type(self.env['liwan.access.service'])
        with patch.object(service, '_liwan_shared_setup_reader_company_ids', lambda _self, _companies: ()):
            self.forget_access()
            detail = self.api('GET', f'{BANK}/{statement["id"]}').json()
            shown = {line['id']: line['proposal'] for line in detail['lines']}
            self.assertEqual((shown[one]['balanced'], shown[one]['lines']), (False, []))
            self.assertRefused(self.confirm(one, proposal_id), 403, 'forbidden', 'reconcile_model_id')
            for path in ('reconcile', 'reconcile-preview'):
                with self.subTest(path=path):
                    refused = self.api('POST', f'{BANK_LINES}/{two}/{path}', json={'reconcile_model_id': rule_id})
                    self.assertRefused(refused, 403, 'forbidden', 'reconcile_model_id')
            again = self.auto(statement['id'], apply=True)
            self.assertEqual(again['proposed'], [])
            self.assertEqual(
                {item['line_id']: (item['reason'], item['message']) for item in again['review']},
                {one: ('failed', bank_rule_engine.HIDDEN_TAXES_MESSAGE), two: ('failed', bank_rule_engine.HIDDEN_TAXES_MESSAGE)},
            )
            # the proposals are not the caller's to drop because the caller may not read the rule's taxes
            self.assertEqual((self.proposals(one) | self.proposals(two)).mapped('state'), ['pending', 'pending'])
        self.forget_access()
        self.assertEqual(self.env['account.bank.statement.line'].browse([one, two]).mapped('is_reconciled'), [False, False])
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)


class RuleRaceRequest:
    def __init__(self, env):
        self.env = env

    def __bool__(self):
        return False


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceBankRuleRace(TransactionCase):
    """Two committed, independent transactions decide the same proposal: one wins and the other is told so."""

    def _fixture(self):
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'race requires a scratch database')
        tag = uuid4().hex[:8]
        company_id = self.env.ref('base.main_company').id
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': [company_id]})
            company = env['res.company'].browse(company_id)
            code_base = 910000 + int(tag[:6], 16) * 10
            accounts = env['account.account'].create([
                {'code': str(code_base + offset), 'name': f'Rule race {tag} {name}', 'account_type': kind,
                 'reconcile': reconcile, 'company_ids': [Command.set(company.ids)]}
                for offset, (name, kind, reconcile) in enumerate((
                    ('expense', 'expense', False), ('cash', 'asset_cash', False), ('suspense', 'asset_current', True),
                ), start=1)
            ])
            expense, cash, suspense = accounts
            bank = env['account.journal'].create({
                'name': f'Rule race {tag}', 'code': 'R' + tag[:4], 'type': 'bank', 'company_id': company.id,
                'default_account_id': cash.id, 'suspense_account_id': suspense.id,
            })
            statement = env['account.bank.statement'].create({
                'date': '2026-10-31', 'line_ids': [Command.create({
                    'journal_id': bank.id, 'date': '2026-10-28', 'payment_ref': f'Race fee {tag}', 'amount': -50,
                })],
            })
            rule = env['account.reconcile.model'].create({
                'name': f'Rule race {tag}', 'company_id': company.id, 'match_label': 'contains', 'match_label_param': 'Race fee',
                'line_ids': [Command.create({'account_id': expense.id, 'amount_type': 'percentage', 'amount_string': '100'})],
            })
            proposal = env['liwan.finance.bank.proposal'].create({
                'statement_line_id': statement.line_ids.id, 'reconcile_model_id': rule.id,
            })
            settings = env['liwan.finance.settings']._liwan_ensure(company)
            previous = settings.auto_match_scope
            settings.write({'auto_match_scope': 'rules_with_review'})
            fixture = (company.id, accounts.ids, bank.id, statement.id, rule.id, proposal.id, previous, statement.line_ids.id)
            cursor.commit()
        return fixture

    def _cleanup(self, fixture):
        company_id, account_ids, bank_id, statement_id, rule_id, _proposal_id, previous, _line_id = fixture
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': [company_id]})
            statement = env['account.bank.statement'].browse(statement_id).exists()
            lines = statement.line_ids
            moves = lines.move_id
            settings = env['liwan.finance.settings']._liwan_row(env['res.company'].browse(company_id))
            events = env['liwan.finance.audit.event'].search([
                ('company_id', '=', company_id), '|', '|', '|',
                '&', ('res_model', '=', 'liwan.finance.settings'), ('res_id', '=', settings.id),
                '&', ('res_model', '=', 'account.bank.statement'), ('res_id', '=', statement_id),
                '&', ('res_model', '=', 'account.bank.statement.line'), ('res_id', 'in', lines.ids),
                '&', ('res_model', '=', 'account.move'), ('res_id', 'in', moves.ids),
            ])
            Model.unlink(events)
            env['account.partial.reconcile'].search([
                '|', ('debit_move_id.move_id', 'in', moves.ids), ('credit_move_id.move_id', 'in', moves.ids),
            ]).unlink()
            if statement:
                statement.unlink()
            moves.exists().with_context(force_delete=True).unlink()
            env['account.reconcile.model'].browse(rule_id).exists().unlink()
            env['account.journal'].browse(bank_id).exists().unlink()
            env['account.account'].browse(account_ids).exists().unlink()
            settings.write({'auto_match_scope': previous})
            cursor.commit()

    def _decide(self, stub, action, line_id, proposal_id):
        """A function of an environment that ``confirm``s or ``reject``s the proposal of the line as the route does."""
        def run(env):
            stub.env = env
            line = env['account.bank.statement.line'].browse(line_id)
            if action == 'confirm':
                return finance_bank._confirm_proposal(line, proposal_id, bank_rule_engine.MatchBudget())
            controller = finance_bank.FinanceBankController()
            return unwrap(finance_bank.FinanceBankController.reject_proposal)(controller, line_id, proposal_id=proposal_id)

        return run

    def _race(self, first, second, expected, *, commit_first=True):
        """``first`` runs and commits, then ``second`` (which began before) must fail with one of ``expected`` codes."""
        fixture = self._fixture()
        company_id, _accounts, _bank, _statement_id, _rule, proposal_id, _previous, line_id = fixture
        try:
            stub = RuleRaceRequest(None)
            run_first = self._decide(stub, first, line_id, proposal_id)
            run_second = self._decide(stub, second, line_id, proposal_id)
            with patch.object(finance_bank, 'request', stub), patch.object(finance_bank, 'require_capability'):
                with self.registry.cursor() as loser:
                    loser_env = api.Environment(loser, SUPERUSER_ID, {'allowed_company_ids': [company_id]})
                    self.assertFalse(loser_env['account.bank.statement.line'].browse(line_id).is_reconciled)
                    with self.registry.cursor() as winner:
                        winner_env = api.Environment(winner, SUPERUSER_ID, {'allowed_company_ids': [company_id]})
                        run_first(winner_env)
                        if commit_first:
                            winner.commit()
                        else:
                            with self.assertRaises(LiwanAccessRule) as caught:
                                service_model.retrying(partial(run_second, loser_env), env=loser_env)
                            self.assertEqual(caught.exception.code, 'conflict')
                            return
                    with self.assertRaises(Exception) as caught:
                        service_model.retrying(partial(run_second, loser_env), env=loser_env)
                    self.assertIn(caught.exception.code, expected)
            with self.registry.cursor() as cursor:
                env = api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': [company_id]})
                proposal = env['liwan.finance.bank.proposal'].browse(proposal_id)
                line = env['account.bank.statement.line'].browse(line_id)
                self.assertEqual(
                    (proposal.state, line.is_reconciled),
                    ('confirmed', True) if first == 'confirm' else ('rejected', False),
                )
        finally:
            self._cleanup(fixture)

    def test_a_second_confirmation_of_the_same_proposal_is_refused(self):
        self._race('confirm', 'confirm', {'invalid_state', 'conflict'})

    def test_a_confirmation_after_a_rejection_is_refused(self):
        self._race('reject', 'confirm', {'conflict'})

    def test_a_rejection_after_a_confirmation_is_refused(self):
        self._race('confirm', 'reject', {'invalid_state', 'conflict'})

    def test_a_confirmation_while_another_is_in_flight_is_busy(self):
        self._race('confirm', 'confirm', {'conflict'}, commit_first=False)

    def _settle_without_proposal(self, fixture):
        """The fixture's line has no pending proposal, so a run that applies would have to write one."""
        company_id, *_rest, proposal_id, _previous, _line_id = fixture
        with self.registry.cursor() as cursor:
            api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': [company_id]})['liwan.finance.bank.proposal'].browse(proposal_id).unlink()
            cursor.commit()

    def _apply(self, stub, statement_id):
        """A function of an environment that runs ``auto-reconcile`` with ``apply`` as the route does."""
        def run(env):
            stub.env = env
            controller = finance_bank.FinanceBankController()
            return unwrap(finance_bank.FinanceBankController.auto_reconcile)(controller, statement_id, apply=True)

        return run

    def _switch_to_certain_only(self, env, company_id):
        row = env['liwan.finance.settings']._liwan_row(env['res.company'].browse(company_id))
        row._liwan_apply_locked(row.revision, {}, {'auto_match_scope': 'certain_only'}, None, None, False)

    def _pending(self, company_id, line_id):
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': [company_id]})
            return env['liwan.finance.bank.proposal'].search([('statement_line_id', '=', line_id), ('state', '=', 'pending')]).ids

    def test_a_run_that_applies_is_refused_while_a_switch_is_in_flight_and_then_reads_the_new_scope(self):
        fixture = self._fixture()
        company_id, _accounts, _bank, statement_id, *_rest, line_id = fixture
        try:
            self._settle_without_proposal(fixture)
            stub = RuleRaceRequest(None)
            run = self._apply(stub, statement_id)
            with patch.object(finance_bank, 'request', stub), patch.object(finance_bank, 'require_capability'):
                with self.registry.cursor() as loser:
                    loser_env = api.Environment(loser, SUPERUSER_ID, {'allowed_company_ids': [company_id]})
                    self.assertFalse(loser_env['account.bank.statement.line'].browse(line_id).is_reconciled)
                    with self.registry.cursor() as switcher:
                        switcher_env = api.Environment(switcher, SUPERUSER_ID, {'allowed_company_ids': [company_id]})
                        self._switch_to_certain_only(switcher_env, company_id)
                        # the switch holds the row of the setting: the write of the proposals is refused as busy
                        with self.assertRaises(LiwanAccessRule) as caught:
                            service_model.retrying(partial(run, loser_env), env=loser_env)
                        self.assertEqual(caught.exception.code, 'conflict')
                        switcher.commit()
                    # it began before the switch committed: its snapshot still reads the old scope, which the lock refuses
                    answer = service_model.retrying(partial(run, loser_env), env=loser_env)
            self.assertEqual((answer['scope'], answer['proposed']), ('certain_only', []))
            self.assertEqual(self._pending(company_id, line_id), [])
        finally:
            self._cleanup(fixture)

    def test_two_runs_that_apply_at_once_leave_one_pending_proposal_and_the_later_is_409(self):
        fixture = self._fixture()
        company_id, _accounts, _bank, statement_id, *_rest, line_id = fixture
        try:
            self._settle_without_proposal(fixture)
            stub = RuleRaceRequest(None)
            run = self._apply(stub, statement_id)
            with patch.object(finance_bank, 'request', stub), patch.object(finance_bank, 'require_capability'):
                with self.registry.cursor() as loser:
                    loser_env = api.Environment(loser, SUPERUSER_ID, {'allowed_company_ids': [company_id]})
                    self.assertFalse(loser_env['account.bank.statement.line'].browse(line_id).is_reconciled)
                    with self.registry.cursor() as winner:
                        self.assertEqual(len(run(api.Environment(winner, SUPERUSER_ID, {'allowed_company_ids': [company_id]}))['proposed']), 1)
                        winner.commit()
                    # it planned a proposal on its snapshot, before the other run wrote one
                    with self.assertRaises(ApiError) as caught:
                        run(loser_env)
                    self.assertEqual((caught.exception.status, caught.exception.code), (409, 'conflict'))
            self.assertEqual(len(self._pending(company_id, line_id)), 1)
        finally:
            self._cleanup(fixture)

    def _during_the_computation(self, fixture, action):
        """``first_match`` as the run calls it, doing ``action(company_id)`` once before the first line is matched."""
        original, done = finance_bank.first_match, []

        def first_match(*args, **kwargs):
            if not done:
                done.append(True)
                action(fixture[0])
            return original(*args, **kwargs)

        return patch.object(finance_bank, 'first_match', first_match)

    def test_a_posting_is_not_blocked_while_a_run_computes_its_matches(self):
        fixture = self._fixture()
        company_id, _accounts, _bank, statement_id, *_rest, line_id = fixture
        try:
            self._settle_without_proposal(fixture)

            def post_meanwhile(company_id):
                # what a posting does with the policy row of the company: lock it, skipping a busy one
                with self.registry.cursor() as poster:
                    env = api.Environment(poster, SUPERUSER_ID, {'allowed_company_ids': [company_id]})
                    approval_lock(env['liwan.finance.settings']._liwan_row(env['res.company'].browse(company_id)))
                    poster.rollback()

            stub = RuleRaceRequest(None)
            with patch.object(finance_bank, 'request', stub), patch.object(finance_bank, 'require_capability'):
                with self._during_the_computation(fixture, post_meanwhile), self.registry.cursor() as cursor:
                    env = api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': [company_id]})
                    answer = self._apply(stub, statement_id)(env)
                    cursor.commit()
            self.assertEqual([item['line_id'] for item in answer['proposed']], [line_id])
            self.assertEqual(len(self._pending(company_id, line_id)), 1)
        finally:
            self._cleanup(fixture)

    def test_a_switch_committed_during_a_run_leaves_no_visible_or_confirmable_proposal(self):
        fixture = self._fixture()
        company_id, _accounts, _bank, statement_id, *_rest, line_id = fixture
        try:
            self._settle_without_proposal(fixture)

            def switch_meanwhile(company_id):
                with self.registry.cursor() as switcher:
                    self._switch_to_certain_only(api.Environment(switcher, SUPERUSER_ID, {'allowed_company_ids': [company_id]}), company_id)
                    switcher.commit()

            stub = RuleRaceRequest(None)
            with patch.object(finance_bank, 'request', stub), patch.object(finance_bank, 'require_capability'):
                with self._during_the_computation(fixture, switch_meanwhile), self.registry.cursor() as cursor:
                    env = api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': [company_id]})
                    self.assertFalse(env['account.bank.statement.line'].browse(line_id).is_reconciled)
                    answer = service_model.retrying(partial(self._apply(stub, statement_id), env), env=env)
                    cursor.commit()
            self.assertEqual((answer['scope'], answer['proposed']), ('certain_only', []))
            self.assertEqual(self._pending(company_id, line_id), [])
        finally:
            self._cleanup(fixture)
