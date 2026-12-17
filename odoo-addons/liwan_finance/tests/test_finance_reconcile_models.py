# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The bank reconciliation rules: their routes, validation, access and the guard that keeps them manual."""
from time import monotonic

from odoo import Command
from odoo.exceptions import ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .oca_common import LiwanFinanceOcaCase
from .write_common import PASSWORD
from odoo.addons.liwan_api.tests.common import set_probe_feature

RULES = '/api/v1/finance/reconcile-models'
SETTINGS = '/api/v1/finance/settings'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceReconcileModels(LiwanFinanceOcaCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.fees = cls.env['account.account'].with_company(cls.company).create({
            'code': '600921', 'name': 'Bank charges', 'account_type': 'expense',
        })
        cls.other_fees = cls.env['account.account'].with_company(cls.other_company).create({
            'code': '600922', 'name': 'Other bank charges', 'account_type': 'expense',
        })

    def body(self, **overrides):
        return {
            'name': 'Bank fees', 'match_label': 'contains', 'match_label_param': 'fee',
            'lines': [{'account_id': self.fees.id, 'amount_type': 'percentage', 'amount_string': 100, 'label': 'Bank fee'}],
            **overrides,
        }

    def create(self, **overrides):
        result = self.api('POST', RULES, json=self.body(**overrides))
        self.assertEqual(result.status_code, 201, result.text)
        return result.json()

    def line(self, **overrides):
        return {'account_id': self.fees.id, 'amount_type': 'percentage', 'amount_string': 100, **overrides}

    def switch(self, scope):
        revision = self.api('GET', SETTINGS).json()['revision']
        result = self.api('PATCH', SETTINGS, json={'auto_match_scope': scope, 'revision': revision})
        self.assertEqual(result.status_code, 200, result.text)

    # --- reading and writing --------------------------------------------------------------------------

    def test_a_rule_is_created_read_listed_and_always_manual(self):
        rule = self.create(
            name='Zq fees', match_amount='between', match_amount_min=1, match_amount_max=100, match_journal_ids=[self.bank.id],
            match_partner_ids=[self.vendor.id],
            lines=[
                self.line(amount_string=15, amount_type='percentage_st_line', tax_ids=[self.purchase_vat.id], label='VAT'),
                self.line(amount_type='fixed', amount_string=2.5, sequence=20),
            ],
        )
        self.assertEqual(
            (rule['name'], rule['active'], rule['configured'], rule['match_amount'], rule['match_amount_min'], rule['match_amount_max']),
            ('Zq fees', True, True, 'between', 1, 100),
        )
        self.assertEqual(set(rule), {
            'id', 'name', 'active', 'sequence', 'configured', 'match_journals', 'match_partners', 'match_amount',
            'match_amount_min', 'match_amount_max', 'match_label', 'match_label_param', 'lines',
        })
        self.assertEqual([item['name'] for item in rule['match_journals']], [self.bank.name])
        self.assertEqual(rule['match_partners'], [{'id': self.vendor.id, 'name': 'Gulf Supplies'}])
        first, second = rule['lines']
        self.assertEqual((first['amount_type'], first['amount_string'], first['taxes'], first['label']), ('percentage_st_line', '15', [{'id': self.purchase_vat.id, 'name': self.purchase_vat.name}], 'VAT'))
        self.assertEqual((second['amount_type'], second['amount_string'], second['sequence']), ('fixed', '2.5', 20))
        self.assertEqual(set(first), {'id', 'sequence', 'account', 'partner', 'label', 'amount_type', 'amount_string', 'taxes', 'analytic_distribution'})
        record = self.env['account.reconcile.model'].browse(rule['id'])
        self.assertEqual((record.trigger, record.company_id), ('manual', self.company))
        self.assertEqual(self.api('GET', f'{RULES}/{rule["id"]}').json(), rule)
        listing = self.api('GET', RULES).json()
        self.assertEqual(rule['id'] in [item['id'] for item in listing['items']], True)
        self.assertEqual(self.api('GET', f'{RULES}?q=zzz').json()['total'], 0)
        filtered = self.api('GET', f'{RULES}?journal_id={self.bank.id}&q=Zq').json()
        self.assertIn(rule['id'], [item['id'] for item in filtered['items']])
        self.assertEqual(self.api('GET', f'{RULES}?journal_id={self.other_bank.id}&q=Zq').json()['total'], 0)

    def test_rules_are_listed_in_sequence_order_and_archived_ones_apart(self):
        later = self.create(name='Later', sequence=30)
        first = self.create(name='First', sequence=5)
        names = [item['name'] for item in self.api('GET', RULES).json()['items'] if item['id'] in (later['id'], first['id'])]
        self.assertEqual(names, ['First', 'Later'])
        self.assertEqual(self.api('POST', f'{RULES}/{first["id"]}/archive', json={}).json()['active'], False)
        self.assertEqual(self.api('GET', f'{RULES}?archived=false').json()['items'][0]['id'] != first['id'], True)
        archived = self.api('GET', f'{RULES}?archived=true').json()
        self.assertIn(first['id'], [item['id'] for item in archived['items']])
        self.assertEqual(self.api('POST', f'{RULES}/{first["id"]}/unarchive', json={}).json()['active'], True)
        self.assertRefused(self.api('GET', f'{RULES}?archived=maybe'), 422, 'invalid', 'archived')

    def test_a_patch_changes_the_conditions_and_replaces_the_lines(self):
        rule = self.create()
        patched = self.api('PATCH', f'{RULES}/{rule["id"]}', json={
            'name': 'Charges', 'match_amount': 'greater', 'match_amount_min': 10, 'match_amount_max': 99,
            'lines': [self.line(amount_string=50), self.line(amount_string=50, label='Rest')],
        })
        self.assertEqual(patched.status_code, 200, patched.text)
        body = patched.json()
        # the parameter a mode does not use is stored as 0
        self.assertEqual((body['name'], body['match_amount'], body['match_amount_min'], body['match_amount_max']), ('Charges', 'greater', 10, 0))
        self.assertEqual([item['amount_string'] for item in body['lines']], ['50', '50'])
        self.assertNotIn(rule['lines'][0]['id'], [item['id'] for item in body['lines']])
        self.assertEqual(self.env['account.reconcile.model.line'].search_count([('model_id', '=', rule['id'])]), 2)
        cleared = self.api('PATCH', f'{RULES}/{rule["id"]}', json={'match_label': None, 'match_partner_ids': [self.vendor.id]}).json()
        self.assertEqual((cleared['match_label'], cleared['match_label_param'], len(cleared['match_partners'])), (None, '', 1))

    def test_a_cost_center_is_kept_on_a_line(self):
        plan = self.env['account.analytic.plan'].create({'name': 'Rules plan'})
        center = self.env['account.analytic.account'].create({'name': 'Rules HQ', 'plan_id': plan.id, 'company_id': self.company.id})
        rule = self.create(lines=[self.line(analytic_distribution={str(center.id): 100})])
        share = rule['lines'][0]['analytic_distribution']
        self.assertEqual((share[0]['account']['id'], share[0]['percent']), (center.id, 100))
        self.assertRefused(
            self.api('POST', RULES, json=self.body(lines=[self.line(analytic_distribution={'999999': 100})])), 422, 'invalid', 'lines[0].analytic_distribution',
        )

    def test_the_analytic_section_must_be_on_for_a_cost_center(self):
        plan = self.env['account.analytic.plan'].create({'name': 'Rules plan off'})
        center = self.env['account.analytic.account'].create({'name': 'Rules off', 'plan_id': plan.id, 'company_id': self.company.id})
        revision = self.api('GET', SETTINGS).json()['revision']
        self.api('PATCH', SETTINGS, json={'modules': {'analytic': False}, 'revision': revision})
        result = self.api('POST', RULES, json=self.body(lines=[self.line(analytic_distribution={str(center.id): 100})]))
        self.assertRefused(result, 403, 'module_disabled')

    # --- validation -----------------------------------------------------------------------------------

    def test_a_bad_body_is_422_invalid(self):
        for overrides, field in (
            ({'unknown': 1}, 'unknown'),
            ({'lines': []}, 'lines'),
            ({'lines': [self.line()] * 21}, 'lines'),
            ({'lines': [self.line(amount_type='rest')]}, 'lines[0].amount_type'),
            ({'lines': [self.line(amount_string=0)]}, 'lines[0].amount_string'),
            ({'lines': [self.line(amount_string=101)]}, 'lines[0].amount_string'),
            ({'lines': [self.line(amount_type='fixed', amount_string=-1)]}, 'lines[0].amount_string'),
            ({'lines': [self.line(amount_type='regex', amount_string='(')]}, 'lines[0].amount_string'),
            ({'lines': [self.line(amount_type='regex', amount_string='fee')]}, 'lines[0].amount_string'),
            ({'lines': [self.line(extra=1)]}, 'lines[0].extra'),
            ({'lines': [{'amount_type': 'percentage', 'amount_string': 100}]}, 'lines[0].account_id'),
            ({'match_label': 'starts', 'match_label_param': 'x'}, 'match_label'),
            ({'match_label': 'contains', 'match_label_param': ' '}, 'match_label_param'),
            ({'match_label': 'match_regex', 'match_label_param': '('}, 'match_label_param'),
            ({'match_label': 'match_regex', 'match_label_param': 'a' * 256}, 'match_label_param'),
            ({'match_amount': 'around'}, 'match_amount'),
            ({'match_amount': 'between', 'match_amount_min': 9, 'match_amount_max': 5}, 'match_amount_min'),
            ({'match_label': None}, 'match_label'),
            ({'match_journal_ids': [self.other_bank.id]}, 'match_journal_ids'),
            ({'match_journal_ids': [self._journal(self.company, 'sale').id]}, 'match_journal_ids'),
            ({'match_partner_ids': [self.foreign_partner.id]}, 'match_partner_ids'),
            ({'lines': [self.line(account_id=self.other_fees.id)]}, 'lines[0].account_id'),
            ({'lines': [self.line(tax_ids=[self.other_sale_vat.id])]}, 'lines[0].tax_ids'),
            ({'lines': [self.line(partner_id=self.foreign_partner.id)]}, 'lines[0].partner_id'),
        ):
            with self.subTest(overrides=overrides):
                result = self.api('POST', RULES, json=self.body(**overrides))
                self.assertRefused(result, 422, 'invalid', field)
        self.assertRefused(self.api('POST', RULES, json={'lines': [self.line()]}), 422, 'invalid', 'name')

    def test_a_pattern_that_could_backtrack_without_bound_is_422_invalid_and_quick(self):
        bad = (
            r'(a+)+$', r'(a|a)*b', r'(a*)*', r'(.*a){10}x', r'(a|aa)+', r'(\w+\s?)*$', r'([a-z]+)*x', r'((a|b)c)*',
            r'(?=a)b', r'(?<!a)b', r'(a)\1', r'(?P<x>a)(?P=x)', r'(?i)a', r'a*a*a*a*b', r'.*\d+.*\d+[.,]\d+', r'a{1000}',
        )
        started = monotonic()
        for pattern in bad:
            with self.subTest(pattern=pattern):
                self.assertRefused(
                    self.api('POST', RULES, json=self.body(match_label='match_regex', match_label_param=pattern)),
                    422, 'invalid', 'match_label_param',
                )
                self.assertRefused(
                    self.api('POST', RULES, json=self.body(lines=[self.line(amount_type='regex', amount_string=f'({pattern})')])),
                    422, 'invalid', 'lines[0].amount_string',
                )
        rule = self.create()
        self.assertRefused(
            self.api('PATCH', f'{RULES}/{rule["id"]}', json={'match_label': 'match_regex', 'match_label_param': r'(a+)+$'}),
            422, 'invalid', 'match_label_param',
        )
        self.assertLess(monotonic() - started, 30)

    def test_a_rule_reads_the_amount_of_at_most_three_lines_from_the_label(self):
        def lines(count):
            return [self.line(amount_type='regex', amount_string=rf'{name} (\d+)') for name in 'ABCDE'[:count]]

        rule = self.create(lines=lines(3))
        self.assertTrue(self.api('GET', f'{RULES}/{rule["id"]}').json()['configured'])
        self.assertRefused(
            self.api('POST', RULES, json=self.body(lines=[self.line(), *lines(4)])), 422, 'invalid', 'lines[4].amount_type',
        )
        self.assertRefused(
            self.api('PATCH', f'{RULES}/{rule["id"]}', json={'lines': [*lines(4), self.line()]}), 422, 'invalid', 'lines[3].amount_type',
        )
        self.assertEqual(len(self.api('GET', f'{RULES}/{rule["id"]}').json()['lines']), 3)
        # a stored rule with more is not usable and never run
        record = self.env['account.reconcile.model'].browse(rule['id'])
        record.write({'line_ids': [Command.create({'account_id': self.fees.id, 'amount_type': 'regex', 'amount_string': r'D (\d+)'})]})
        self.assertFalse(record._liwan_is_configured())
        self.assertFalse(self.api('GET', f'{RULES}/{record.id}').json()['configured'])

    def test_ordinary_useful_patterns_are_accepted(self):
        for pattern in (
            r'^FEE-\d+$', r'fee.*?(\d+[.,]\d+)', r'(\d{1,3}(?:[.,]\d{3})*[.,]\d{2})', r'^(?:SMS|ATM)\b', r'(?P<amount>\d+(?:[.,]\d+)?)',
            r'\bVAT\s*(\d+)%', 'رسوم.*?(\\d+)', r'(?:fee )?(\d+)',
        ):
            with self.subTest(pattern=pattern):
                self.create(match_label='match_regex', match_label_param=pattern)
                self.create(lines=[self.line(amount_type='regex', amount_string=f'({pattern})')])

    def test_a_stored_pattern_outside_the_safe_subset_is_not_usable_and_never_run(self):
        rule = self.env['account.reconcile.model'].browse(self.create()['id'])
        rule.write({'match_label': 'match_regex', 'match_label_param': r'(a+)+$'})
        self.assertFalse(rule._liwan_is_configured())
        self.assertFalse(self.api('GET', f'{RULES}/{rule.id}').json()['configured'])
        rule.write({'match_label': 'contains', 'match_label_param': 'fee'})
        self.assertTrue(rule._liwan_is_configured())
        rule.line_ids.write({'amount_type': 'regex', 'amount_string': r'((\d+)+)x'})
        self.assertFalse(rule._liwan_is_configured())
        self.assertFalse(self.api('GET', f'{RULES}/{rule.id}').json()['configured'])

    def test_changing_the_conditions_or_lines_of_a_rule_removes_its_pending_proposals_and_a_rename_keeps_them(self):
        rule = self.env['account.reconcile.model'].browse(self.create()['id'])
        statement = self.env['account.bank.statement'].with_company(self.company).create({
            'date': '2026-10-31', 'line_ids': [Command.create({'journal_id': self.bank.id, 'date': '2026-10-28', 'payment_ref': 'fee', 'amount': -50})],
        })
        for change in (
            {'match_label_param': 'charge'}, {'match_amount': 'lower', 'match_amount_max': 10}, {'match_journal_ids': [self.bank.id]},
            {'match_partner_ids': [self.vendor.id]}, {'lines': [self.line(amount_string=50)]},
        ):
            with self.subTest(change=change):
                proposal = self.env['liwan.finance.bank.proposal'].create({'statement_line_id': statement.line_ids.id, 'reconcile_model_id': rule.id})
                self.assertEqual(self.api('PATCH', f'{RULES}/{rule.id}', json={'name': 'Renamed'}).status_code, 200)
                self.assertTrue(proposal.exists())
                self.assertEqual(self.api('PATCH', f'{RULES}/{rule.id}', json=change).status_code, 200)
                self.assertFalse(proposal.exists())

    def test_a_line_cannot_book_a_receivable_payable_liquidity_or_off_balance_account(self):
        for account_type in ('asset_receivable', 'liability_payable', 'asset_cash', 'liability_credit_card', 'off_balance'):
            account = self.env['account.account'].with_company(self.company).search([
                ('account_type', '=', account_type), ('company_ids', 'in', self.company.ids),
            ], limit=1) or self.env['account.account'].with_company(self.company).create({
                'code': '990001', 'name': 'Memo', 'account_type': account_type,
            })
            with self.subTest(account_type=account_type):
                self.assertTrue(account, account_type)
                self.assertRefused(
                    self.api('POST', RULES, json=self.body(lines=[self.line(account_id=account.id)])), 422, 'invalid', 'lines[0].account_id',
                )

    def test_every_amount_type_and_condition_is_accepted(self):
        for lines in (
            [self.line(amount_type='percentage', amount_string=60), self.line(amount_type='percentage_st_line', amount_string=40)],
            [self.line(amount_type='fixed', amount_string=3.75)],
            [self.line(amount_type='regex', amount_string=r'FEE (\d+[.,]\d+)')],
        ):
            with self.subTest(lines=lines):
                self.create(lines=lines)
        for conditions in (
            {'match_label': 'not_contains', 'match_label_param': 'refund'},
            {'match_label': 'match_regex', 'match_label_param': r'^FEE\b'},
            {'match_label': None, 'match_amount': 'lower', 'match_amount_max': 20},
            {'match_label': None, 'match_partner_ids': [self.vendor.id]},
        ):
            with self.subTest(conditions=conditions):
                self.create(**conditions)

    # --- scope and access -----------------------------------------------------------------------------

    def test_a_rule_of_another_company_is_404(self):
        other = self.env['account.reconcile.model'].with_company(self.other_company).create({
            'name': 'Foreign', 'company_id': self.other_company.id,
            'line_ids': [Command.create({'account_id': self.other_fees.id, 'amount_type': 'percentage', 'amount_string': '100'})],
        })
        for method, path in (('GET', ''), ('PATCH', ''), ('POST', '/archive'), ('POST', '/unarchive')):
            with self.subTest(method=method, path=path):
                result = self.api(method, f'{RULES}/{other.id}{path}', json={'name': 'x'} if method == 'PATCH' else {})
                self.assertRefused(result, 404, 'not_found')
        self.assertNotIn(other.id, [item['id'] for item in self.api('GET', RULES).json()['items']])

    def test_stock_seeded_rules_without_an_account_read_as_not_configured(self):
        self.env['account.reconcile.model'].with_company(self.company).create({
            'name': 'Seeded like stock', 'company_id': self.company.id, 'line_ids': [Command.create({'amount_type': 'percentage', 'amount_string': '100'})],
        })
        seeded = self.env['account.reconcile.model'].with_company(self.company).search([('company_id', '=', self.company.id)])
        by_id = {item['id']: item for item in self.api('GET', RULES).json()['items']}
        unconfigured = [rule for rule in seeded if not rule._liwan_is_configured()]
        self.assertTrue(unconfigured)
        for rule in unconfigured:
            self.assertEqual(by_id[rule.id]['configured'], False)
            self.assertTrue(all(line['account'] is None for line in by_id[rule.id]['lines']))

    def test_reading_needs_bank_read_and_writing_bank_manage(self):
        rule = self.create()
        self.user_with('rules_reader', ['finance.bank.read'])
        self.authenticate('rules_reader', PASSWORD)
        self.assertEqual(self.api('GET', RULES).status_code, 200)
        self.assertEqual(self.api('GET', f'{RULES}/{rule["id"]}').status_code, 200)
        for method, path, body in (
            ('POST', RULES, self.body()), ('PATCH', f'{RULES}/{rule["id"]}', {'name': 'x'}),
            ('POST', f'{RULES}/{rule["id"]}/archive', {}), ('POST', f'{RULES}/{rule["id"]}/unarchive', {}),
        ):
            with self.subTest(path=path):
                self.assertRefused(self.api(method, path, json=body), 403, 'forbidden')
        self.user_with('rules_manager', ['finance.bank.read', 'finance.bank.manage'])
        self.authenticate('rules_manager', PASSWORD)
        self.assertEqual(self.api('PATCH', f'{RULES}/{rule["id"]}', json={'name': 'Edited'}).status_code, 200)
        self.user_with('rules_other', ['finance.invoices.read'])
        self.authenticate('rules_other', PASSWORD)
        self.assertRefused(self.api('GET', RULES), 403, 'forbidden')
        self.authenticate('finance_outsider', 'finance_outsider_pass_123')
        self.assertRefused(self.api('GET', RULES), 403, 'forbidden')

    def test_a_closed_finance_feature_refuses_every_route(self):
        rule = self.create()
        set_probe_feature(self, key='finance.enabled', enabled=False)
        for method, path in (('GET', RULES), ('GET', f'{RULES}/{rule["id"]}'), ('POST', RULES), ('PATCH', f'{RULES}/{rule["id"]}'), ('POST', f'{RULES}/{rule["id"]}/archive')):
            with self.subTest(route=path, method=method):
                self.assertEqual(self.api(method, path, json={}).status_code, 403)

    # --- audit and the manual guard -------------------------------------------------------------------

    def test_every_change_is_audited(self):
        rule = self.create()
        self.api('PATCH', f'{RULES}/{rule["id"]}', json={'name': 'Edited'})
        self.api('POST', f'{RULES}/{rule["id"]}/archive', json={})
        self.api('POST', f'{RULES}/{rule["id"]}/unarchive', json={})
        actions = self.env['liwan.finance.audit.event'].search([('res_model', '=', 'account.reconcile.model'), ('res_id', '=', rule['id'])], order='id').mapped('action')
        self.assertEqual(actions, ['reconcile_model_created', 'reconcile_model_changed', 'reconcile_model_archived', 'reconcile_model_unarchived'])

    def test_a_company_that_matches_with_review_refuses_an_automatic_rule(self):
        record = self.env['account.reconcile.model'].browse(self.create()['id'])
        record.trigger = 'auto_reconcile'  # certain_only: stock behaviour is untouched
        self.assertEqual(record.trigger, 'auto_reconcile')
        self.switch('rules_with_review')
        self.assertEqual(record.trigger, 'manual')
        values = {'name': 'Auto', 'company_id': self.company.id, 'trigger': 'auto_reconcile'}
        with mute_logger('odoo.sql_db'), self.assertRaises(ValidationError):
            self.env['account.reconcile.model'].with_company(self.company).create(values)
        with self.assertRaises(ValidationError):
            record.write({'trigger': 'auto_reconcile'})
        with self.assertRaises(ValidationError):
            record.action_set_auto_reconcile()
        record.action_set_manual()
        self.assertEqual(record.trigger, 'manual')
        # the other company still matches with certain items only
        other = self.env['account.reconcile.model'].with_company(self.other_company).create({**values, 'company_id': self.other_company.id})
        self.assertEqual(other.trigger, 'auto_reconcile')
