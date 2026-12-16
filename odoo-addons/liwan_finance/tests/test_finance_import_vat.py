# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .write_common import INVOICES, PARTNERS, LiwanFinanceWriteCase
from odoo.addons.liwan_finance.models.fiscal_position import (
    SA_FPOS_GCC,
    SA_FPOS_KSA,
    SA_TAX_EXPORT_GOODS_0,
    SA_TAX_IMPORT_BASE,
    SA_TAX_IMPORT_VAT,
    SA_TAX_PURCHASE_15,
    SA_TAX_PURCHASE_EXEMPT,
    SA_TAX_RCP_15,
    SA_TAX_SALES_15,
    resolve_template_record,
)

FPOS = '/api/v1/finance/fiscal-positions'
PREVIEW = f'{INVOICES}/tax-preview'
VAT_RETURN = '/api/v1/finance/reports/vat-return'
SETTINGS = '/api/v1/finance/settings'
PERIOD = 'date_from=2026-10-01&date_to=2026-10-31'


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceImportVat(LiwanFinanceWriteCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.sa = cls.env.ref('base.sa')
        cls.gb = cls.env.ref('base.uk')
        cls.ksa = resolve_template_record(cls.env, cls.company, SA_FPOS_KSA)
        cls.gcc = resolve_template_record(cls.env, cls.company, SA_FPOS_GCC)
        cls.sa_sales_15 = resolve_template_record(cls.env, cls.company, SA_TAX_SALES_15)
        cls.sa_export_0 = resolve_template_record(cls.env, cls.company, SA_TAX_EXPORT_GOODS_0)
        cls.sa_purchase_15 = resolve_template_record(cls.env, cls.company, SA_TAX_PURCHASE_15)
        cls.sa_rcp_15 = resolve_template_record(cls.env, cls.company, SA_TAX_RCP_15)
        cls.sa_import_base = resolve_template_record(cls.env, cls.company, SA_TAX_IMPORT_BASE)
        cls.sa_import_vat = resolve_template_record(cls.env, cls.company, SA_TAX_IMPORT_VAT)
        cls.sa_exempt_purchase = resolve_template_record(cls.env, cls.company, SA_TAX_PURCHASE_EXEMPT)

        cls.foreign_vendor = cls.env['res.partner'].create({
            'name': 'London Tech Ltd', 'country_id': cls.gb.id, 'supplier_rank': 1, 'liwan_party': True,
        })
        cls.saudi_customs = cls.env['res.partner'].create({
            'name': 'ZATCA Customs', 'country_id': cls.sa.id, 'supplier_rank': 1, 'liwan_party': True,
        })
        cls.foreign_customer = cls.env['res.partner'].create({
            'name': 'UK Buyer Ltd', 'country_id': cls.gb.id, 'customer_rank': 1, 'liwan_party': True,
        })

    def _box(self, report, code):
        return next(box for box in report['boxes'] if box['code'] == code)

    def _vat_items(self, code, column, period=PERIOD):
        res = self.api('GET', f'{VAT_RETURN}/items?code={code}&column={column}&{period}&limit=200')
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()['items']

    def _ledger_amount(self, code, column, date_from='2026-10-01', date_to='2026-10-31'):
        expression = self.env['liwan.finance.vat.return']._liwan_lines().filtered(
            lambda line: line.code == code,
        ).expression_ids.filtered(lambda item: item.label == column and item.engine == 'tax_tags')
        items = self.env['account.move.line'].search([
            ('company_id', '=', self.company.id), ('parent_state', '=', 'posted'),
            ('date', '>=', date_from), ('date', '<=', date_to),
            ('tax_tag_ids', 'in', expression._get_matching_tags().ids),
        ])
        sign = -1 if expression.formula.startswith('-') else 1
        return self.company.currency_id.round(sum(items.mapped('balance')) * sign)

    def _assert_reason(self, response, reason, field=None):
        self.assertEqual(response.status_code, 422, response.text)
        body = response.json()
        self.assertEqual(body['code'], 'invalid')
        self.assertEqual(body.get('details', {}).get('reason'), reason, body)
        if field is not None:
            self.assertEqual(body.get('field'), field, body)

    def test_imported_goods_customs_pair_vat_return_and_credit_notes(self):
        # 1. Preview non-persisting: goods bill SAR 1000.
        before_moves = self.env['account.move'].search_count([])
        preview = self.api('POST', PREVIEW, json={
            'move_type': 'in_invoice', 'partner_id': self.foreign_vendor.id, 'invoice_date': '2026-10-18',
            'lines': [{'price_unit': 1000, 'quantity': 1, 'purchase_nature': 'goods'}],
        })
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(self.env['account.move'].search_count([]), before_moves)
        pbody = preview.json()
        self.assertEqual(pbody['fiscal_position']['id'], self.gcc.id)
        self.assertEqual(pbody['currency'], 'SAR')
        self.assertEqual(pbody['lines'][0]['taxes'], [{'id': self.sa_import_base.id, 'name': self.sa_import_base.name}])
        self.assertEqual((pbody['lines'][0]['untaxed'], pbody['lines'][0]['tax'], pbody['lines'][0]['total']), (1000.0, 0.0, 1000.0))

        # 2. Save draft (must NOT contaminate VAT return) then post goods bill.
        goods_bill = self.create_invoice({
            'move_type': 'in_invoice', 'partner_id': self.foreign_vendor.id, 'invoice_date': '2026-10-18',
            'lines': [{'name': 'Imported Machinery', 'quantity': 1, 'price_unit': 1000, 'purchase_nature': 'goods'}],
        })
        self.assertEqual(goods_bill['fiscal_position']['id'], self.gcc.id)
        self.assertEqual(goods_bill['lines'][0]['purchase_nature'], 'goods')
        self.assertEqual(goods_bill['lines'][0]['taxes'][0]['id'], self.sa_import_base.id)
        draft_report = self.api('GET', f'{VAT_RETURN}?{PERIOD}').json()
        self.assertEqual((self._box(draft_report, 'sa_8')['base'], self._box(draft_report, 'sa_8')['tax']), (0.0, 0.0))

        posted_goods = self.post_invoice(goods_bill['id'])
        self.assertEqual((posted_goods['amount_untaxed'], posted_goods['amount_tax'], posted_goods['amount_total']), (1000.0, 0.0, 1000.0))

        # 3. Separate customs VAT evidence bill (collector is domestic Saudi Customs!), 150 SAR VAT paid.
        customs_preview = self.api('POST', PREVIEW, json={
            'move_type': 'in_invoice', 'partner_id': self.saudi_customs.id, 'invoice_date': '2026-10-19',
            'lines': [{'price_unit': 150, 'quantity': 1, 'purchase_nature': 'customs_vat'}],
        })
        self.assertEqual(customs_preview.status_code, 200, customs_preview.text)
        cp = customs_preview.json()['lines'][0]
        self.assertEqual(cp['taxes'], [{'id': self.sa_import_vat.id, 'name': self.sa_import_vat.name}])
        self.assertEqual((cp['untaxed'], cp['tax'], cp['total']), (0.0, 150.0, 150.0))

        customs_bill = self.posted_invoice({
            'move_type': 'in_invoice', 'partner_id': self.saudi_customs.id, 'invoice_date': '2026-10-19',
            'ref': f'Customs for {posted_goods["name"]}',
            'lines': [{'name': 'Customs VAT declaration', 'quantity': 1, 'price_unit': 150, 'purchase_nature': 'customs_vat'}],
        })
        self.assertEqual((customs_bill['amount_untaxed'], customs_bill['amount_tax'], customs_bill['amount_total']), (0.0, 150.0, 150.0))
        customs_move = self.env['account.move'].with_company(self.company).browse(customs_bill['id'])
        vat_aml = customs_move.line_ids.filtered(lambda line: line.account_id.code == '101060')
        self.assertEqual(len(vat_aml), 1)
        self.assertEqual(vat_aml.balance, 150.0)

        # 4. Assert VAT return sa_8 == +1000 base, +150 tax, distinct posted AML sum == box == ledger, no sa_7 bleed.
        report = self.api('GET', f'{VAT_RETURN}?{PERIOD}').json()
        self.assertEqual((self._box(report, 'sa_8')['base'], self._box(report, 'sa_8')['tax']), (1000.0, 150.0))
        self.assertEqual((self._box(report, 'sa_7')['base'], self._box(report, 'sa_7')['tax']), (0.0, 0.0))
        self.assertEqual(self._box(report, 'sa_12')['tax'], 150.0)
        # Fixture has 1000 SAR sale (+150 output VAT) minus 150 input customs VAT => net 0.
        self.assertEqual(self._box(report, 'sa_13')['tax'], 0.0)
        for col, expected in (('base', 1000.0), ('tax', 150.0)):
            items = self._vat_items('sa_8', col)
            self.assertEqual(len({row['id'] for row in items}), len(items))
            self.assertAlmostEqual(sum(row['amount'] for row in items), expected, places=2)
            self.assertAlmostEqual(self._ledger_amount('sa_8', col), expected, places=2)

        # 5. Credit note reverses signs and copies purchase_nature.
        cn_res = self.api('POST', f'{INVOICES}/{posted_goods["id"]}/credit-note', json={'date': '2026-10-20'})
        self.assertEqual(cn_res.status_code, 201, cn_res.text)
        cn = cn_res.json()
        self.assertEqual(cn['lines'][0]['purchase_nature'], 'goods')
        self.post_invoice(cn['id'])
        report_after = self.api('GET', f'{VAT_RETURN}?{PERIOD}').json()
        self.assertEqual(self._box(report_after, 'sa_8')['base'], 0.0)

    def test_imported_service_reverse_charge_both_legs_and_refund(self):
        # Preview + post imported service SAR 1000 -> sa_rcp_tax_15.
        preview = self.api('POST', PREVIEW, json={
            'move_type': 'in_invoice', 'partner_id': self.foreign_vendor.id, 'invoice_date': '2026-10-18',
            'lines': [{'price_unit': 1000, 'quantity': 1, 'purchase_nature': 'service'}],
        })
        self.assertEqual(preview.status_code, 200, preview.text)
        pline = preview.json()['lines'][0]
        self.assertEqual(pline['taxes'], [{'id': self.sa_rcp_15.id, 'name': self.sa_rcp_15.name}])
        self.assertEqual((pline['untaxed'], pline['tax'], pline['total']), (1000.0, 0.0, 1000.0))

        bill = self.posted_invoice({
            'move_type': 'in_invoice', 'partner_id': self.foreign_vendor.id, 'invoice_date': '2026-10-18',
            'lines': [{'name': 'Cloud SaaS', 'quantity': 1, 'price_unit': 1000, 'purchase_nature': 'service'}],
        })
        self.assertEqual((bill['amount_untaxed'], bill['amount_tax'], bill['amount_total']), (1000.0, 0.0, 1000.0))
        move = self.env['account.move'].with_company(self.company).browse(bill['id'])
        # Verify BOTH posted RCM legs on ledger: debit 104043 (+150) and credit 201017 (-150), payable 1000.
        leg_input = move.line_ids.filtered(lambda line: line.account_id.code == '104043')
        leg_output = move.line_ids.filtered(lambda line: line.account_id.code == '201017')
        payable = move.line_ids.filtered(lambda line: line.account_id.account_type == 'liability_payable')
        self.assertEqual((leg_input.debit, leg_input.credit), (150.0, 0.0))
        self.assertEqual((leg_output.debit, leg_output.credit), (0.0, 150.0))
        self.assertEqual(payable.credit, 1000.0)

        # VAT return sa_9: base +1000, tax nets 0 WITH BOTH LEGS present in drilldown!
        report = self.api('GET', f'{VAT_RETURN}?{PERIOD}').json()
        self.assertEqual((self._box(report, 'sa_9')['base'], self._box(report, 'sa_9')['tax']), (1000.0, 0.0))
        self.assertEqual((self._box(report, 'sa_7')['base'], self._box(report, 'sa_7')['tax']), (0.0, 0.0))
        tax_items = self._vat_items('sa_9', 'tax')
        self.assertEqual(len(tax_items), 2)
        self.assertEqual(len({row['id'] for row in tax_items}), 2)
        self.assertEqual(sorted(row['amount'] for row in tax_items), [-150.0, 150.0])
        self.assertEqual(sum(row['amount'] for row in tax_items), 0.0)
        self.assertEqual(self._ledger_amount('sa_9', 'tax'), 0.0)
        self.assertEqual(self._ledger_amount('sa_9', 'base'), 1000.0)

        # Refund reverses both legs and base.
        cn_res = self.api('POST', f'{INVOICES}/{bill["id"]}/credit-note', json={'date': '2026-10-21'})
        self.assertEqual(cn_res.status_code, 201, cn_res.text)
        cn = self.post_invoice(cn_res.json()['id'])
        cn_move = self.env['account.move'].with_company(self.company).browse(cn['id'])
        self.assertEqual(cn_move.line_ids.filtered(lambda line: line.account_id.code == '104043').credit, 150.0)
        self.assertEqual(cn_move.line_ids.filtered(lambda line: line.account_id.code == '201017').debit, 150.0)
        report_after = self.api('GET', f'{VAT_RETURN}?{PERIOD}').json()
        self.assertEqual((self._box(report_after, 'sa_9')['base'], self._box(report_after, 'sa_9')['tax']), (0.0, 0.0))

    def test_mixed_bill_fx_cross_period_and_exempt_category(self):
        # Mixed goods + service on one foreign bill in USD (1 USD = 3.75 SAR -> 0.2666667 USD/SAR).
        usd = self.env.ref('base.USD')
        usd.active = True
        self.env['res.currency.rate'].with_company(self.company).create({
            'currency_id': usd.id, 'company_id': self.company.id, 'name': '2026-10-01', 'inverse_company_rate': 3.75,
        })
        mixed = self.posted_invoice({
            'move_type': 'in_invoice', 'partner_id': self.foreign_vendor.id, 'invoice_date': '2026-10-18',
            'currency': 'USD',
            'lines': [
                {'name': 'Hardware', 'quantity': 1, 'price_unit': 200, 'purchase_nature': 'goods'},
                {'name': 'Consulting', 'quantity': 1, 'price_unit': 100, 'purchase_nature': 'service'},
            ],
        })
        self.assertEqual(mixed['currency'], 'USD')
        # Customs voucher in November does not contaminate October.
        self.posted_invoice({
            'move_type': 'in_invoice', 'partner_id': self.saudi_customs.id, 'invoice_date': '2026-11-02',
            'lines': [{'name': 'Nov Customs VAT', 'quantity': 1, 'price_unit': 112.5, 'purchase_nature': 'customs_vat'}],
        })
        oct_report = self.api('GET', f'{VAT_RETURN}?{PERIOD}').json()
        nov_report = self.api('GET', f'{VAT_RETURN}?date_from=2026-11-01&date_to=2026-11-30').json()
        self.assertEqual((self._box(oct_report, 'sa_8')['base'], self._box(oct_report, 'sa_8')['tax']), (750.0, 0.0))
        self.assertEqual((self._box(oct_report, 'sa_9')['base'], self._box(oct_report, 'sa_9')['tax']), (375.0, 0.0))
        self.assertEqual((self._box(nov_report, 'sa_8')['base'], self._box(nov_report, 'sa_8')['tax']), (0.0, 112.5))

        # Lawful explicit stock exempt purchase tax is preserved on foreign bill.
        exempt = self.posted_invoice({
            'move_type': 'in_invoice', 'partner_id': self.foreign_vendor.id, 'invoice_date': '2026-10-22',
            'lines': [{'name': 'Exempt financial service', 'quantity': 1, 'price_unit': 500, 'tax_ids': [self.sa_exempt_purchase.id]}],
        })
        self.assertEqual(exempt['lines'][0]['taxes'][0]['id'], self.sa_exempt_purchase.id)

    def test_import_validation_manual_fpos_cannot_disable_and_export_sales_mapping(self):
        # Missing purchase_nature on cross-border bill -> purchase_nature_required.
        self._assert_reason(
            self.api('POST', INVOICES, json={
                'move_type': 'in_invoice', 'partner_id': self.foreign_vendor.id, 'invoice_date': '2026-10-18',
                'lines': [{'name': 'Unknown import', 'quantity': 1, 'price_unit': 1000}],
            }),
            'purchase_nature_required', 'lines[0].purchase_nature',
        )
        # Empty tax_ids or domestic 15% on cross-border goods/service -> import_tax_mismatch.
        for bad_taxes in ([], [self.sa_purchase_15.id], [self.sa_import_base.id, self.sa_import_vat.id]):
            self._assert_reason(
                self.api('POST', INVOICES, json={
                    'move_type': 'in_invoice', 'partner_id': self.foreign_vendor.id, 'invoice_date': '2026-10-18',
                    'lines': [{'name': 'Goods', 'quantity': 1, 'price_unit': 1000, 'purchase_nature': 'goods', 'tax_ids': bad_taxes}],
                }),
                'import_tax_mismatch', 'lines[0].tax_ids',
            )
        # Missing vendor country on import candidate -> import_tax_mismatch on partner_id.
        no_country = self.env['res.partner'].create({'name': 'No Country Vendor', 'supplier_rank': 1, 'liwan_party': True})
        self._assert_reason(
            self.api('POST', INVOICES, json={
                'move_type': 'in_invoice', 'partner_id': no_country.id, 'invoice_date': '2026-10-18',
                'lines': [{'name': 'Imported', 'quantity': 1, 'price_unit': 500, 'purchase_nature': 'goods'}],
            }),
            'import_tax_mismatch', 'partner_id',
        )
        # Manual fiscal position on foreign vendor CANNOT turn off statutory import treatment.
        manual_fp = self.api('POST', FPOS, json={'name': 'Manual Override', 'mappings': []}).json()
        self.assertEqual(
            self.api('PATCH', f'{PARTNERS}/{self.foreign_vendor.id}', json={'fiscal_position_id': manual_fp['id']}).status_code,
            200,
        )
        self._assert_reason(
            self.api('POST', INVOICES, json={
                'move_type': 'in_invoice', 'partner_id': self.foreign_vendor.id, 'invoice_date': '2026-10-18',
                'lines': [{'name': 'Still cross-border', 'quantity': 1, 'price_unit': 500, 'tax_ids': [self.sa_purchase_15.id]}],
            }),
            'purchase_nature_required', 'lines[0].purchase_nature',
        )
        self.assertEqual(
            self.api('PATCH', f'{PARTNERS}/{self.foreign_vendor.id}', json={'fiscal_position_id': None}).status_code,
            200,
        )
        # purchase_nature rejected on sale invoice.
        self._assert_reason(
            self.api('POST', INVOICES, json={
                'move_type': 'out_invoice', 'partner_id': self.foreign_customer.id, 'invoice_date': '2026-10-18',
                'lines': [{'name': 'Sale', 'quantity': 1, 'price_unit': 500, 'purchase_nature': 'goods'}],
            }),
            'import_tax_mismatch', 'lines[0].purchase_nature',
        )
        # Export sales mapping applies map_tax once and round-trips destination without mapping twice.
        export_inv = self.create_invoice({
            'move_type': 'out_invoice', 'partner_id': self.foreign_customer.id, 'invoice_date': '2026-10-18',
            'lines': [{'name': 'Export item', 'quantity': 1, 'price_unit': 1000, 'tax_ids': [self.sa_sales_15.id]}],
        })
        self.assertEqual(export_inv['lines'][0]['taxes'][0]['id'], self.sa_export_0.id)
        roundtrip = self.api('PATCH', f'{INVOICES}/{export_inv["id"]}', json={
            'lines': [{'name': 'Export item', 'quantity': 1, 'price_unit': 1000, 'tax_ids': [self.sa_export_0.id]}],
        })
        self.assertEqual(roundtrip.status_code, 200, roundtrip.text)
        self.assertEqual(roundtrip.json()['lines'][0]['taxes'][0]['id'], self.sa_export_0.id)
        # Empty manual fiscal position stripping scoped tax is refused.
        self.assertEqual(
            self.api('PATCH', f'{PARTNERS}/{self.foreign_customer.id}', json={'fiscal_position_id': manual_fp['id']}).status_code,
            200,
        )
        self._assert_reason(
            self.api('POST', INVOICES, json={
                'move_type': 'out_invoice', 'partner_id': self.foreign_customer.id, 'invoice_date': '2026-10-18',
                'lines': [{'name': 'Stripped', 'quantity': 1, 'price_unit': 1000, 'tax_ids': [self.sa_sales_15.id]}],
            }),
            'invalid_tax_mapping', 'lines[0].tax_ids',
        )
        self.assertEqual(
            self.api('PATCH', f'{PARTNERS}/{self.foreign_customer.id}', json={'fiscal_position_id': None}).status_code,
            200,
        )

    def test_partner_only_patch_stale_draft_approval_stale_and_lock_has_tax(self):
        # Partner-only PATCH from domestic vendor to foreign vendor requires reviewed line resubmission.
        dom_bill = self.create_invoice({
            'move_type': 'in_invoice', 'partner_id': self.saudi_customs.id, 'invoice_date': '2026-10-18',
            'lines': [{'name': 'Local goods', 'quantity': 1, 'price_unit': 1000, 'tax_ids': [self.sa_purchase_15.id]}],
        })
        self._assert_reason(
            self.api('PATCH', f'{INVOICES}/{dom_bill["id"]}', json={'partner_id': self.foreign_vendor.id}),
            'purchase_nature_required', 'lines[0].purchase_nature',
        )
        # Existing line remained untouched.
        reloaded = self.api('GET', f'{INVOICES}/{dom_bill["id"]}').json()
        self.assertEqual(reloaded['partner']['id'], self.saudi_customs.id)
        self.assertEqual(reloaded['lines'][0]['taxes'][0]['id'], self.sa_purchase_15.id)

        # Stale draft + A1 approval becomes stale when partner fiscal position changes after submission.
        settings = self.api('GET', SETTINGS).json()
        rev = settings['revision']
        enabled = self.api('PATCH', SETTINGS, json={'revision': rev, 'modules': {'approvals': True}})
        self.assertEqual(enabled.status_code, 200, enabled.text)
        default_proc = self.api('POST', '/api/v1/finance/approval-processes/vendor_bill/default', json={
            'revision': enabled.json()['revision'],
        })
        self.assertIn(default_proc.status_code, (200, 201), default_proc.text)
        pol = self.api('PATCH', SETTINGS, json={
            'revision': self.api('GET', SETTINGS).json()['revision'],
            'policy': {'vendor_bill': {'approval': 'always'}},
        })
        self.assertEqual(pol.status_code, 200, pol.text)

        svc_draft = self.create_invoice({
            'move_type': 'in_invoice', 'partner_id': self.foreign_vendor.id, 'invoice_date': '2026-10-18',
            'lines': [{'name': 'Hosted API', 'quantity': 1, 'price_unit': 1000, 'purchase_nature': 'service'}],
        })
        self.user_with('import_bill_reviewer', ['finance.approvals.review', 'finance.invoices.read'])
        sub = self.api('POST', f'{INVOICES}/{svc_draft["id"]}/approval/submit', json={
            'document_revision': svc_draft['approval']['document_revision'],
        })
        self.assertEqual(sub.status_code, 201, sub.text)

        # Change partner override -> draft fiscal_position is stale, blocked_actions mirrors fiscal_position_changed,
        # and approval can be withdrawn!
        alt_fp = self.api('POST', FPOS, json={'name': 'Alt FP', 'mappings': []}).json()
        self.assertEqual(
            self.api('PATCH', f'{PARTNERS}/{self.foreign_vendor.id}', json={'fiscal_position_id': alt_fp['id']}).status_code,
            200,
        )
        stale_detail = self.api('GET', f'{INVOICES}/{svc_draft["id"]}').json()
        self.assertIn({'action': 'post', 'reason': 'fiscal_position_changed'}, stale_detail['blocked_actions'])
        self._assert_reason(self.api('POST', f'{INVOICES}/{svc_draft["id"]}/post', json={}), 'fiscal_position_changed')

        # Withdraw stale approval succeeds.
        wd = self.api('POST', f'{INVOICES}/{svc_draft["id"]}/approval/withdraw', json={
            'request_id': stale_detail['approval']['request_id'],
            'revision': stale_detail['approval']['revision'],
            'reason': 'Fiscal position changed',
        })
        self.assertEqual(wd.status_code, 200, wd.text)
        self.assertEqual(
            self.api('PATCH', f'{PARTNERS}/{self.foreign_vendor.id}', json={'fiscal_position_id': None}).status_code,
            200,
        )

        # Lock date has_tax uses effective auto-filled import tax even when tax_ids omitted!
        self.force_lock('2026-10-31', field='tax_lock_date')
        self.api('PATCH', SETTINGS, json={
            'revision': self.api('GET', SETTINGS).json()['revision'],
            'locked_bill_date': 'refuse',
        })
        locked = self.api('POST', INVOICES, json={
            'move_type': 'in_invoice', 'partner_id': self.foreign_vendor.id, 'invoice_date': '2026-10-18',
            'lines': [{'name': 'Locked import', 'quantity': 1, 'price_unit': 500, 'purchase_nature': 'service'}],
        })
        self.assertRefused(locked, 422, 'period_locked', 'invoice_date')
