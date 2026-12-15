# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .oca_common import ASSETS, LiwanFinanceOcaCase
from .write_common import PASSWORD
from odoo.addons.liwan_finance.models.posting_gate import PostingRefused

SETUP = '/api/v1/finance/setup'
YEARS = '/api/v1/finance/fiscal-years'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceLockedDepreciation(LiwanFinanceOcaCase):
    """Fixed-asset depreciation in locked periods: carry_forward, refuse, opening_date, blockers and branch isolation."""

    def set_mode(self, mode, company=None):
        company = company or self.company
        self.env['liwan.finance.settings']._liwan_ensure(company).write({'locked_depreciation': mode})

    def force_lock(self, day, field='fiscalyear_lock_date', company=None):
        company = company or self.company
        self.env.cr.execute(f'UPDATE res_company SET {field} = %s WHERE id = %s', (day, company.id))
        self.env['res.company'].invalidate_model()

    def make_profile(self, company=None, **overrides):
        company = company or self.company
        base = {
            'name': 'Custom Asset Profile',
            'company_id': company.id,
            'account_asset_id': self.account('106002', company).id,
            'account_depreciation_id': self.account('106007', company).id,
            'account_expense_depreciation_id': self.account('400064', company).id,
            'journal_id': self._journal(company, 'general').id,
            'method': 'linear',
            'method_time': 'year',
            'method_number': 5,
            'method_period': 'year',
        }
        return self.env['account.asset.profile'].with_company(company).create({**base, **overrides})

    def make_asset(self, profile, date_start, purchase_value=12000, company=None, **overrides):
        company = company or profile.company_id
        return self.env['account.asset'].with_company(company).create({
            'profile_id': profile.id,
            'name': 'Test Asset',
            'purchase_value': purchase_value,
            'date_start': date_start,
            'company_id': company.id,
            **overrides,
        })

    def board(self, asset):
        return [
            (line.line_date.isoformat(), line.amount, line.init_entry)
            for line in asset.depreciation_line_ids.sorted(lambda row: (row.line_date, row.id))
            if line.type == 'depreciate'
        ]

    def make_branch(self, name='Asset Branch'):
        branch = self.env['res.company'].create({'name': name, 'parent_id': self.company.id})
        self._journal(branch, 'general')
        return branch

    # --- carry_forward mode (default) -------------------------------------------------------------------

    def test_carry_forward_under_hard_lock_zeroes_locked_lines_and_keeps_total(self):
        profile = self.asset_profile(self.company)
        asset = self.make_asset(profile, '2022-01-01', 12000)
        self.force_lock('2024-12-31', 'hard_lock_date')
        asset.validate()
        rows = self.board(asset)
        self.assertEqual(rows, [
            ('2022-12-31', 0.0, True),
            ('2023-12-31', 0.0, True),
            ('2024-12-31', 0.0, True),
            ('2025-12-31', 9600.0, False),
            ('2026-12-31', 2400.0, False),
        ])
        self.assertEqual(self.company.currency_id.round(sum(amount for _d, amount, _i in rows)), 12000.0)
        self.assertEqual((asset.value_depreciated, asset.value_residual), (0.0, 12000.0))

    def test_carry_forward_honours_parent_lock_on_a_branch_asset(self):
        branch = self.make_branch('Parent Lock Branch')
        profile = self.asset_profile(self.company)
        self.force_lock('2024-12-31', 'fiscalyear_lock_date', company=self.company)
        asset = self.make_asset(profile, '2023-01-01', 10000, company=branch)
        asset.validate()
        rows = self.board(asset)
        self.assertEqual(rows[:3], [
            ('2023-12-31', 0.0, True),
            ('2024-12-31', 0.0, True),
            ('2025-12-31', 6000.0, False),
        ])
        self.assertEqual(branch.currency_id.round(sum(amount for _d, amount, _i in rows)), 10000.0)

    def test_carry_forward_monthly_prorata_partial_month_matches_oca_table_sum(self):
        profile = self.make_profile(method='linear', method_time='year', method_number=1, method_period='month', prorata=True)
        asset = self.make_asset(profile, '2026-10-15', 12000)
        # Read OCA's own table amounts before locking to verify exact sum carried into December.
        base_table = asset._compute_depreciation_table()
        asset._group_lines(base_table)
        table_lines = [line for entry in base_table for line in entry['lines']]
        expected_dec = self.company.currency_id.round(
            sum(line['amount'] for line in table_lines if line['date'].isoformat() <= '2026-12-31'),
        )
        self.force_lock('2026-11-30')
        asset.validate()
        rows = self.board(asset)
        by_date = {day: (amount, init) for day, amount, init in rows}
        self.assertEqual(by_date['2026-10-31'], (0.0, True))
        self.assertEqual(by_date['2026-11-30'], (0.0, True))
        self.assertEqual(by_date['2026-12-31'], (expected_dec, False))
        self.assertEqual(self.company.currency_id.round(sum(amount for _d, amount, _i in rows)), 12000.0)

    def test_carry_forward_degressive_linear_first_open_line_equals_table_sum_and_total_matches_base(self):
        profile = self.make_profile(
            method='degr-linear', method_time='year', method_number=5, method_period='year',
            method_progress_factor=0.4,
        )
        asset = self.make_asset(profile, '2022-01-01', 10000)
        base_table = asset._compute_depreciation_table()
        table_lines = [line for entry in base_table for line in entry['lines']]
        expected_2024 = self.company.currency_id.round(
            sum(line['amount'] for line in table_lines if line['date'].isoformat() <= '2024-12-31'),
        )
        self.force_lock('2023-12-31')
        asset.validate()
        rows = self.board(asset)
        self.assertEqual(rows[:3], [
            ('2022-12-31', 0.0, True),
            ('2023-12-31', 0.0, True),
            ('2024-12-31', expected_2024, False),
        ])
        self.assertEqual(self.company.currency_id.round(sum(amount for _d, amount, _i in rows)), 10000.0)

    def test_whole_life_locked_ordinary_asset_is_refused(self):
        profile = self.make_profile(method='linear', method_time='year', method_number=1, method_period='year')
        self.force_lock('2025-12-31')
        asset = self.make_asset(profile, '2024-01-01', 5000)
        with self.assertRaises(PostingRefused) as refusal:
            asset.validate()
        self.assertEqual((refusal.exception.code, refusal.exception.field), ('period_locked', 'date_start'))
        res = self.api('POST', f'{ASSETS}/{asset.id}/validate', json={})
        self.assertRefused(res, 422, 'period_locked', 'date_start')
        self.assertEqual(asset.state, 'draft')

    def test_brief_scenario_oct_bill_locked_nov_dec_validate_register_equals_gl(self):
        """Bill dated 2026-10-15 creates a draft asset; Oct/Nov are locked; validating in Dec carries Oct-Dec into Dec
        and posting Dec depreciation leaves the asset register equal to the GL accumulated depreciation balance."""
        profile = self.make_profile(method='linear', method_time='year', method_number=1, method_period='month', prorata=True)
        bill = self.env['account.move'].with_company(self.company).create({
            'move_type': 'in_invoice',
            'partner_id': self.vendor.id,
            'date': '2026-10-15',
            'invoice_date': '2026-10-15',
            'invoice_line_ids': [Command.create({
                'name': 'Server Rack',
                'quantity': 1,
                'price_unit': 12000,
                'account_id': self.account('106002').id,
                'asset_profile_id': profile.id,
                'tax_ids': [Command.clear()],
            })],
        })
        bill.action_post()
        asset = bill.invoice_line_ids.asset_id
        self.assertEqual((asset.state, asset.date_start.isoformat()), ('draft', '2026-10-15'))

        self.force_lock('2026-11-30')
        validated = self.api('POST', f'{ASSETS}/{asset.id}/validate', json={})
        self.assertEqual(validated.status_code, 200, validated.text)
        by_date = {day: (amount, init) for day, amount, init in self.board(asset)}
        self.assertEqual(by_date['2026-10-31'], (0.0, True))
        self.assertEqual(by_date['2026-11-30'], (0.0, True))
        dec_amount, dec_init = by_date['2026-12-31']
        self.assertFalse(dec_init)
        self.assertGreater(dec_amount, 2000.0)

        moves, error_log = asset._compute_entries('2026-12-31', check_triggers=True)
        self.assertFalse(error_log)
        self.assertEqual(len(moves), 1)
        dep_lines = self.env['account.move.line'].search([
            ('move_id', 'in', moves),
            ('account_id', '=', profile.account_depreciation_id.id),
        ])
        gl_accumulated = self.company.currency_id.round(-sum(dep_lines.mapped('balance')))
        self.assertEqual(asset.value_depreciated, dec_amount)
        self.assertEqual(gl_accumulated, asset.value_depreciated)

    # --- refuse mode ------------------------------------------------------------------------------------

    def test_refuse_mode_blocks_create_patch_and_validate_with_details_lines(self):
        profile = self.asset_profile(self.company)
        # Draft created before lock, then switched to refuse -> validate refused with details.lines.
        draft = self.make_asset(profile, '2024-01-01', 12000)
        self.set_mode('refuse')
        self.force_lock('2025-12-31')
        val_res = self.api('POST', f'{ASSETS}/{draft.id}/validate', json={})
        self.assertRefused(val_res, 422, 'period_locked', 'date_start')
        self.assertEqual(
            val_res.json()['details']['lines'],
            [{'asset_id': draft.id, 'date': '2024-12-31'}, {'asset_id': draft.id, 'date': '2025-12-31'}],
        )
        self.assertEqual(draft.state, 'draft')

        # Create in locked period refused with details.lines.
        create_res = self.api('POST', ASSETS, json={
            'profile_id': profile.id, 'name': 'Refused Desk', 'purchase_value': 12000, 'date_start': '2024-01-01',
        })
        self.assertRefused(create_res, 422, 'period_locked', 'date_start')
        self.assertEqual(
            [row['date'] for row in create_res.json()['details']['lines']],
            ['2024-12-31', '2025-12-31'],
        )

        # PATCH agrees with create: moving open draft into locked period is refused in refuse mode.
        open_draft = self.api('POST', ASSETS, json={
            'profile_id': profile.id, 'name': 'Open Desk', 'purchase_value': 12000, 'date_start': '2026-01-01',
        })
        self.assertEqual(open_draft.status_code, 201, open_draft.text)
        patch_refused = self.api('PATCH', f'{ASSETS}/{open_draft.json()["id"]}', json={'date_start': '2024-06-01'})
        self.assertRefused(patch_refused, 422, 'period_locked', 'date_start')
        self.assertEqual(
            [row['date'] for row in patch_refused.json()['details']['lines']],
            ['2024-12-31', '2025-12-31'],
        )

        # In carry_forward mode, both create and PATCH accept a locked date_start.
        self.set_mode('carry_forward')
        created = self.api('POST', ASSETS, json={
            'profile_id': profile.id, 'name': 'Allowed Desk', 'purchase_value': 12000, 'date_start': '2024-01-01',
        })
        self.assertEqual(created.status_code, 201, created.text)
        patched = self.api('PATCH', f'{ASSETS}/{open_draft.json()["id"]}', json={'date_start': '2024-06-01'})
        self.assertEqual((patched.status_code, patched.json()['date_start']), (200, '2024-06-01'), patched.text)

    def test_open_asset_profile_auto_validate_path_respects_mode(self):
        profile = self.make_profile(open_asset=True)
        self.force_lock('2025-12-31')
        # Refuse mode: auto-validate path via create_asset_from_move_line is refused.
        self.set_mode('refuse')
        with self.assertRaises(PostingRefused) as refusal:
            self.env['account.asset'].with_company(self.company).with_context(
                create_asset_from_move_line=True, move_id=self.bill.id,
            ).create({
                'profile_id': profile.id, 'name': 'Auto Refused', 'purchase_value': 12000, 'date_start': '2024-01-01',
            })
        self.assertEqual((refusal.exception.code, refusal.exception.field), ('period_locked', 'date_start'))

        # Existing draft auto-validated during write in refuse mode is also refused with details.lines.
        self.set_mode('carry_forward')
        existing = self.make_asset(profile, '2024-01-01', 12000)
        self.set_mode('refuse')
        with self.assertRaises(PostingRefused) as write_refusal:
            existing.with_context(create_asset_from_move_line=True, move_id=self.bill.id).write({'name': 'Auto Write'})
        self.assertEqual(write_refusal.exception.code, 'period_locked')
        self.assertEqual(
            [row['date'] for row in write_refusal.exception.details['lines']],
            ['2024-12-31', '2025-12-31'],
        )

        # carry_forward mode: auto-validate path succeeds and carries locked lines forward without recursion.
        self.set_mode('carry_forward')
        existing.with_context(create_asset_from_move_line=True, move_id=self.bill.id).write({'name': 'Auto OK'})
        self.assertEqual(existing.state, 'open')
        rows = self.board(existing)
        self.assertEqual(rows[:3], [('2024-12-31', 0.0, True), ('2025-12-31', 0.0, True), ('2026-12-31', 7200.0, False)])

    # --- opening_date & capability enforcement ----------------------------------------------------------

    def test_opening_date_marks_init_entry_exempts_refuse_and_needs_setup_manage(self):
        profile = self.asset_profile(self.company)
        self.set_mode('refuse')
        self.force_lock('2025-12-31')

        # A user with finance.assets.manage only (no finance.setup.manage) cannot set opening_date.
        assets_only = self.user_with('assets_only_mgr', ['finance.assets.manage', 'finance.assets.read'])
        self.authenticate('assets_only_mgr', PASSWORD)
        forbidden_create = self.api('POST', ASSETS, json={
            'profile_id': profile.id, 'name': 'Opening Asset', 'purchase_value': 12000,
            'date_start': '2024-01-01', 'opening_date': '2025-12-31',
        })
        self.assertRefused(forbidden_create, 403, 'forbidden')
        with self.assertRaises(AccessError):
            self.env['account.asset'].with_user(assets_only).with_company(self.company).create({
                'profile_id': profile.id, 'name': 'ORM Opening', 'purchase_value': 12000,
                'date_start': '2024-01-01', 'liwan_opening_date': '2025-12-31',
            })

        # A manager holding finance.setup.manage + finance.assets.manage succeeds even in refuse mode.
        self.authenticate(self.manager.login, PASSWORD)
        created = self.api('POST', ASSETS, json={
            'profile_id': profile.id, 'name': 'Opening Asset', 'purchase_value': 12000,
            'date_start': '2024-01-01', 'opening_date': '2025-12-31',
        })
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(created.json()['opening_date'], '2025-12-31')
        asset_id = created.json()['id']

        # assets_only can still edit non-opening fields, but cannot change or clear opening_date.
        self.authenticate('assets_only_mgr', PASSWORD)
        self.assertEqual(self.api('PATCH', f'{ASSETS}/{asset_id}', json={'name': 'Renamed Opening'}).status_code, 200)
        self.assertRefused(self.api('PATCH', f'{ASSETS}/{asset_id}', json={'opening_date': '2024-12-31'}), 403, 'forbidden')
        self.assertRefused(self.api('PATCH', f'{ASSETS}/{asset_id}', json={'opening_date': None}), 403, 'forbidden')

        # Validating marks <= opening_date as init_entry (non-zero, never posted) and later lines as open.
        self.authenticate(self.manager.login, PASSWORD)
        validated = self.api('POST', f'{ASSETS}/{asset_id}/validate', json={})
        self.assertEqual(validated.status_code, 200, validated.text)
        asset = self.env['account.asset'].browse(asset_id)
        self.assertEqual(self.board(asset), [
            ('2024-12-31', 2400.0, True),
            ('2025-12-31', 2400.0, True),
            ('2026-12-31', 2400.0, False),
            ('2027-12-31', 2400.0, False),
            ('2028-12-31', 2400.0, False),
        ])
        self.assertEqual((asset.value_depreciated, asset.value_residual), (4800.0, 7200.0))
        moves, error_log = asset._compute_entries('2026-12-31', check_triggers=True)
        self.assertFalse(error_log)
        self.assertEqual(len(moves), 1)
        self.assertEqual(self.env['account.move'].browse(moves).date.isoformat(), '2026-12-31')

    def test_incoming_init_entry_is_ignored_and_locked_nonzero_ordinary_line_is_refused(self):
        profile = self.asset_profile(self.company)
        asset = self.make_asset(profile, '2024-01-01', 12000)
        self.force_lock('2024-12-31')
        with self.assertRaises(PostingRefused) as refusal:
            self.env['account.asset.line'].create({
                'asset_id': asset.id, 'type': 'depreciate', 'name': 'Forged',
                'line_date': '2024-12-31', 'amount': 2400.0, 'init_entry': True,
            })
        self.assertEqual((refusal.exception.code, refusal.exception.field), ('period_locked', 'date_start'))
        # Even in an open period, incoming init_entry=True on an ordinary asset is stripped.
        open_line = self.env['account.asset.line'].create({
            'asset_id': asset.id, 'type': 'depreciate', 'name': 'Open',
            'line_date': '2025-12-31', 'amount': 2400.0, 'init_entry': True,
        })
        self.assertFalse(open_line.init_entry)

    # --- per-company branch isolation & draft_assets_in_period blocker ----------------------------------

    def test_setting_is_read_for_the_records_company_not_the_working_company(self):
        branch = self.make_branch('Isolation Branch')
        profile = self.asset_profile(self.company)
        self.force_lock('2024-12-31')

        # Parent carry_forward, branch refuse: working in parent, parent draft passes, branch draft refuses.
        self.set_mode('carry_forward', self.company)
        self.set_mode('refuse', branch)
        parent_asset = self.make_asset(profile, '2024-01-01', company=self.company)
        parent_asset.validate()
        self.assertEqual(parent_asset.state, 'open')
        with self.assertRaises(PostingRefused):
            self.make_asset(profile, '2024-01-01', company=branch)

        # Inverse: parent refuse, branch carry_forward.
        self.set_mode('refuse', self.company)
        self.set_mode('carry_forward', branch)
        with self.assertRaises(PostingRefused):
            self.make_asset(profile, '2024-01-01', company=self.company)
        branch_asset = self.make_asset(profile, '2024-01-01', company=branch)
        branch_asset.validate()
        self.assertEqual(branch_asset.state, 'open')
        self.assertEqual(self.board(branch_asset)[:2], [('2024-12-31', 0.0, True), ('2025-12-31', 4800.0, False)])

    def test_draft_assets_in_period_blocker_applies_only_in_refuse_mode_and_spans_branches(self):
        profile = self.asset_profile(self.company)
        draft = self.make_asset(profile, '2025-06-01', 12000)
        opening_draft = self.make_asset(profile, '2025-06-01', 12000, liwan_opening_date='2025-12-31')
        future_draft = self.make_asset(profile, '2026-06-01', 12000)
        self.assertTrue(opening_draft and future_draft)

        # In carry_forward mode, draft ordinary assets do NOT block locking or closing.
        self.set_mode('carry_forward')
        preview_cf = self.api('GET', f'{YEARS}/2025/closing-preview').json()
        self.assertNotIn('draft_assets_in_period', [b['code'] for b in preview_cf['blockers']])

        # In refuse mode, only the ordinary draft starting <= 2025-12-31 blocks setup fiscal/hard lock and closing.
        self.set_mode('refuse')
        preview = self.api('GET', f'{YEARS}/2025/closing-preview').json()
        blockers = {b['code']: b['details'] for b in preview['blockers']}
        self.assertEqual(blockers.get('draft_assets_in_period'), {'count': 1})

        fiscal_refused = self.setup_api(
            'PATCH', f'{SETUP}/fiscal', user=self.manager, company=self.company,
            json={'fiscalyear_lock_date': '2025-12-31'},
        )
        self.assertRefused(fiscal_refused, 422, 'draft_assets_in_period', 'fiscalyear_lock_date')
        self.assertEqual(fiscal_refused.json()['details'], {'count': 1})

        hard_refused = self.setup_api(
            'POST', f'{SETUP}/fiscal/lock', user=self.manager, company=self.company,
            json={'hard_lock_date': '2025-12-31', 'confirm': True},
        )
        self.assertRefused(hard_refused, 422, 'draft_assets_in_period', 'hard_lock_date')
        self.assertEqual(hard_refused.json()['details'], {'count': 1})

        # Cross-branch: parent in carry_forward, branch in refuse (parent manager not a member of branch).
        draft.unlink()
        self.set_mode('carry_forward', self.company)
        branch = self.make_branch('Blocker Branch')
        self.set_mode('refuse', branch)
        branch_draft = self.make_asset(profile, '2025-05-01', 12000, company=branch)
        self.assertNotIn(branch, self.manager.company_ids)

        branch_blocked = self.setup_api(
            'POST', f'{SETUP}/fiscal/lock', user=self.manager, company=self.company,
            json={'hard_lock_date': '2025-12-31', 'confirm': True},
        )
        self.assertRefused(branch_blocked, 422, 'draft_assets_in_period', 'hard_lock_date')
        self.assertEqual(branch_blocked.json()['details'], {'count': 1})
        self.assertIn(
            'draft_assets_in_period',
            [b['code'] for b in self.api('GET', f'{YEARS}/2025/closing-preview').json()['blockers']],
        )

        # Inverse: parent refuse, branch carry_forward -> branch draft is NOT counted.
        self.set_mode('refuse', self.company)
        self.set_mode('carry_forward', branch)
        self.assertEqual(
            self.env['account.asset']._liwan_locked_draft_count(self.company, '2025-12-31'),
            0,
        )
        self.assertTrue(branch_draft.exists())
