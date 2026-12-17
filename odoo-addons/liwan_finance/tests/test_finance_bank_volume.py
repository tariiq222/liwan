# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The query budget of the bank statement routes: rules add no query per line, and certain-only matching adds none at all."""
from collections import Counter
from unittest.mock import patch

from odoo.models import Model
from odoo.tests import tagged

from .oca_common import BANK, LiwanFinanceOcaCase
from odoo.addons.liwan_finance.controllers import finance_bank

RULES = '/api/v1/finance/reconcile-models'
SETTINGS = '/api/v1/finance/settings'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceBankVolume(LiwanFinanceOcaCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.fees = cls.env['account.account'].with_company(cls.company).create({
            'code': '600951', 'name': 'Bank charges volume', 'account_type': 'expense',
        })
        cls.vat_included = cls.purchase_vat.copy({'name': 'Purchase VAT 15% included volume', 'price_include_override': 'tax_included'})

    def review(self):
        revision = self.api('GET', SETTINGS).json()['revision']
        result = self.api('PATCH', SETTINGS, json={'auto_match_scope': 'rules_with_review', 'revision': revision})
        self.assertEqual(result.status_code, 200, result.text)

    def rule(self, taxed=False, **overrides):
        line = {'account_id': self.fees.id, 'amount_type': 'percentage', 'amount_string': 100}
        if taxed:
            line['tax_ids'] = [self.vat_included.id]
        body = {'name': 'Volume fees', 'match_label': 'contains', 'match_label_param': 'fee', 'lines': [line], **overrides}
        result = self.api('POST', RULES, json=body)
        self.assertEqual(result.status_code, 201, result.text)

    def statement(self, count, partner=None):
        rows = [
            {'date': '2026-10-28', 'payment_ref': f'Bank fee {number}', 'amount': -(115 + number), **({'partner_id': partner.id} if partner else {})}
            for number in range(count)
        ]
        result = self.api('POST', BANK, json={
            'journal_id': self.bank.id, 'date': '2026-10-31', 'balance_start': 0,
            'balance_end_real': sum(row['amount'] for row in rows), 'lines': rows,
        })
        self.assertEqual(result.status_code, 201, result.text)
        return result.json()

    def queries(self, call):
        self.env.invalidate_all()
        before = self.env.cr.sql_log_count
        call()
        return self.env.cr.sql_log_count - before

    def fetches(self, call):
        """``{model: number of searches}`` the call made."""
        seen = Counter()
        original = Model.search_fetch

        def counting(model, *args, **kwargs):
            seen[model._name] += 1
            return original(model, *args, **kwargs)

        with patch.object(Model, 'search_fetch', counting):
            call()
        return seen

    def plan(self, statement_id, apply=False):
        result = self.api('POST', f'{BANK}/{statement_id}/auto-reconcile', json={'apply': apply})
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def test_rule_proposed_lines_cost_no_query_each(self):
        self.review()
        self.rule()

        def proposed_plan_queries(count, partner=None):
            body = self.statement(count, partner)
            return self.queries(lambda: self.assertEqual(len(self.plan(body['id'])['proposed']), count))

        proposed_plan_queries(1)  # the first plan fills the access and rule caches
        self.assertEqual(proposed_plan_queries(10), proposed_plan_queries(3))
        proposed_plan_queries(1, self.vendor)
        self.assertEqual(proposed_plan_queries(10, self.vendor), proposed_plan_queries(3, self.vendor))

    def test_taxed_rule_lines_cost_no_query_each(self):
        self.review()
        self.rule(taxed=True)

        def taxed_plan_queries(count):
            body = self.statement(count, self.vendor)
            return self.queries(lambda: self.assertEqual(len(self.plan(body['id'])['proposed']), count))

        taxed_plan_queries(1)
        self.assertEqual(taxed_plan_queries(10), taxed_plan_queries(3))

    def test_a_statement_with_proposals_costs_no_query_each(self):
        self.review()
        self.rule()

        def detail_queries(count):
            body = self.statement(count)
            self.assertEqual(len(self.plan(body['id'], apply=True)['proposed']), count)
            return self.queries(lambda: self.assertEqual(
                sum(1 for line in self.api('GET', f'{BANK}/{body["id"]}').json()['lines'] if line['proposal']), count,
            ))

        detail_queries(1)
        self.assertEqual(detail_queries(10), detail_queries(3))

    def test_certain_only_matching_reads_no_rule_and_no_proposal(self):
        self.rule()
        self.rule(name='Second rule', match_label_param='x')
        body = self.statement(12)
        seen = self.fetches(lambda: self.plan(body['id']))
        self.assertEqual(seen['account.reconcile.model'], 0)
        self.assertEqual(seen['liwan.finance.bank.proposal'], 0)
        self.assertEqual(self.plan(body['id'])['proposed'], [])

    def test_certain_only_costs_the_same_with_and_without_rules(self):
        self.plan(self.statement(6)['id'])  # fills the caches
        plain = self.statement(6)
        without = self.queries(lambda: self.plan(plain['id']))
        self.rule()
        self.rule(name='Second rule', match_label_param='x')
        ruled = self.statement(6)
        with_rules = self.queries(lambda: self.plan(ruled['id']))
        self.assertEqual(without, with_rules)

    def test_matching_with_review_loads_the_rules_and_the_proposals_once_and_the_items_once_per_chunk(self):
        self.review()
        self.rule()
        body = self.statement(25)
        with patch.object(finance_bank, 'AUTO_MATCH_CHUNK', 10):
            seen = self.fetches(lambda: self.assertEqual(len(self.plan(body['id'])['proposed']), 25))
        self.assertEqual(seen['account.reconcile.model'], 1)
        self.assertEqual(seen['liwan.finance.bank.proposal'], 1)
        self.assertEqual(seen['account.move.line'], 3)
