# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields
from odoo.tests import tagged

from .oca_common import BANK, LiwanFinanceOcaCase
from odoo.addons.liwan_finance.models.posting_gate import is_period_locked

IMPORT = f'{BANK}/import'
LOCKED_DAY = '2026-10-10'
OPEN_DAY = '2026-11-02'
LOCK = '2026-10-31'
CSV = 'Date,Description,Amount\n{rows}\n'
MAPPING = {'date': 'Date', 'payment_ref': 'Description', 'amount': 'Amount'}
NOTHING_SKIPPED = {'rows': [], 'total': 0}


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceStatementLockedLines(LiwanFinanceOcaCase):
    """The company chooses what a statement import does with lines dated inside a locked period."""

    def setUp(self):
        super().setUp()
        self.company.fiscalyear_lock_date = LOCK

    def choose(self, mode):
        self.env['liwan.finance.settings']._liwan_ensure(self.company).write({'statement_locked_lines': mode})

    def importing(self, rows, start=0, end=0):
        """Import ``rows`` (``(day, amount)`` pairs, the first one is row 2 of the file)."""
        content = CSV.format(rows='\n'.join(f'{day},Line {index},{amount}' for index, (day, amount) in enumerate(rows)))
        return self.api('POST', IMPORT, json={
            'journal_id': self.bank.id, 'content': content, 'mapping': MAPPING, 'balance_start': start, 'balance_end_real': end,
        })

    def statements(self):
        return self.env['account.bank.statement'].search_count([])

    # --- refuse_file (the default) ----------------------------------------------------------------------

    def test_the_default_is_to_refuse_the_file(self):
        self.assertEqual(self.env['liwan.finance.settings']._liwan_choice('statement_locked_lines'), 'refuse_file')

    def test_refuse_with_every_line_open_imports_and_skips_nothing(self):
        result = self.importing([(OPEN_DAY, 10), ('2026-11-03', 5)], end=15)
        self.assertEqual(result.status_code, 201, result.text)
        self.assertEqual(result.json()['skipped_locked'], NOTHING_SKIPPED)
        self.assertEqual((result.json()['balance_start'], result.json()['lines_count']), (0, 2))

    def test_refuse_with_a_mixed_file_names_every_locked_row_and_writes_nothing(self):
        before = self.statements()
        result = self.importing([(OPEN_DAY, 10), (LOCKED_DAY, 5), ('2026-10-11', 2)], end=17)
        self.assertRefused(result, 422, 'period_locked', 'lines[1].date')
        self.assertEqual(result.json()['details'], {'rows': [3, 4]})
        self.assertEqual(self.statements(), before)

    def test_refuse_with_every_line_locked_is_refused(self):
        result = self.importing([(LOCKED_DAY, 5), ('2026-10-11', 2)], end=7)
        self.assertRefused(result, 422, 'period_locked', 'lines[0].date')
        self.assertEqual(result.json()['details'], {'rows': [2, 3]})

    # --- import_open_lines ------------------------------------------------------------------------------

    def test_open_lines_with_every_line_open_imports_and_skips_nothing(self):
        self.choose('import_open_lines')
        result = self.importing([(OPEN_DAY, 10), ('2026-11-03', 5)], end=15)
        self.assertEqual(result.status_code, 201, result.text)
        self.assertEqual(result.json()['skipped_locked'], NOTHING_SKIPPED)
        self.assertEqual((result.json()['balance_start'], result.json()['balance_end_real']), (0, 15))

    def test_open_lines_with_a_mixed_file_skips_the_locked_ones_and_moves_the_opening_balance(self):
        self.choose('import_open_lines')
        result = self.importing([(OPEN_DAY, 10), (LOCKED_DAY, 5), ('2026-11-03', -2.5), ('2026-10-11', -1)], start=100, end=111.5)
        self.assertEqual(result.status_code, 201, result.text)
        body = result.json()
        self.assertEqual(body['skipped_locked'], {'rows': [3, 5], 'total': 4})
        self.assertEqual([line['amount'] for line in body['lines']], [10, -2.5])
        # The file went from 100 to 111.5; the locked lines already moved the account by +4, so the statement opens at 104.
        self.assertEqual((body['balance_start'], body['balance_end_real'], body['balance_end']), (104, 111.5, 111.5))
        self.assertEqual(body['date'], '2026-11-03')

    def test_open_lines_with_every_line_locked_is_refused_and_writes_nothing(self):
        self.choose('import_open_lines')
        before = self.statements()
        result = self.importing([(LOCKED_DAY, 5), ('2026-10-11', 2)], end=7)
        self.assertRefused(result, 422, 'period_locked', 'lines[0].date')
        self.assertEqual(result.json()['details'], {'rows': [2, 3]})
        self.assertEqual(self.statements(), before)

    def test_the_choice_applies_to_future_imports_only(self):
        self.choose('import_open_lines')
        first = self.importing([(OPEN_DAY, 10), (LOCKED_DAY, 5)], end=15)
        self.assertEqual(first.status_code, 201, first.text)
        self.choose('refuse_file')
        self.assertRefused(self.importing([('2026-11-03', 10), ('2026-10-11', 5)], end=15), 422, 'period_locked')
        stored = self.env['account.bank.statement'].browse(first.json()['id'])
        self.assertEqual(len(stored.line_ids), 1)

    def test_a_manual_statement_stays_refused_whatever_the_choice(self):
        self.choose('import_open_lines')
        result = self.api('POST', BANK, json={
            'journal_id': self.bank.id, 'date': OPEN_DAY, 'balance_start': 0, 'balance_end_real': 15,
            'lines': [
                {'date': OPEN_DAY, 'payment_ref': 'Open', 'amount': 10},
                {'date': LOCKED_DAY, 'payment_ref': 'Locked', 'amount': 5},
            ],
        })
        self.assertRefused(result, 422, 'period_locked', 'lines[1].date')
        self.assertEqual(result.json()['details'], {'rows': [2]})

    # --- companies --------------------------------------------------------------------------------------

    def test_a_branch_with_its_own_lock_and_choice_is_judged_alone(self):
        settings = self.env['liwan.finance.settings']
        settings._liwan_ensure(self.company).write({'statement_locked_lines': 'import_open_lines'})
        branch = self.env['res.company'].create({'name': 'Locked lines branch', 'parent_id': self.company.id})
        self.assertEqual(settings._liwan_choice('statement_locked_lines', branch), 'import_open_lines')
        settings._liwan_ensure(branch).write({'statement_locked_lines': 'refuse_file'})
        self.assertEqual(settings._liwan_choice('statement_locked_lines', self.company), 'import_open_lines')
        self.assertEqual(settings._liwan_choice('statement_locked_lines', branch), 'refuse_file')
        # The branch inherits its parent's lock and may lock further on its own: a day open for the parent is locked for it.
        branch.fiscalyear_lock_date = '2026-11-15'
        for day, parent_locked, branch_locked in ((LOCKED_DAY, True, True), (OPEN_DAY, False, True), ('2026-11-20', False, False)):
            with self.subTest(day=day):
                self.assertEqual(is_period_locked(fields.Date.to_date(day), company=self.company), parent_locked)
                self.assertEqual(is_period_locked(fields.Date.to_date(day), company=branch), branch_locked)
