# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import MANAGER_PASSWORD
from .oca_common import ASSETS, LiwanFinanceOcaCase
from .write_common import INVOICES, PASSWORD
from odoo.addons.liwan_finance.models.posting_gate import PostingRefused

ENTRIES = '/api/v1/finance/entries'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceAssetCorrection(LiwanFinanceOcaCase):
    """AS1: Validated asset correction, reset to draft, LIFO open-period reversal, and GL parity."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.depreciation_profile = cls.asset_profile(cls.company)
        cls.other_profile = cls.asset_profile(cls.other_company)
        cls.plan = cls.env['account.analytic.plan'].create({'name': 'Asset Centers'})
        cls.center_a = cls.env['account.analytic.account'].create({
            'name': 'Center A', 'code': 'CA', 'plan_id': cls.plan.id, 'company_id': cls.company.id,
        })
        cls.center_b = cls.env['account.analytic.account'].create({
            'name': 'Center B', 'code': 'CB', 'plan_id': cls.plan.id, 'company_id': cls.company.id,
        })
        cls.foreign_center = cls.env['account.analytic.account'].create({
            'name': 'Foreign Center', 'code': 'FC', 'plan_id': cls.plan.id, 'company_id': cls.other_company.id,
        })
        cls.gain_account = cls.env['account.account'].with_company(cls.company).create({
            'code': '710901', 'name': 'Gain on asset disposal', 'account_type': 'income_other',
            'company_ids': [Command.set(cls.company.ids)],
        })
        cls.loss_account = cls.env['account.account'].with_company(cls.company).create({
            'code': '580901', 'name': 'Loss on asset disposal', 'account_type': 'expense_other',
            'company_ids': [Command.set(cls.company.ids)],
        })

    def create_asset(self, *, validate=True, depreciate_until=None, **overrides):
        body = {
            'profile_id': self.depreciation_profile.id,
            'name': 'Server rack',
            'code': 'SRV-1',
            'purchase_value': 12000,
            'date_start': '2023-01-01',
            **overrides,
        }
        res = self.api('POST', ASSETS, json=body)
        self.assertEqual(res.status_code, 201, res.text)
        asset = res.json()
        if validate:
            val = self.api('POST', f'{ASSETS}/{asset["id"]}/validate', json={})
            self.assertEqual(val.status_code, 200, val.text)
            asset = val.json()
        if depreciate_until:
            dep = self.api('POST', f'{ASSETS}/compute-depreciation', json={'date': depreciate_until})
            self.assertEqual(dep.status_code, 200, dep.text)
            asset = self.api('GET', f'{ASSETS}/{asset["id"]}').json()
        return asset

    def correct(self, asset, **body):
        return self.api('POST', f'{ASSETS}/{asset["id"]}/correct', json=body)

    def reset_to_draft(self, asset, body=None):
        return self.api('POST', f'{ASSETS}/{asset["id"]}/reset-to-draft', json=body if body is not None else {})

    def reverse_line(self, asset, line_id, **body):
        return self.api('POST', f'{ASSETS}/{asset["id"]}/lines/{line_id}/reverse', json=body)

    def deprec_lines(self, asset_json):
        return [line for line in asset_json['lines'] if line['type'] == 'depreciate']

    def events(self, action, asset_id, company=None):
        return self.env['liwan.finance.audit.event'].search([
            ('action', '=', action),
            ('res_id', '=', asset_id),
            ('company_id', '=', (company or self.company).id),
        ], order='id')

    def create_bill_asset(self, *, validate=True, amount=10000, day='2025-01-15'):
        bill = self.api('POST', INVOICES, json={
            'move_type': 'in_invoice',
            'partner_id': self.vendor.id,
            'invoice_date': day,
            'invoice_date_due': day,
            'lines': [{
                'name': 'Bill-owned machine',
                'account_id': self.account('106002').id,
                'quantity': 1,
                'price_unit': amount,
                'asset_profile_id': self.depreciation_profile.id,
            }],
        })
        self.assertEqual(bill.status_code, 201, bill.text)
        bill_id = bill.json()['id']
        posted = self.api('POST', f'{INVOICES}/{bill_id}/post', json={})
        self.assertEqual(posted.status_code, 200, posted.text)
        asset_id = posted.json()['lines'][0]['asset']['id']
        if validate:
            val = self.api('POST', f'{ASSETS}/{asset_id}/validate', json={})
            self.assertEqual(val.status_code, 200, val.text)
        return bill_id, self.api('GET', f'{ASSETS}/{asset_id}').json()

    def gl_balance(self, account_code, company=None):
        company = company or self.company
        account = self.account(account_code, company)
        lines = self.env['account.move.line'].search([
            ('company_id', '=', company.id),
            ('account_id', '=', account.id),
            ('parent_state', '=', 'posted'),
        ])
        return company.currency_id.round(sum(lines.mapped('balance'))) + 0.0

    # --- 1. Metadata edits on open asset ---------------------------------------------------------------

    def test_metadata_edits_on_open_asset_keep_posted_moves_and_flow_to_future_moves(self):
        asset = self.create_asset(depreciate_until='2023-12-31')
        posted_before = [line for line in self.deprec_lines(asset) if line['posted']]
        self.assertEqual(len(posted_before), 1)
        first_move = self.env['account.move'].browse(posted_before[0]['entry']['id'])
        first_expense = first_move.line_ids.filtered(lambda row: row.account_id == self.account('400064'))
        self.assertEqual(first_expense.name, 'Server rack')
        self.assertFalse(first_expense.partner_id)
        self.assertFalse(first_expense.analytic_distribution)

        # Metadata-only correction requires no reason and updates all metadata fields.
        res = self.correct(
            asset,
            name='Main server rack',
            code='SRV-02',
            note='Relocated to DC2',
            partner_id=self.vendor.id,
            analytic_distribution={str(self.center_a.id): 60, str(self.center_b.id): 40},
        )
        self.assertEqual(res.status_code, 200, res.text)
        updated = res.json()
        self.assertEqual(updated['name'], 'Main server rack')
        self.assertEqual(updated['code'], 'SRV-02')
        self.assertEqual(updated['note'], 'Relocated to DC2')
        self.assertEqual(updated['partner']['id'], self.vendor.id)
        self.assertEqual(
            [(share['account']['id'], share['percent']) for share in updated['analytic_distribution']],
            sorted([(self.center_a.id, 60), (self.center_b.id, 40)]),
        )
        # First posted move stays completely untouched.
        first_move.invalidate_recordset()
        self.assertEqual(first_expense.name, 'Server rack')
        self.assertFalse(first_expense.partner_id)
        self.assertFalse(first_expense.analytic_distribution)

        # Audit event records exact sorted fields and before/after pairs.
        ev = self.events('asset_corrected', asset['id'])
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev.fields_written, 'analytic_distribution, code, name, note, partner_id')
        self.assertIn('name: Server rack>Main server rack', ev.outcome)
        self.assertIn('code: SRV-1>SRV-02', ev.outcome)
        self.assertIn(f'partner_id: >{self.vendor.id}', ev.outcome)

        # No-op submission writes no second audit row.
        noop = self.correct(asset, name='Main server rack', code='SRV-02')
        self.assertEqual(noop.status_code, 200, noop.text)
        self.assertEqual(len(self.events('asset_corrected', asset['id'])), 1)

        # Next posted depreciation inherits new name, partner_id, and analytic_distribution.
        dep = self.api('POST', f'{ASSETS}/compute-depreciation', json={'date': '2024-12-31'})
        self.assertEqual(dep.status_code, 200, dep.text)
        after_dep = self.api('GET', f'{ASSETS}/{asset["id"]}').json()
        second_line = next(line for line in self.deprec_lines(after_dep) if line['date'] == '2024-12-31')
        second_move = self.env['account.move'].browse(second_line['entry']['id'])
        second_expense = second_move.line_ids.filtered(lambda row: row.account_id == self.account('400064'))
        self.assertEqual(second_expense.name, 'Main server rack')
        self.assertEqual(second_expense.partner_id, self.vendor)
        self.assertEqual(
            {k: float(v) for k, v in (second_expense.analytic_distribution or {}).items()},
            {str(self.center_a.id): 60.0, str(self.center_b.id): 40.0},
        )

        # Validation & module gate on partner_id and analytic_distribution.
        self.assertRefused(self.correct(asset, partner_id=self.foreign_partner.id), 422, 'invalid', 'partner_id')
        self.assertRefused(
            self.correct(asset, analytic_distribution={str(self.foreign_center.id): 100}),
            422, 'invalid', 'analytic_distribution',
        )
        self.assertRefused(
            self.correct(asset, analytic_distribution={str(self.center_a.id): 70, str(self.center_b.id): 40}),
            422, 'invalid', 'analytic_distribution',
        )
        # Disabling analytic blocks new non-empty distribution, allows clearing and repeating unchanged.
        self.env['liwan.finance.settings']._liwan_ensure(self.company).module_analytic = False
        self.assertRefused(
            self.correct(asset, analytic_distribution={str(self.center_a.id): 100}),
            403, 'module_disabled',
        )
        cleared = self.correct(asset, partner_id=None, analytic_distribution={})
        self.assertEqual(cleared.status_code, 200, cleared.text)
        self.assertIsNone(cleared.json()['partner'])
        self.assertEqual(cleared.json()['analytic_distribution'], [])

    # --- 2. Prospective estimate changes (IAS 8.36 / IAS 16.51) ----------------------------------------

    def test_prospective_salvage_and_life_changes_spread_without_negative_catchup(self):
        # 12,000 / 5 yr linear -> 2,400/yr. Post 2 years -> 4,800 depreciated, 7,200 residual.
        asset = self.create_asset(depreciate_until='2024-12-31')
        self.assertEqual((asset['value_depreciated'], asset['value_residual']), (4800.0, 7200.0))

        # Reason is required for estimate changes.
        self.assertRefused(self.correct(asset, method_number=8), 422, 'reason_required', 'reason')
        self.assertRefused(self.correct(asset, method_number=8, reason='   '), 422, 'reason_required', 'reason')

        # Extend useful life 5 -> 8 years: remaining 7,200 spreads over 6 remaining years = 1,200/yr (NEVER -300!).
        extended = self.correct(asset, method_number=8, reason='Extended useful life per annual review')
        self.assertEqual(extended.status_code, 200, extended.text)
        ext = extended.json()
        lines = self.deprec_lines(ext)
        self.assertEqual(len(lines), 8)
        posted = [line for line in lines if line['posted']]
        unposted = [line for line in lines if not line['posted']]
        self.assertEqual([line['amount'] for line in posted], [2400.0, 2400.0])
        self.assertEqual([line['amount'] for line in unposted], [1200.0] * 6)
        self.assertTrue(all(line['amount'] > 0 for line in unposted))
        self.assertEqual(sum(line['amount'] for line in lines), 12000.0)
        # Chatter note posted with reason & audit event written.
        record = self.env['account.asset'].browse(asset['id'])
        self.assertTrue(any('Extended useful life per annual review' in (m.body or '') for m in record.message_ids))
        ev = self.events('asset_corrected', asset['id'])
        self.assertEqual((ev.fields_written, ev.outcome), ('method_number', 'method_number: 5>8'))
        # Asset profile stays untouched!
        self.assertEqual(self.depreciation_profile.method_number, 5)

        # Shorten useful life 8 -> 3 years: remaining 7,200 lands in Year 3.
        shortened = self.correct(asset, method_number=3, reason='Shortened life')
        self.assertEqual(shortened.status_code, 200, shortened.text)
        short_unposted = [line for line in self.deprec_lines(shortened.json()) if not line['posted']]
        self.assertEqual([line['amount'] for line in short_unposted], [7200.0])

        # Shortening to <= last posted date (2 years) is refused with duration_before_posted.
        self.assertRefused(
            self.correct(asset, method_number=2, reason='Too short'),
            422, 'duration_before_posted', 'method_number',
        )
        self.assertRefused(
            self.correct(asset, method_number=1, reason='Way too short'),
            422, 'duration_before_posted', 'method_number',
        )

        # Raise salvage_value to 2,400 and extend to 5 yrs -> remaining = 9,600 - 4,800 = 4,800 over 3 yrs = 1,600/yr.
        raised = self.correct(asset, salvage_value=2400, method_number=5, reason='Salvage review')
        self.assertEqual(raised.status_code, 200, raised.text)
        r_fresh = self.api('GET', f'{ASSETS}/{asset["id"]}').json()
        r_lines = self.deprec_lines(r_fresh)
        self.assertEqual([line['amount'] for line in r_lines if line['posted']], [2400.0, 2400.0])
        self.assertEqual(
            [(line['amount'], line['depreciated_value'], line['remaining_value']) for line in r_lines if not line['posted']],
            [(1600.0, 4800.0, 3200.0), (1600.0, 6400.0, 1600.0), (1600.0, 8000.0, 0.0)],
        )

        # Lower salvage_value to 1,200 -> remaining = 10,800 - 4,800 = 6,000 over 3 yrs = 2,000/yr.
        lowered = self.correct(asset, salvage_value=1200, reason='Lower salvage')
        self.assertEqual(lowered.status_code, 200, lowered.text)
        l_fresh = self.api('GET', f'{ASSETS}/{asset["id"]}').json()
        self.assertEqual(
            [(line['amount'], line['depreciated_value'], line['remaining_value']) for line in self.deprec_lines(l_fresh) if not line['posted']],
            [(2000.0, 4800.0, 4000.0), (2000.0, 6800.0, 2000.0), (2000.0, 8800.0, 0.0)],
        )

        # Salvage exceeding carrying amount (depreciation_base < already_depreciated) is refused.
        self.assertRefused(
            self.correct(asset, salvage_value=7201, reason='Too high'),
            422, 'base_below_depreciated', 'salvage_value',
        )

        # Salvage reaching carrying amount (depreciation_base == already_depreciated = 4,800 -> residual 0):
        # unposted lines removed and asset closes (IAS 16.54).
        closed = self.correct(asset, salvage_value=7200, reason='Salvage equals carrying amount')
        self.assertEqual(closed.status_code, 200, closed.text)
        closed_data = closed.json()
        self.assertEqual(closed_data['state'], 'close')
        self.assertEqual(closed_data['value_residual'], 0.0)
        self.assertEqual([line for line in self.deprec_lines(closed_data) if not line['posted']], [])
        self.assertEqual(len(self.deprec_lines(closed_data)), 2)

    def test_prospective_method_switch_linear_to_degressive_and_back(self):
        # 10,000 / 5 yr linear -> Year 1 posted = 2,000, remaining = 8,000 over 4 yrs.
        asset = self.create_asset(purchase_value=10000, depreciate_until='2023-12-31')
        self.assertEqual(asset['value_residual'], 8000.0)

        # Switch linear -> degressive (factor 0.4): Y2=3200, Y3=1920, Y4=1152, Y5=1728; sum=8000.
        degr = self.correct(asset, method='degressive', method_progress_factor=0.4, reason='Accelerated wear')
        self.assertEqual(degr.status_code, 200, degr.text)
        degr_data = degr.json()
        self.assertEqual((degr_data['method'], degr_data['method_progress_factor']), ('degressive', 0.4))
        unposted = [line['amount'] for line in self.deprec_lines(degr_data) if not line['posted']]
        self.assertEqual(unposted, [3200.0, 1920.0, 1152.0, 1728.0])
        self.assertEqual(sum(line['amount'] for line in self.deprec_lines(degr_data)), 10000.0)
        self.assertEqual(self.depreciation_profile.method, 'linear')

        # Switch degressive -> linear: remaining 8,000 spreads equally = 2,000/yr.
        lin = self.correct(asset, method='linear', reason='Return to linear')
        self.assertEqual(lin.status_code, 200, lin.text)
        lin_unposted = [line['amount'] for line in self.deprec_lines(lin.json()) if not line['posted']]
        self.assertEqual(lin_unposted, [2000.0, 2000.0, 2000.0, 2000.0])

    # --- 3. Locked-period & AS0 locked_depreciation matrix ---------------------------------------------

    def test_locked_period_with_posted_lines_allows_prospective_correction_in_both_modes(self):
        asset = self.create_asset(depreciate_until='2024-12-31')
        posted_before = [
            (line['id'], line['date'], line['amount'], line['entry']['id'])
            for line in self.deprec_lines(asset) if line['posted']
        ]
        self.company.fiscalyear_lock_date = '2024-12-31'
        settings = self.env['liwan.finance.settings']._liwan_ensure(self.company)

        # Mode 1: refuse -> succeeds because all unposted lines (2025..2027) are strictly after lock date.
        settings.locked_depreciation = 'refuse'
        res_refuse = self.correct(asset, method_number=6, reason='Extend in refuse mode')
        self.assertEqual(res_refuse.status_code, 200, res_refuse.text)
        self.assertEqual(
            [line['amount'] for line in self.deprec_lines(res_refuse.json()) if not line['posted']],
            [1800.0, 1800.0, 1800.0, 1800.0],
        )

        # Mode 2: carry_forward -> also succeeds, posted lines untouched.
        settings.locked_depreciation = 'carry_forward'
        res_carry = self.correct(asset, method_number=8, reason='Extend in carry mode')
        self.assertEqual(res_carry.status_code, 200, res_carry.text)
        posted_after = [
            (line['id'], line['date'], line['amount'], line['entry']['id'])
            for line in self.deprec_lines(res_carry.json()) if line['posted']
        ]
        self.assertEqual(posted_after, posted_before)
        self.assertEqual(
            [line['amount'] for line in self.deprec_lines(res_carry.json()) if not line['posted']],
            [1200.0] * 6,
        )

    def test_unposted_locked_lines_respect_carry_forward_and_refuse_modes(self):
        # Lock 2023-12-31 before creating a 5-year asset starting 2023-01-01 in carry_forward mode.
        settings = self.env['liwan.finance.settings']._liwan_ensure(self.company)
        settings.locked_depreciation = 'carry_forward'
        self.company.fiscalyear_lock_date = '2023-12-31'

        asset = self.create_asset(purchase_value=12000, date_start='2023-01-01')
        # Year 1 (2023-12-31) is an AS0 zero carry-forward line (init_entry=True, amount=0); Year 2 carries 4,800.
        lines = self.deprec_lines(asset)
        self.assertEqual((lines[0]['date'], lines[0]['amount']), ('2023-12-31', 0.0))
        self.assertEqual((lines[1]['date'], lines[1]['amount']), ('2024-12-31', 4800.0))

        # Post Year 2 (2024-12-31 = 4,800), then lock 2025-12-31 so Year 3 (2025) is an unposted locked line!
        dep = self.api('POST', f'{ASSETS}/compute-depreciation', json={'date': '2024-12-31'})
        self.assertEqual(dep.status_code, 200, dep.text)
        self.company.fiscalyear_lock_date = '2025-12-31'

        # In carry_forward mode: extend to 6 years (remaining 7,200 over 2025..2028 = 4 periods -> 1,800 each).
        # 2025 is locked -> 0.00 (init_entry=True); 2026 carries 2025's 1,800 + its own 1,800 = 3,600; 2027 & 2028 = 1,800.
        carried = self.correct(asset, method_number=6, reason='Carry forward locked 2025')
        self.assertEqual(carried.status_code, 200, carried.text)
        by_date = {line['date']: line['amount'] for line in self.deprec_lines(carried.json())}
        self.assertEqual(by_date['2024-12-31'], 4800.0)
        self.assertEqual(by_date['2025-12-31'], 0.0)
        self.assertEqual(by_date['2026-12-31'], 3600.0)
        self.assertEqual(by_date['2027-12-31'], 1800.0)
        self.assertEqual(by_date['2028-12-31'], 1800.0)
        self.assertEqual(sum(by_date.values()), 12000.0)

        # Whole remaining life locked (shorten to 3 yrs -> only 2025 remains, and 2025 is locked): refused 422 period_locked.
        whole_locked = self.correct(asset, method_number=3, reason='Whole remaining locked')
        self.assertRefused(whole_locked, 422, 'period_locked', 'date_start')
        self.assertTrue(whole_locked.json()['details']['lines'])
        # Rolled back cleanly: still 6 years.
        self.assertEqual(self.api('GET', f'{ASSETS}/{asset["id"]}').json()['method_number'], 6)

        # Switch to refuse mode: unposted locked 2025 refuses atomically and rolls back!
        settings.locked_depreciation = 'refuse'
        refused = self.correct(asset, salvage_value=1000, reason='Refuse locked unposted')
        self.assertRefused(refused, 422, 'period_locked', 'date_start')
        self.assertTrue(refused.json()['details']['lines'])
        after_refusal = self.api('GET', f'{ASSETS}/{asset["id"]}').json()
        self.assertEqual(after_refusal['salvage_value'], 0.0)
        self.assertEqual(after_refusal['method_number'], 6)

    def test_opening_date_asset_preserves_opening_lines_on_prospective_correction(self):
        asset = self.create_asset(purchase_value=10000, date_start='2023-01-01', opening_date='2024-12-31')
        # 2023 & 2024 are opening init_entry lines (2,000 each -> 4,000 depreciated, 6,000 residual).
        self.assertEqual((asset['value_depreciated'], asset['value_residual']), (4000.0, 6000.0))
        self.assertEqual(asset['opening_date'], '2024-12-31')

        # Prospective salvage change (1,500) spreads 10,000 - 1,500 - 4,000 = 4,500 over 2025, 2026, 2027 = 1,500/yr.
        res = self.correct(asset, salvage_value=1500, reason='Salvage revision on migrated asset')
        self.assertEqual(res.status_code, 200, res.text)
        fresh = self.api('GET', f'{ASSETS}/{asset["id"]}').json()
        lines = self.deprec_lines(fresh)
        self.assertEqual(
            [(line['date'], line['amount']) for line in lines],
            [
                ('2023-12-31', 2000.0),
                ('2024-12-31', 2000.0),
                ('2025-12-31', 1500.0),
                ('2026-12-31', 1500.0),
                ('2027-12-31', 1500.0),
            ],
        )
        # Running depreciated/remaining on unposted lines follow the new base (8,500) and end at 0.0.
        self.assertEqual(
            [(line['depreciated_value'], line['remaining_value']) for line in lines[2:]],
            [(4000.0, 3000.0), (5500.0, 1500.0), (7000.0, 0.0)],
        )
        # Changing opening_date on an open asset via /correct is refused.
        self.assertRefused(
            self.correct(asset, opening_date='2023-12-31'),
            422, 'immutable_with_posted_entries', 'opening_date',
        )

    # --- 4. Immutable fields & state guards ------------------------------------------------------------

    def test_immutable_fields_state_guards_and_bill_linked_refusals(self):
        draft = self.create_asset(validate=False)
        self.assertRefused(self.correct(draft, name='Nope'), 422, 'invalid_state')

        open_asset = self.create_asset(depreciate_until='2023-12-31')
        self.assertFalse(open_asset['bill_linked'])
        for field, value in (
            ('purchase_value', 15000),
            ('date_start', '2024-01-01'),
            ('opening_date', '2023-12-31'),
            ('profile_id', self.depreciation_profile.id),
            ('method_time', 'number'),
            ('method_period', 'month'),
            ('prorata', True),
        ):
            with self.subTest(immutable=field):
                self.assertRefused(
                    self.correct(open_asset, **{field: value}),
                    422, 'immutable_with_posted_entries', field,
                )

        # Bad bounds / shapes -> 422 invalid.
        for bad, field in (
            ({}, None),
            ({'reason': 'Only reason'}, None),
            ({'unknown_key': 1}, 'unknown_key'),
            ({'method': 'linear-limit', 'reason': 'x'}, 'method'),
            ({'method_number': 0, 'reason': 'x'}, 'method_number'),
            ({'method_number': 1201, 'reason': 'x'}, 'method_number'),
            ({'method_number': 4.5, 'reason': 'x'}, 'method_number'),
            ({'method_progress_factor': 0, 'reason': 'x'}, 'method_progress_factor'),
            ({'method_progress_factor': 1, 'reason': 'x'}, 'method_progress_factor'),
            ({'salvage_value': 12001, 'reason': 'x'}, 'salvage_value'),
        ):
            with self.subTest(bad=bad):
                self.assertRefused(self.correct(open_asset, **bad), 422, 'invalid', field)

        # Bill-linked open asset refuses purchase_value / profile_id with asset_linked_to_bill.
        _bill_id, bill_asset = self.create_bill_asset(validate=True)
        self.assertTrue(bill_asset['bill_linked'])
        self.assertRefused(self.correct(bill_asset, purchase_value=15000), 422, 'asset_linked_to_bill', 'purchase_value')
        self.assertRefused(self.correct(bill_asset, profile_id=self.depreciation_profile.id), 422, 'asset_linked_to_bill', 'profile_id')

        # Disposed (removed) asset refuses /correct and /reset-to-draft.
        disposed = self.api('POST', f'{ASSETS}/{open_asset["id"]}/dispose', json={
            'date_remove': '2024-06-30', 'min_account_id': self.loss_account.id,
        })
        self.assertEqual(disposed.status_code, 200, disposed.text)
        self.assertRefused(self.correct(open_asset, name='After disposal'), 422, 'invalid_state')
        self.assertRefused(self.reset_to_draft(open_asset), 422, 'invalid_state')

    # --- 5. Reset to draft -----------------------------------------------------------------------------

    def test_reset_to_draft_lifecycle_guards_and_bill_unblocking(self):
        # 5a. Open asset with 0 posted lines (including AS0 zero carry-forward line) resets cleanly.
        self.company.fiscalyear_lock_date = '2023-12-31'
        asset = self.create_asset(purchase_value=10000, date_start='2023-01-01')
        self.assertIn('reset_to_draft', asset['allowed_actions'])
        self.assertRefused(self.reset_to_draft(asset, {'extra': 1}), 422, 'invalid', 'extra')

        reset = self.reset_to_draft(asset)
        self.assertEqual(reset.status_code, 200, reset.text)
        draft = reset.json()
        self.assertEqual(draft['state'], 'draft')
        self.assertEqual(self.deprec_lines(draft), [])
        ev = self.events('asset_reset_to_draft', asset['id'])
        self.assertEqual((len(ev), ev.fields_written, ev.outcome), (1, 'state', 'open>draft'))
        # Can now edit purchase_value and date_start in draft and re-validate cleanly.
        self.company.fiscalyear_lock_date = False
        patched = self.api('PATCH', f'{ASSETS}/{asset["id"]}', json={'purchase_value': 15000, 'date_start': '2024-01-01'})
        self.assertEqual(patched.status_code, 200, patched.text)
        reval = self.api('POST', f'{ASSETS}/{asset["id"]}/validate', json={})
        self.assertEqual(reval.status_code, 200, reval.text)
        self.assertEqual(sum(line['amount'] for line in self.deprec_lines(reval.json())), 15000.0)

        # 5b. Once a depreciation entry is posted, reset-to-draft is refused with has_posted_depreciation.
        self.api('POST', f'{ASSETS}/compute-depreciation', json={'date': '2024-12-31'})
        running = self.api('GET', f'{ASSETS}/{asset["id"]}').json()
        self.assertNotIn('reset_to_draft', running['allowed_actions'])
        self.assertIn({'action': 'reset_to_draft', 'reason': 'has_posted_depreciation'}, running['blocked_actions'])
        self.assertRefused(self.reset_to_draft(running), 422, 'has_posted_depreciation')

        # 5c. Bill-linked validated asset reset to draft unblocks bill reset-to-draft.
        bill_id, bill_asset = self.create_bill_asset(validate=True)
        self.assertEqual(self.reset_to_draft(bill_asset).status_code, 200)
        bill_reset = self.api('POST', f'{INVOICES}/{bill_id}/reset-to-draft', json={})
        self.assertEqual(bill_reset.status_code, 200, bill_reset.text)

        # 5d. Opening-date asset requires finance.setup.manage on asset.company_id to reset to draft.
        migrated = self.create_asset(purchase_value=10000, date_start='2023-01-01', opening_date='2024-12-31')
        asset_only = self.user_with('as1_asset_only', ['finance.assets.read', 'finance.assets.manage'])
        self.authenticate(asset_only.login, PASSWORD)
        viewed = self.api('GET', f'{ASSETS}/{migrated["id"]}').json()
        self.assertNotIn('reset_to_draft', viewed['allowed_actions'])
        self.assertRefused(self.reset_to_draft(migrated), 403, 'forbidden')

        self.authenticate(self.manager.login, MANAGER_PASSWORD)
        reset_mig = self.reset_to_draft(migrated)
        self.assertEqual(reset_mig.status_code, 200, reset_mig.text)
        self.assertEqual(reset_mig.json()['state'], 'draft')
        self.assertEqual(self.deprec_lines(reset_mig.json()), [])

    # --- 6. LIFO open-period reversal & entry reset guard ----------------------------------------------

    def _set_entry_policy(self, **policy):
        path = '/api/v1/finance/settings'
        result = self.api('PATCH', path, json={
            'revision': self.api('GET', path).json()['revision'], 'modules': {'approvals': True},
        })
        self.assertEqual(result.status_code, 200, result.text)
        if policy.get('approval') == 'always':
            bound = self.api('POST', '/api/v1/finance/approval-processes/entry/default', json={
                'revision': result.json()['revision'],
            })
            self.assertEqual(bound.status_code, 201, bound.text)
        result = self.api('PATCH', path, json={
            'revision': self.api('GET', path).json()['revision'], 'policy': {'entry': policy},
        })
        self.assertEqual(result.status_code, 200, result.text)

    def _assert_asset_reversal_ignores_entry_policy(self, **policy):
        self._set_entry_policy(**policy)
        asset = self.create_asset(depreciate_until='2023-12-31')
        line = next(line for line in self.deprec_lines(asset) if line['posted'])
        original = self.env['account.move'].browse(line['entry']['id'])
        asset_mgr = self.user_with('as1_asset_mgr_policy', ['finance.assets.read', 'finance.assets.manage'])
        self.authenticate(asset_mgr.login, PASSWORD)
        view = self.api('GET', f'{ASSETS}/{asset["id"]}')
        self.assertEqual(view.status_code, 200, view.text)
        self.assertIn('reverse_last_depreciation', view.json()['allowed_actions'])

        result = self.reverse_line(asset, line['id'], date='2024-01-10')
        self.assertEqual(result.status_code, 200, result.text)
        reversal = original.reversal_move_ids
        self.assertEqual(len(reversal), 1)
        self.assertEqual(reversal.state, 'posted')
        self.assertFalse(self.env['liwan.operation.request'].search_count([('finance_move_id', '=', reversal.id)]))

        # A manual entry with the same origin but no server-side marker still follows the entry rules.
        manual = original.with_user(self.manager).copy({'reversed_entry_id': original.id, 'date': '2024-01-10'})
        self.assertFalse(manual.line_ids.asset_id)
        self.assertEqual(manual._liwan_posting_kind().name, 'entry')
        with self.assertRaisesRegex(AccessError, 'requires its posting permission'), self.env.cr.savepoint():
            manual.with_user(asset_mgr)._post(soft=False)
        self.authenticate(self.manager.login, MANAGER_PASSWORD)
        status, code = (422, 'approval_required') if policy.get('approval') == 'always' else (403, 'segregation_violation')
        self.assertRefused(self.api('POST', f'{ENTRIES}/{manual.id}/post', json={}), status, code)
        self.assertEqual(manual.state, 'draft')

    def test_asset_reversal_ignores_required_entry_approval(self):
        self._assert_asset_reversal_ignores_entry_policy(approval='always')

    def test_asset_reversal_ignores_entry_creator_segregation(self):
        self._assert_asset_reversal_ignores_entry_policy(segregation='creator_cannot_post')

    def test_asset_reversal_posting_gate_refuses_a_locked_reversal_date(self):
        asset = self.create_asset(depreciate_until='2023-12-31')
        line = self.env['account.asset.line'].browse(next(line['id'] for line in self.deprec_lines(asset) if line['posted']))
        original = line.move_id
        asset_mgr = self.user_with('as1_asset_mgr_locked', ['finance.assets.read', 'finance.assets.manage'])
        self.force_lock('2024-01-10')
        with self.assertRaises(PostingRefused) as raised, self.env.cr.savepoint():
            line.with_user(asset_mgr)._liwan_reverse_move(fields.Date.to_date('2024-01-10'))
        self.assertEqual(raised.exception.code, 'period_locked')
        self.assertFalse(original.reversal_move_ids)
        self.assertEqual(line.move_id, original)

    def test_lifo_open_period_reversal_and_asset_linked_entry_guard(self):
        # 2-year asset (2023, 2024) posted fully -> state == 'close'.
        two_year = self.env['account.asset.profile'].with_company(self.company).create({
            'name': 'Laptop 2 years', 'company_id': self.company.id,
            'account_asset_id': self.account('106002').id,
            'account_depreciation_id': self.account('106007').id,
            'account_expense_depreciation_id': self.account('400064').id,
            'journal_id': self._journal(self.company, 'general').id,
            'method': 'linear', 'method_time': 'year', 'method_number': 2, 'method_period': 'year',
        })
        asset = self.create_asset(profile_id=two_year.id, purchase_value=6000, date_start='2023-01-01', depreciate_until='2024-12-31')
        self.assertEqual(asset['state'], 'close')
        self.assertIn('reverse_last_depreciation', asset['allowed_actions'])
        line1, line2 = self.deprec_lines(asset)
        move2_id = line2['entry']['id']

        # Entry reset-to-draft refuses asset-linked depreciation move with 422 asset_linked_entry,
        # and GET /entries/<id> omits reset_to_draft.
        entry_detail = self.api('GET', f'{ENTRIES}/{move2_id}').json()
        self.assertNotIn('reset_to_draft', entry_detail['allowed_actions'])
        self.assertRefused(self.api('POST', f'{ENTRIES}/{move2_id}/reset-to-draft', json={}), 422, 'asset_linked_entry')

        # Reversing non-latest posted line (line1) is refused with 422 not_latest_posted_line.
        self.assertRefused(self.reverse_line(asset, line1['id']), 422, 'not_latest_posted_line')

        # Reversal date validation: before move date or in the future -> 422 invalid on date.
        self.assertRefused(self.reverse_line(asset, line2['id'], date='2024-12-30'), 422, 'invalid', 'date')
        tomorrow = (fields.Date.today() + timedelta(days=1)).isoformat()
        self.assertRefused(self.reverse_line(asset, line2['id'], date=tomorrow), 422, 'invalid', 'date')

        # Nonexistent line -> 404; create line -> 422 invalid_state.
        self.assertRefused(self.reverse_line(asset, 999999), 404, 'not_found')
        create_line = next(line for line in asset['lines'] if line['type'] == 'create')
        self.assertRefused(self.reverse_line(asset, create_line['id']), 422, 'invalid_state')

        # Standalone Asset Manager (NO finance.entries.post) can reverse latest open line (O2-A)!
        asset_mgr = self.user_with('as1_asset_mgr_o2', ['finance.assets.read', 'finance.assets.manage'])
        self.authenticate(asset_mgr.login, PASSWORD)
        rev2 = self.reverse_line(asset, line2['id'], date='2025-01-10', reason='Posted prematurely')
        self.assertEqual(rev2.status_code, 200, rev2.text)
        reopened = rev2.json()
        self.assertEqual(reopened['state'], 'open')
        self.assertEqual((reopened['value_depreciated'], reopened['value_residual']), (3000.0, 3000.0))
        rev_line2 = next(line for line in self.deprec_lines(reopened) if line['id'] == line2['id'])
        self.assertFalse(rev_line2['posted'])
        self.assertIsNone(rev_line2['entry'])

        # Original move2 stays posted (never deleted!) and has a posted balanced reversal move.
        orig_move2 = self.env['account.move'].browse(move2_id)
        self.assertTrue(orig_move2.exists())
        self.assertEqual(orig_move2.state, 'posted')
        reversals = orig_move2.reversal_move_ids
        self.assertEqual(len(reversals), 1)
        rev_move2_id = reversals.id
        self.assertEqual((reversals.state, reversals.date.isoformat()), ('posted', '2025-01-10'))
        self.assertEqual(
            self.events('asset_line_reversed', asset['id']).outcome,
            f'line {line2["id"]} (2024-12-31)>2025-01-10',
        )

        # Both the original posted depreciation move AND its reversal move stay protected from entry reset-to-draft!
        self.authenticate(self.manager.login, MANAGER_PASSWORD)
        for entry_id in (move2_id, rev_move2_id):
            detail = self.api('GET', f'{ENTRIES}/{entry_id}').json()
            self.assertNotIn('reset_to_draft', detail['allowed_actions'])
            self.assertRefused(self.api('POST', f'{ENTRIES}/{entry_id}/reset-to-draft', json={}), 422, 'asset_linked_entry')

        # Lock 2023-12-31 -> line1 can NO LONGER be reversed (422 period_locked) and action is blocked!
        self.company.fiscalyear_lock_date = '2023-12-31'
        locked_view = self.api('GET', f'{ASSETS}/{asset["id"]}').json()
        self.assertNotIn('reverse_last_depreciation', locked_view['allowed_actions'])
        self.assertIn({'action': 'reverse_last_depreciation', 'reason': 'period_locked'}, locked_view['blocked_actions'])
        self.assertRefused(self.reverse_line(asset, line1['id'], date='2023-12-31'), 422, 'period_locked', 'date')

        # Unlock -> reversing line1 succeeds (defaulting reversal date to move1.date) and enables reset-to-draft!
        self.company.fiscalyear_lock_date = False
        rev1 = self.reverse_line(asset, line1['id'])
        self.assertEqual(rev1.status_code, 200, rev1.text)
        self.assertEqual(rev1.json()['value_depreciated'], 0.0)
        self.assertIn('reset_to_draft', rev1.json()['allowed_actions'])
        self.assertEqual(self.reset_to_draft(asset).status_code, 200)
        # Even after reset-to-draft unlinks all draft lines, both historical sides stay guarded!
        draft_after_rev = self.api('GET', f'{ASSETS}/{asset["id"]}').json()
        self.assertNotIn('delete', draft_after_rev['allowed_actions'])
        self.assertIn({'action': 'delete', 'reason': 'has_posted_depreciation'}, draft_after_rev['blocked_actions'])
        # Deleting the draft asset is refused so historical asset_id links and entry guards stay intact forever!
        self.assertRefused(self.api('DELETE', f'{ASSETS}/{asset["id"]}'), 422, 'has_posted_depreciation')
        for entry_id in (move2_id, rev_move2_id):
            detail = self.api('GET', f'{ENTRIES}/{entry_id}').json()
            self.assertNotIn('reset_to_draft', detail['allowed_actions'])
            self.assertRefused(self.api('POST', f'{ENTRIES}/{entry_id}/reset-to-draft', json={}), 422, 'asset_linked_entry')
        # Same for a bill-linked asset with reversed depreciation history: bill reset-to-draft is also refused!
        bill_id, bill_asset = self.create_bill_asset(validate=True, amount=6000, day='2024-01-01')
        self.assertEqual(self.api('POST', f'{ASSETS}/compute-depreciation', json={'date': '2024-12-31'}).status_code, 200)
        b_posted = [line for line in self.deprec_lines(self.api('GET', f'{ASSETS}/{bill_asset["id"]}').json()) if line['posted']]
        b_orig_move_id = b_posted[-1]['entry']['id']
        self.assertEqual(self.reverse_line(bill_asset, b_posted[-1]['id']).status_code, 200)
        b_rev_move_id = self.env['account.move'].browse(b_orig_move_id).reversal_move_ids.id
        self.assertEqual(self.reset_to_draft(bill_asset).status_code, 200)
        self.assertRefused(self.api('DELETE', f'{ASSETS}/{bill_asset["id"]}'), 422, 'has_posted_depreciation')
        self.assertRefused(self.api('POST', f'{INVOICES}/{bill_id}/reset-to-draft', json={}), 422, 'has_posted_depreciation')
        for entry_id in (b_orig_move_id, b_rev_move_id):
            self.assertRefused(self.api('POST', f'{ENTRIES}/{entry_id}/reset-to-draft', json={}), 422, 'asset_linked_entry')

        # Re-validate and re-post -> both historical moves remain guarded.
        self.assertEqual(self.api('POST', f'{ASSETS}/{asset["id"]}/validate', json={}).status_code, 200)
        self.assertEqual(self.api('POST', f'{ASSETS}/compute-depreciation', json={'date': '2023-12-31'}).status_code, 200)
        for entry_id in (move2_id, rev_move2_id):
            self.assertRefused(self.api('POST', f'{ENTRIES}/{entry_id}/reset-to-draft', json={}), 422, 'asset_linked_entry')

        # Disposal move is also guarded against entry reset-to-draft.
        disp_asset = self.create_asset(purchase_value=5000, date_start='2025-01-01')
        self.assertEqual(
            self.api('POST', f'{ASSETS}/{disp_asset["id"]}/dispose', json={
                'date_remove': '2025-06-30', 'min_account_id': self.loss_account.id,
            }).status_code,
            200,
        )
        disp_detail = self.api('GET', f'{ASSETS}/{disp_asset["id"]}').json()
        remove_move_id = next(line for line in disp_detail['lines'] if line['type'] == 'remove')['entry']['id']
        self.assertRefused(self.api('POST', f'{ENTRIES}/{remove_move_id}/reset-to-draft', json={}), 422, 'asset_linked_entry')

    # --- 7. Register == GL end-to-end invariant --------------------------------------------------------

    def test_register_equals_gl_across_correction_completion_and_early_disposal(self):
        # Measure baseline GL balances for 106002, 106007, 400064 before creating our two assets.
        base_106002 = self.gl_balance('106002')
        base_106007 = self.gl_balance('106007')
        base_400064 = self.gl_balance('400064')

        # Asset 1 (bill-acquired 12,000 on 2022-01-01, 5 yrs linear = 2,400/yr).
        _b1, a1 = self.create_bill_asset(validate=True, amount=12000, day='2022-01-01')
        # Asset 2 (bill-acquired 10,000 on 2022-01-01, 5 yrs linear = 2,000/yr).
        _b2, a2 = self.create_bill_asset(validate=True, amount=10000, day='2022-01-01')
        self.assertAlmostEqual(self.gl_balance('106002') - base_106002, 22000.0, places=2)

        # Checkpoint 1: post 2 years (2022, 2023) -> a1: 4,800; a2: 4,000; total depr = 8,800.
        self.assertEqual(self.api('POST', f'{ASSETS}/compute-depreciation', json={'date': '2023-12-31'}).status_code, 200)
        self.assertAlmostEqual(self.gl_balance('106007') - base_106007, -8800.0, places=2)
        self.assertAlmostEqual(self.gl_balance('400064') - base_400064, 8800.0, places=2)

        # Checkpoint 2: prospectively correct both assets.
        # a1: salvage=1,200, method_number=4 (2022..2025) -> base 10,800, remaining 6,000 over 2024..2025 = 3,000/yr.
        self.assertEqual(self.correct(a1, salvage_value=1200, method_number=4, reason='Revised life & salvage').status_code, 200)
        # a2: salvage=1,000, method_number=5 -> base 9,000, remaining 5,000 over 2024..2026.
        self.assertEqual(self.correct(a2, salvage_value=1000, reason='Revised salvage').status_code, 200)

        # Checkpoint 3: post through 2025-12-31 -> a1 completes (close, total depr 10,800);
        # a2 posts 2024 & 2025 (1666.67 + 1666.67 = 3333.34 -> total depr 7333.34).
        self.assertEqual(self.api('POST', f'{ASSETS}/compute-depreciation', json={'date': '2025-12-31'}).status_code, 200)
        a1_after = self.api('GET', f'{ASSETS}/{a1["id"]}').json()
        a2_after = self.api('GET', f'{ASSETS}/{a2["id"]}').json()
        self.assertEqual(a1_after['state'], 'close')
        total_reg_depr = round(a1_after['value_depreciated'] + a2_after['value_depreciated'], 2)
        self.assertAlmostEqual(self.gl_balance('106007') - base_106007, -total_reg_depr, places=2)
        self.assertAlmostEqual(self.gl_balance('400064') - base_400064, total_reg_depr, places=2)

        # Checkpoint 4: dispose a2 early on 2026-06-30 for 2,000 proceeds to bank account (101001).
        base_gain = self.gl_balance('710901')
        base_loss = self.gl_balance('580901')
        disp = self.api('POST', f'{ASSETS}/{a2["id"]}/dispose', json={
            'date_remove': '2026-06-30',
            'sale_value': 2000,
            'sale_account_id': self.account('101001').id,
            'plus_account_id': self.gain_account.id,
            'min_account_id': self.loss_account.id,
        })
        self.assertEqual(disp.status_code, 200, disp.text)
        a2_disp = disp.json()
        a2_total_depr = round(sum(
            line['amount'] for line in self.deprec_lines(a2_disp) if line['posted']
        ), 2)
        a2_carrying = round(a2_disp['purchase_value'] - a2_total_depr, 2)
        expected_result = round(2000.0 - a2_carrying, 2)
        # 106007 holds only a1's accumulated depreciation (10,800); a2's accumulated depreciation cleared to 0.
        self.assertAlmostEqual(self.gl_balance('106007') - base_106007, -a1_after['value_depreciated'], places=2)
        # 106002 holds ONLY a1's gross cost (12,000); a2's full 10,000 (incl. 1,000 salvage) cleared to 0!
        self.assertAlmostEqual(self.gl_balance('106002') - base_106002, a1_after['purchase_value'], places=2)
        # Gain/loss reflects sale_value - actual carrying_value (purchase_value - accumulated_depreciation).
        net_gl_result = round((base_gain - self.gl_balance('710901')) - (self.gl_balance('580901') - base_loss), 2)
        self.assertAlmostEqual(net_gl_result, expected_result, places=2)

    def test_disposal_with_salvage_clears_gross_cost_for_sale_scrap_and_closed_asset(self):
        base_106002 = self.gl_balance('106002')
        base_106007 = self.gl_balance('106007')

        # 1. Sale of an open asset with salvage where sale_value is between value_residual and carrying_value (a LOSS!).
        # purchase=10,000, salvage=2,000 -> base=8,000 (1,600/yr); post 2022 & 2023 -> depr=3,200, residual=4,800, carrying=6,800.
        _b1, a_sale = self.create_bill_asset(validate=True, amount=10000, day='2022-01-01')
        self.assertEqual(self.correct(a_sale, salvage_value=2000, reason='Salvage 2k').status_code, 200)
        self.assertEqual(self.api('POST', f'{ASSETS}/compute-depreciation', json={'date': '2023-12-31'}).status_code, 200)
        # Dispose on 2024-01-01 for 5,500 (> residual ~4,795.62, but < carrying ~6,795.62 -> MUST book a LOSS!).
        sold = self.api('POST', f'{ASSETS}/{a_sale["id"]}/dispose', json={
            'date_remove': '2024-01-01', 'sale_value': 5500, 'sale_account_id': self.account('101001').id,
            'plus_account_id': self.gain_account.id, 'min_account_id': self.loss_account.id,
        })
        self.assertEqual(sold.status_code, 200, sold.text)
        self.assertAlmostEqual(self.gl_balance('106002') - base_106002, 0.0, places=2)
        self.assertAlmostEqual(self.gl_balance('106007') - base_106007, 0.0, places=2)
        sale_move = self.env['account.asset'].browse(a_sale['id']).depreciation_line_ids.filtered(lambda row: row.type == 'remove').move_id
        sale_balances = {row.account_id.with_company(self.company).code: round(row.balance, 2) for row in sale_move.line_ids}
        self.assertEqual(sale_balances['106002'], -10000.0)
        self.assertIn('580901', sale_balances)
        self.assertNotIn('710901', sale_balances)
        self.assertGreater(sale_balances['580901'], 1000.0)

        # 2. Scrap (sale_value=0) of an open asset with salvage -> clears full 10,000, loss == carrying_value.
        _b2, a_scrap = self.create_bill_asset(validate=True, amount=10000, day='2022-01-01')
        self.assertEqual(self.correct(a_scrap, salvage_value=1500, reason='Salvage 1.5k').status_code, 200)
        self.assertEqual(self.api('POST', f'{ASSETS}/compute-depreciation', json={'date': '2023-12-31'}).status_code, 200)
        scrapped = self.api('POST', f'{ASSETS}/{a_scrap["id"]}/dispose', json={
            'date_remove': '2024-01-01', 'min_account_id': self.loss_account.id,
        })
        self.assertEqual(scrapped.status_code, 200, scrapped.text)
        self.assertAlmostEqual(self.gl_balance('106002') - base_106002, 0.0, places=2)
        self.assertAlmostEqual(self.gl_balance('106007') - base_106007, 0.0, places=2)

        # 3. Fully depreciated (close) asset with non-zero salvage (purchase=6,000, salvage=1,000, depr=5,000, carrying=1,000):
        #    scrap -> DR 106007 5,000, DR loss 1,000, CR 106002 6,000!
        _b3, a_closed = self.create_bill_asset(validate=True, amount=6000, day='2022-01-01')
        self.assertEqual(self.correct(a_closed, salvage_value=1000, method_number=2, reason='2y life').status_code, 200)
        self.assertEqual(self.api('POST', f'{ASSETS}/compute-depreciation', json={'date': '2023-12-31'}).status_code, 200)
        closed_detail = self.api('GET', f'{ASSETS}/{a_closed["id"]}').json()
        self.assertEqual((closed_detail['state'], closed_detail['value_residual']), ('close', 0.0))
        disp_closed = self.api('POST', f'{ASSETS}/{a_closed["id"]}/dispose', json={
            'date_remove': '2024-02-01', 'min_account_id': self.loss_account.id,
        })
        self.assertEqual(disp_closed.status_code, 200, disp_closed.text)
        closed_move = self.env['account.asset'].browse(a_closed['id']).depreciation_line_ids.filtered(lambda row: row.type == 'remove').move_id
        closed_balances = {row.account_id.with_company(self.company).code: round(row.balance, 2) for row in closed_move.line_ids}
        self.assertEqual(closed_balances, {'106007': 5000.0, '580901': 1000.0, '106002': -6000.0})
        self.assertAlmostEqual(self.gl_balance('106002') - base_106002, 0.0, places=2)
        self.assertAlmostEqual(self.gl_balance('106007') - base_106007, 0.0, places=2)

        # 4. Fully depreciated (close) asset with non-zero salvage sold AT carrying value (1,000) -> zero gain/loss line!
        _b4, a_even = self.create_bill_asset(validate=True, amount=6000, day='2022-01-01')
        self.assertEqual(self.correct(a_even, salvage_value=1000, method_number=2, reason='2y life').status_code, 200)
        self.assertEqual(self.api('POST', f'{ASSETS}/compute-depreciation', json={'date': '2023-12-31'}).status_code, 200)
        disp_even = self.api('POST', f'{ASSETS}/{a_even["id"]}/dispose', json={
            'date_remove': '2024-02-01', 'sale_value': 1000, 'sale_account_id': self.account('101001').id,
            'plus_account_id': self.gain_account.id, 'min_account_id': self.loss_account.id,
        })
        self.assertEqual(disp_even.status_code, 200, disp_even.text)
        even_move = self.env['account.asset'].browse(a_even['id']).depreciation_line_ids.filtered(lambda row: row.type == 'remove').move_id
        even_balances = {row.account_id.with_company(self.company).code: round(row.balance, 2) for row in even_move.line_ids}
        self.assertEqual(even_balances, {'106007': 5000.0, '101001': 1000.0, '106002': -6000.0})
        self.assertAlmostEqual(self.gl_balance('106002') - base_106002, 0.0, places=2)
        self.assertAlmostEqual(self.gl_balance('106007') - base_106007, 0.0, places=2)

        # 5. Profile sharing the SAME account for both account_asset_id and account_depreciation_id with non-zero salvage:
        #    disposal adjusts ONLY the gross-cost credit line (never the accumulated-depreciation debit line), stays balanced,
        #    clears net balance to 0, and books exact gain/loss.
        shared_acc = self.env['account.account'].with_company(self.company).create({
            'code': '106999', 'name': 'Shared Asset & Depr Account', 'account_type': 'asset_fixed',
            'company_ids': [Command.set(self.company.ids)],
        })
        shared_profile = self.env['account.asset.profile'].with_company(self.company).create({
            'name': 'Shared account 2y', 'company_id': self.company.id,
            'account_asset_id': shared_acc.id, 'account_depreciation_id': shared_acc.id,
            'account_expense_depreciation_id': self.account('400064').id,
            'journal_id': self._journal(self.company, 'general').id,
            'method': 'linear', 'method_time': 'year', 'method_number': 2, 'method_period': 'year',
        })
        shared_bill = self.api('POST', INVOICES, json={
            'move_type': 'in_invoice', 'partner_id': self.vendor.id,
            'invoice_date': '2022-01-01', 'invoice_date_due': '2022-01-01',
            'lines': [{
                'name': 'Shared-account machine', 'account_id': shared_acc.id,
                'quantity': 1, 'price_unit': 10000, 'asset_profile_id': shared_profile.id,
            }],
        })
        self.assertEqual(shared_bill.status_code, 201, shared_bill.text)
        posted_shared = self.api('POST', f'{INVOICES}/{shared_bill.json()["id"]}/post', json={})
        self.assertEqual(posted_shared.status_code, 200, posted_shared.text)
        shared_asset_id = posted_shared.json()['lines'][0]['asset']['id']
        self.assertEqual(self.api('POST', f'{ASSETS}/{shared_asset_id}/validate', json={}).status_code, 200)
        self.assertEqual(
            self.correct({'id': shared_asset_id}, salvage_value=1000, reason='Shared account salvage').status_code, 200,
        )
        # Depreciate 2022 & 2023 (4,500 + 4,500 = 9,000; carrying = 1,000, state = close).
        self.assertEqual(self.api('POST', f'{ASSETS}/compute-depreciation', json={'date': '2023-12-31'}).status_code, 200)
        self.assertAlmostEqual(self.gl_balance('106999'), 1000.0, places=2)
        # Sell for 1,400 -> gain = 400; net on 106999 clears to 0.00!
        disp_shared = self.api('POST', f'{ASSETS}/{shared_asset_id}/dispose', json={
            'date_remove': '2024-02-01', 'sale_value': 1400, 'sale_account_id': self.account('101001').id,
            'plus_account_id': self.gain_account.id, 'min_account_id': self.loss_account.id,
        })
        self.assertEqual(disp_shared.status_code, 200, disp_shared.text)
        shared_move = self.env['account.asset'].browse(shared_asset_id).depreciation_line_ids.filtered(
            lambda row: row.type == 'remove',
        ).move_id
        self.assertEqual(shared_move.state, 'posted')
        self.assertAlmostEqual(sum(shared_move.line_ids.mapped('balance')), 0.0, places=2)
        shared_acc_lines = shared_move.line_ids.filtered(lambda row: row.account_id == shared_acc)
        self.assertEqual(sorted((round(row.debit, 2), round(row.credit, 2)) for row in shared_acc_lines), [(0.0, 10000.0), (9000.0, 0.0)])
        gain_line = shared_move.line_ids.filtered(lambda row: row.account_id == self.gain_account)
        self.assertEqual((round(gain_line.debit, 2), round(gain_line.credit, 2)), (0.0, 400.0))
        self.assertAlmostEqual(self.gl_balance('106999'), 0.0, places=2)

    def test_batch_compute_values_isolates_multiple_assets(self):
        # Two assets with different values, salvage values, and dates computed together in one _compute_values batch.
        a1 = self.create_asset(purchase_value=12000, date_start='2023-01-01')
        a2 = self.create_asset(purchase_value=10000, date_start='2024-01-01')
        # Post through 2024-12-31: a1 posts 2023+2024 (4,800), a2 posts 2024 (2,000).
        self.assertEqual(self.api('POST', f'{ASSETS}/compute-depreciation', json={'date': '2024-12-31'}).status_code, 200)
        # a1: base 10,800, posted 4,800 -> remaining 6,000 = 2,000/yr x 3; a2: base 8,800, posted 2,000 -> remaining 6,800 = 1,700/yr x 4.
        self.assertEqual(self.correct(a1, salvage_value=1200, reason='A1 salvage').status_code, 200)
        self.assertEqual(self.correct(a2, salvage_value=1200, reason='A2 salvage').status_code, 200)
        rec1 = self.env['account.asset'].browse(a1['id'])
        rec2 = self.env['account.asset'].browse(a2['id'])
        batch = (rec1.depreciation_line_ids | rec2.depreciation_line_ids).filtered(
            lambda row: row.type == 'depreciate' and not row.move_check,
        )
        batch._compute_values()
        l1 = rec1.depreciation_line_ids.filtered(lambda row: row.type == 'depreciate' and not row.move_check).sorted('line_date')
        l2 = rec2.depreciation_line_ids.filtered(lambda row: row.type == 'depreciate' and not row.move_check).sorted('line_date')
        self.assertEqual(
            [(round(row.depreciated_value, 2), round(row.remaining_value, 2)) for row in l1],
            [(4800.0, 4000.0), (6800.0, 2000.0), (8800.0, 0.0)],
        )
        self.assertEqual(
            [(round(row.depreciated_value, 2), round(row.remaining_value, 2)) for row in l2],
            [(2000.0, 5100.0), (3700.0, 3400.0), (5400.0, 1700.0), (7100.0, 0.0)],
        )

    def test_small_remaining_balance_never_produces_negative_lines(self):
        settings = self.env['liwan.finance.settings']._liwan_ensure(self.company)
        # 1. Linear in both carry_forward and refuse modes: 12,000 / 5y, 2,400 posted, salvage=9,599.98 -> remaining 0.02 over 4 periods.
        for mode in ('carry_forward', 'refuse'):
            with self.subTest(mode=mode):
                settings.locked_depreciation = mode
                asset = self.create_asset(purchase_value=12000, date_start='2023-01-01', depreciate_until='2023-12-31')
                res = self.correct(asset, salvage_value=9599.98, reason=f'Tiny remaining ({mode})')
                self.assertEqual(res.status_code, 200, res.text)
                lines = self.deprec_lines(res.json())
                unposted = [line for line in lines if not line['posted']]
                self.assertTrue(all(line['amount'] >= 0.0 for line in unposted), unposted)
                self.assertAlmostEqual(sum(line['amount'] for line in unposted), 0.02, places=2)
                self.assertAlmostEqual(lines[-1]['remaining_value'], 0.0, places=2)

        # 2. Prorata + days_calc weighted schedule with tiny remaining 0.02 over 4 periods.
        days_profile = self.env['account.asset.profile'].with_company(self.company).create({
            'name': 'Days weighted 5y', 'company_id': self.company.id,
            'account_asset_id': self.account('106002').id,
            'account_depreciation_id': self.account('106007').id,
            'account_expense_depreciation_id': self.account('400064').id,
            'journal_id': self._journal(self.company, 'general').id,
            'method': 'linear', 'method_time': 'year', 'method_number': 5, 'method_period': 'year',
            'prorata': True, 'days_calc': True,
        })
        prorata_asset = self.create_asset(
            profile_id=days_profile.id, purchase_value=10000, date_start='2023-07-01', depreciate_until='2023-12-31',
        )
        already = prorata_asset['value_depreciated']
        tiny_salvage = round(10000.0 - already - 0.02, 2)
        res_days = self.correct(prorata_asset, salvage_value=tiny_salvage, reason='Tiny remaining days_calc')
        self.assertEqual(res_days.status_code, 200, res_days.text)
        days_lines = self.deprec_lines(res_days.json())
        days_unposted = [line for line in days_lines if not line['posted']]
        self.assertTrue(all(line['amount'] >= 0.0 for line in days_unposted), days_unposted)
        self.assertAlmostEqual(sum(line['amount'] for line in days_unposted), 0.02, places=2)
        self.assertAlmostEqual(days_lines[-1]['remaining_value'], 0.0, places=2)

        # 3. Degressive with tiny remaining 0.02 over 4 FYs.
        degr_asset = self.create_asset(purchase_value=12000, date_start='2023-01-01', depreciate_until='2023-12-31')
        res_degr = self.correct(
            degr_asset, salvage_value=9599.98, method='degressive', method_progress_factor=0.4,
            reason='Tiny remaining degressive',
        )
        self.assertEqual(res_degr.status_code, 200, res_degr.text)
        degr_lines = self.deprec_lines(res_degr.json())
        degr_unposted = [line for line in degr_lines if not line['posted']]
        self.assertTrue(all(line['amount'] >= 0.0 for line in degr_unposted), degr_unposted)
        self.assertAlmostEqual(sum(line['amount'] for line in degr_unposted), 0.02, places=2)
        self.assertAlmostEqual(degr_lines[-1]['remaining_value'], 0.0, places=2)

    def test_bill_linked_asset_shortened_to_one_remaining_period_has_unique_dates(self):
        settings = self.env['liwan.finance.settings']._liwan_ensure(self.company)
        for mode in ('carry_forward', 'refuse'):
            with self.subTest(mode=mode):
                settings.locked_depreciation = mode
                _bill_id, asset = self.create_bill_asset(validate=True, amount=12000, day='2022-01-01')
                self.assertEqual(
                    self.api('POST', f'{ASSETS}/compute-depreciation', json={'date': '2023-12-31'}).status_code, 200,
                )
                # Shorten 5y -> 3y (2 posted + 1 remaining): len(move_check_lines) == 3 == total_table_lines in OCA!
                shortened = self.correct(asset, method_number=3, reason=f'Shorten bill asset ({mode})')
                self.assertEqual(shortened.status_code, 200, shortened.text)
                lines = self.deprec_lines(shortened.json())
                dates = [line['date'] for line in lines]
                self.assertEqual(dates, ['2022-12-31', '2023-12-31', '2024-12-31'])
                self.assertEqual(len(dates), len(set(dates)))
                self.assertEqual([line['amount'] for line in lines], [2400.0, 2400.0, 7200.0])
                self.assertEqual((lines[-1]['depreciated_value'], lines[-1]['remaining_value']), (4800.0, 0.0))
                # Posting the remaining period succeeds cleanly and closes the asset!
                self.assertEqual(
                    self.api('POST', f'{ASSETS}/compute-depreciation', json={'date': '2024-12-31'}).status_code, 200,
                )
                closed = self.api('GET', f'{ASSETS}/{asset["id"]}').json()
                self.assertEqual((closed['state'], closed['value_depreciated'], closed['value_residual']), ('close', 12000.0, 0.0))

    # --- 8. Branch & multi-company isolation (env.company != asset.company_id) -------------------------

    def test_branch_asset_uses_branch_settings_locks_analytic_and_capabilities_from_parent_session(self):
        branch = self.env['res.company'].create({'name': 'AS1 Branch', 'parent_id': self.company.id})
        self.manager.company_ids = [Command.link(branch.id)]
        self.env['liwan.access.assignment']._liwan_access_create({
            'user_id': self.manager.id,
            'role_id': self.env.ref('liwan_finance.role_finance_manager').id,
            'company_id': branch.id,
        })
        self.authenticate(self.manager.login, MANAGER_PASSWORD)

        def b_acc(code, kind):
            return self.env['account.account'].with_company(branch).create({
                'name': f'Branch {code}', 'code': code, 'account_type': kind, 'company_ids': [Command.set(branch.ids)],
            })

        b_journal = self.env['account.journal'].with_company(branch).create({
            'name': 'Branch asset journal', 'code': 'BAS1', 'type': 'general',
        })
        b_profile = self.env['account.asset.profile'].with_company(branch).create({
            'name': 'Branch 5y linear', 'company_id': branch.id, 'journal_id': b_journal.id,
            'account_asset_id': b_acc('981001', 'asset_fixed').id,
            'account_depreciation_id': b_acc('981002', 'asset_fixed').id,
            'account_expense_depreciation_id': b_acc('981003', 'expense_depreciation').id,
            'method': 'linear', 'method_time': 'year', 'method_number': 5, 'method_period': 'year',
        })
        b_center = self.env['account.analytic.account'].create({
            'name': 'Branch CC', 'code': 'BCC', 'plan_id': self.plan.id, 'company_id': branch.id,
        })
        b_asset = self.env['account.asset'].with_company(branch).create({
            'name': 'Branch generator', 'profile_id': b_profile.id, 'purchase_value': 10000, 'date_start': '2023-01-01',
        })
        b_asset.validate()
        b_dict = {'id': b_asset.id}

        parent_settings = self.env['liwan.finance.settings']._liwan_ensure(self.company)
        branch_settings = self.env['liwan.finance.settings']._liwan_ensure(branch)

        # Parent session (working company == self.company != branch):
        # Parent assets=True, Branch assets=False -> 403 module_disabled.
        parent_settings.module_assets = True
        branch_settings.module_assets = False
        self.assertRefused(self.correct(b_dict, name='Blocked'), 403, 'module_disabled')
        self.assertRefused(self.reset_to_draft(b_dict), 403, 'module_disabled')

        # Parent assets=False, Branch assets=True -> 200!
        parent_settings.module_assets = False
        branch_settings.module_assets = True
        ok = self.correct(b_dict, name='Branch generator v2')
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(ok.json()['name'], 'Branch generator v2')
        # Audit event belongs to branch company!
        self.assertEqual(len(self.events('asset_corrected', b_asset.id, company=branch)), 1)
        self.assertEqual(len(self.events('asset_corrected', b_asset.id, company=self.company)), 0)

        # Parent analytic=True, Branch analytic=False -> 403 module_disabled; reversed -> 200 with branch analytic!
        parent_settings.module_analytic = True
        branch_settings.module_analytic = False
        self.assertRefused(
            self.correct(b_dict, analytic_distribution={str(b_center.id): 100}),
            403, 'module_disabled',
        )
        parent_settings.module_analytic = False
        branch_settings.module_analytic = True
        an_ok = self.correct(b_dict, analytic_distribution={str(b_center.id): 100})
        self.assertEqual(an_ok.status_code, 200, an_ok.text)
        # Unrelated foreign company's analytic account is refused on branch asset.
        self.assertRefused(
            self.correct(b_dict, analytic_distribution={str(self.foreign_center.id): 100}),
            422, 'invalid', 'analytic_distribution',
        )

        # Parent locked_depreciation='carry_forward', Branch locked_depreciation='refuse' + branch lock -> 422 period_locked!
        parent_settings.locked_depreciation = 'carry_forward'
        branch_settings.locked_depreciation = 'refuse'
        branch.fiscalyear_lock_date = '2023-12-31'
        self.assertRefused(
            self.correct(b_dict, salvage_value=1000, reason='Branch refuse lock'),
            422, 'period_locked', 'date_start',
        )

        # Foreign-company asset -> 404 not_found on all three routes.
        foreign = self.env['account.asset'].with_company(self.other_company).create({
            'name': 'Foreign asset', 'profile_id': self.other_profile.id, 'purchase_value': 5000, 'date_start': '2024-01-01',
        })
        foreign.validate()
        self.assertRefused(self.correct({'id': foreign.id}, name='X'), 404, 'not_found')
        self.assertRefused(self.reset_to_draft({'id': foreign.id}), 404, 'not_found')
        self.assertRefused(self.reverse_line({'id': foreign.id}, 1), 404, 'not_found')

        # Parent-only manager with only assets.read on branch cannot write branch asset (capability scope hides it -> 404).
        parent_mgr = self.user_with('as1_parent_mgr_only', ['finance.assets.read', 'finance.assets.manage'])
        parent_mgr.company_ids = [Command.link(branch.id)]
        branch_reader_role = self.env['liwan.access.role'].with_company(branch)._liwan_access_create({
            'key': 'as1_branch_assets_reader',
            'name_ar': 'قارئ أصول الفرع',
            'permission_ids': [Command.set(self.env['liwan.access.permission'].search([
                ('key', '=', 'finance.assets.read'),
            ]).ids)],
        })
        self.env['liwan.access.assignment']._liwan_access_create({
            'user_id': parent_mgr.id, 'role_id': branch_reader_role.id, 'company_id': branch.id,
        })
        self.authenticate(parent_mgr.login, PASSWORD)
        self.assertEqual(self.api('GET', f'{ASSETS}/{b_asset.id}').status_code, 200)
        self.assertRefused(self.correct(b_dict, name='Unauthorized branch write'), 404, 'not_found')
        self.assertRefused(self.reset_to_draft(b_dict), 404, 'not_found')
        self.assertRefused(self.reverse_line(b_dict, 1), 404, 'not_found')
        b_asset.invalidate_recordset()
        self.assertEqual(b_asset.name, 'Branch generator v2')

    # --- 9. Reader refusal & zero audit on failure -----------------------------------------------------

    def test_reader_cannot_correct_reset_or_reverse_and_failures_write_no_audit(self):
        asset = self.create_asset(depreciate_until='2023-12-31')
        line_id = next(line for line in self.deprec_lines(asset) if line['posted'])['id']
        reader = self.user_with('as1_reader_only', ['finance.assets.read'])
        self.authenticate(reader.login, PASSWORD)

        before = self.env['liwan.finance.audit.event'].search_count([('company_id', '=', self.company.id)])
        self.assertRefused(self.correct(asset, name='Nope'), 403, 'forbidden')
        self.assertRefused(self.reset_to_draft(asset), 403, 'forbidden')
        self.assertRefused(self.reverse_line(asset, line_id), 403, 'forbidden')
        self.assertEqual(
            self.env['liwan.finance.audit.event'].search_count([('company_id', '=', self.company.id)]),
            before,
        )
