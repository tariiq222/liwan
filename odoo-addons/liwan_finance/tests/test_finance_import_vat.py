# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .common import MANAGER_LOGIN, MANAGER_PASSWORD
from .write_common import INVOICES, PARTNERS, PASSWORD, LiwanFinanceWriteCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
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
    is_wht_tax,
    resolve_template_record,
)
from odoo.addons.liwan_finance.models.posting_gate import PostingRefused
from odoo.addons.liwan_finance.models.purchase_tax import (
    TaxResolutionError,
    _default_line_taxes,
    resolve_line_taxes,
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
        self.assertEqual(pbody['lines'][0]['taxes'], [{'id': self.sa_import_base.id, 'name': self.sa_import_base.name, 'withholding': None}])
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
        self.assertEqual(cp['taxes'], [{'id': self.sa_import_vat.id, 'name': self.sa_import_vat.name, 'withholding': None}])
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
        base_items = self._vat_items('sa_8', 'base')
        tax_items = self._vat_items('sa_8', 'tax')
        self.assertEqual(
            [(row['entry']['id'], row['entry_type'], row['amount']) for row in base_items],
            [(posted_goods['id'], 'in_invoice', 1000.0)],
        )
        self.assertEqual(
            [(row['entry']['id'], row['account']['code'], row['balance'], row['amount']) for row in tax_items],
            [(customs_bill['id'], '101060', 150.0, 150.0)],
        )
        self.assertEqual((self._box(report, 'sa_9')['base'], self._box(report, 'sa_9')['tax']), (0.0, 0.0))
        self.assertEqual(self._vat_items('sa_9', 'base'), [])
        self.assertEqual(self._vat_items('sa_9', 'tax'), [])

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
        self.assertEqual(pline['taxes'], [{'id': self.sa_rcp_15.id, 'name': self.sa_rcp_15.name, 'withholding': None}])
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
        self.assertEqual((self._box(report, 'sa_8')['base'], self._box(report, 'sa_8')['tax']), (0.0, 0.0))
        self.assertEqual((self._box(report, 'sa_12')['tax'], self._box(report, 'sa_13')['tax']), (0.0, 150.0))
        tax_items = self._vat_items('sa_9', 'tax')
        self.assertEqual(len(tax_items), 2)
        self.assertEqual(len({row['id'] for row in tax_items}), 2)
        # Paginated drilldown across pages collects the same two distinct posted AML ids and nets to zero.
        page0 = self.api('GET', f'{VAT_RETURN}/items?code=sa_9&column=tax&{PERIOD}&limit=1&offset=0').json()
        page1 = self.api('GET', f'{VAT_RETURN}/items?code=sa_9&column=tax&{PERIOD}&limit=1&offset=1').json()
        self.assertEqual((page0['total'], page1['total'], len(page0['items']), len(page1['items'])), (2, 2, 1, 1))
        paged_items = page0['items'] + page1['items']
        self.assertEqual({row['id'] for row in paged_items}, {row['id'] for row in tax_items})
        self.assertEqual(sum(row['amount'] for row in paged_items), 0.0)
        by_account = {row['account']['code']: row for row in tax_items}
        self.assertEqual(set(by_account), {'104043', '201017'})
        self.assertEqual((by_account['104043']['balance'], by_account['104043']['amount']), (150.0, 150.0))
        self.assertEqual((by_account['201017']['balance'], by_account['201017']['amount']), (-150.0, -150.0))
        self.assertEqual({row['entry']['id'] for row in tax_items}, {bill['id']})
        self.assertTrue({row['id'] for row in tax_items} <= set(move.line_ids.ids))
        self.assertEqual(sum(row['amount'] for row in tax_items), 0.0)
        self.assertEqual(self._ledger_amount('sa_9', 'tax'), 0.0)
        self.assertEqual(self._ledger_amount('sa_9', 'base'), 1000.0)
        base_items = self._vat_items('sa_9', 'base')
        self.assertEqual([(row['entry']['id'], row['amount']) for row in base_items], [(bill['id'], 1000.0)])

        # Refund reverses both legs and base.
        cn_res = self.api('POST', f'{INVOICES}/{bill["id"]}/credit-note', json={'date': '2026-10-21'})
        self.assertEqual(cn_res.status_code, 201, cn_res.text)
        cn = self.post_invoice(cn_res.json()['id'])
        cn_move = self.env['account.move'].with_company(self.company).browse(cn['id'])
        self.assertEqual(cn_move.line_ids.filtered(lambda line: line.account_id.code == '104043').credit, 150.0)
        self.assertEqual(cn_move.line_ids.filtered(lambda line: line.account_id.code == '201017').debit, 150.0)
        report_after = self.api('GET', f'{VAT_RETURN}?{PERIOD}').json()
        self.assertEqual((self._box(report_after, 'sa_9')['base'], self._box(report_after, 'sa_9')['tax']), (0.0, 0.0))
        self.assertEqual((self._box(report_after, 'sa_12')['tax'], self._box(report_after, 'sa_13')['tax']), (0.0, 150.0))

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
        self._assert_reason(
            self.api('POST', INVOICES, json={
                'move_type': 'in_invoice', 'partner_id': no_country.id, 'invoice_date': '2026-10-18',
                'lines': [{'name': 'Customs', 'quantity': 1, 'price_unit': 150, 'purchase_nature': 'customs_vat'}],
            }),
            'import_tax_mismatch', 'partner_id',
        )
        # An arbitrary zero-rated tax is not a lawful exempt/zero category for a cross-border purchase.
        account = self.env['account.account'].with_company(self.company).search([
            ('company_ids', 'in', self.company.ids), ('account_type', '=', 'liability_current'),
        ], limit=1)
        arbitrary_zero = self.env['account.tax'].with_company(self.company).create({
            'name': 'Arbitrary Zero Purchase', 'company_id': self.company.id, 'type_tax_use': 'purchase',
            'amount_type': 'percent', 'amount': 0.0,
        })
        arbitrary_zero.invoice_repartition_line_ids.filtered(lambda line: line.repartition_type == 'tax').account_id = account
        arbitrary_zero.refund_repartition_line_ids.filtered(lambda line: line.repartition_type == 'tax').account_id = account
        self._assert_reason(
            self.api('POST', INVOICES, json={
                'move_type': 'in_invoice', 'partner_id': self.foreign_vendor.id, 'invoice_date': '2026-10-18',
                'lines': [{
                    'name': 'Arbitrary zero', 'quantity': 1, 'price_unit': 1000,
                    'purchase_nature': 'goods', 'tax_ids': [arbitrary_zero.id],
                }],
            }),
            'import_tax_mismatch', 'lines[0].tax_ids',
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

    def test_product_backed_lines_resolve_product_kind_and_reject_conflicts(self):
        service_product = self.env['product.product'].create({
            'name': 'Hosted API', 'type': 'service',
            'supplier_taxes_id': [Command.set([self.sa_purchase_15.id])],
        })
        goods_product = self.env['product.product'].create({'name': 'Imported Pump', 'type': 'consu'})
        service_taxes, service_nature = resolve_line_taxes(
            self.env, self.company, 'in_invoice', self.foreign_vendor, self.gcc,
            product=service_product.product_tmpl_id,
        )
        self.assertEqual((set(service_taxes.ids), service_nature), ({self.sa_rcp_15.id}, 'service'))
        goods_taxes, goods_nature = resolve_line_taxes(
            self.env, self.company, 'in_invoice', self.foreign_vendor, self.gcc,
            product=goods_product.product_tmpl_id,
        )
        self.assertEqual((set(goods_taxes.ids), goods_nature), ({self.sa_import_base.id}, 'goods'))
        with self.assertRaises(TaxResolutionError) as caught:
            resolve_line_taxes(
                self.env, self.company, 'in_invoice', self.foreign_vendor, self.gcc,
                product=service_product.product_tmpl_id, purchase_nature='goods',
            )
        self.assertEqual(
            (caught.exception.reason, caught.exception.field),
            ('import_tax_mismatch', 'lines[0].purchase_nature'),
        )

        def product_bill(tax, nature=None):
            line = {
                'product_id': service_product.id, 'quantity': 1, 'price_unit': 1000,
                'tax_ids': [Command.set(tax.ids)],
            }
            if nature:
                line['liwan_purchase_nature'] = nature
            return self.env['account.move'].with_company(self.company).create({
                'move_type': 'in_invoice', 'partner_id': self.foreign_vendor.id, 'invoice_date': '2026-10-18',
                'invoice_line_ids': [Command.create(line)],
            })

        valid = product_bill(self.sa_rcp_15)
        valid.action_post()
        self.assertEqual((valid.state, valid.amount_total), ('posted', 1000.0))
        self.assertFalse(valid.invoice_line_ids.liwan_purchase_nature)
        wrong_tax = product_bill(self.sa_purchase_15 | self.sa_rcp_15)
        with self.assertRaises(PostingRefused) as caught:
            wrong_tax.action_post()
        self.assertEqual((caught.exception.code, caught.exception.details['reason']), ('invalid', 'import_tax_mismatch'))
        conflict = product_bill(self.sa_import_base, nature='goods')
        with self.assertRaises(PostingRefused) as caught:
            conflict.action_post()
        self.assertEqual((caught.exception.code, caught.exception.details['reason']), ('invalid', 'import_tax_mismatch'))
        self.assertEqual(caught.exception.field, 'lines[0].purchase_nature')

    def test_missing_or_misconfigured_required_taxes_and_archived_line_tax(self):
        def preview(partner, nature):
            return self.api('POST', PREVIEW, json={
                'move_type': 'in_invoice', 'partner_id': partner.id, 'invoice_date': '2026-10-18',
                'lines': [{'price_unit': 1000, 'quantity': 1, 'purchase_nature': nature}],
            })

        self.sa_import_base.active = False
        try:
            self._assert_reason(preview(self.foreign_vendor, 'goods'), 'tax_setup_missing', 'lines[0].tax_ids')
        finally:
            self.sa_import_base.active = True
        self.sa_rcp_15.active = False
        try:
            self._assert_reason(preview(self.foreign_vendor, 'service'), 'tax_setup_missing', 'lines[0].tax_ids')
        finally:
            self.sa_rcp_15.active = True
        self.sa_rcp_15.tax_scope = 'consu'
        try:
            self._assert_reason(preview(self.foreign_vendor, 'service'), 'tax_setup_missing', 'lines[0].tax_ids')
        finally:
            self.sa_rcp_15.tax_scope = 'service'
        self.sa_import_vat.price_include_override = 'tax_excluded'
        try:
            self._assert_reason(preview(self.saudi_customs, 'customs_vat'), 'tax_setup_missing', 'lines[0].tax_ids')
        finally:
            self.sa_import_vat.price_include_override = 'tax_included'

        # A draft whose explicit tax was archived after it was saved cannot post.
        draft = self.create_invoice({
            'move_type': 'in_invoice', 'partner_id': self.saudi_customs.id, 'invoice_date': '2026-10-18',
            'lines': [{'name': 'Local service', 'quantity': 1, 'price_unit': 100, 'tax_ids': [self.sa_purchase_15.id]}],
        })
        self.sa_purchase_15.active = False
        try:
            self._assert_reason(
                self.api('POST', f'{INVOICES}/{draft["id"]}/post', json={}),
                'tax_setup_missing', 'lines[0].tax_ids',
            )
        finally:
            self.sa_purchase_15.active = True

    def test_refund_keeps_historical_treatment_after_position_change(self):
        bill = self.posted_invoice({
            'move_type': 'in_invoice', 'partner_id': self.foreign_vendor.id, 'invoice_date': '2026-10-18',
            'lines': [{'name': 'Imported Machinery', 'quantity': 1, 'price_unit': 1000, 'purchase_nature': 'goods'}],
        })
        self.assertEqual(bill['lines'][0]['taxes'][0]['id'], self.sa_import_base.id)
        override = self.api('POST', FPOS, json={'name': 'Post-Posting Override', 'mappings': []}).json()
        self.assertEqual(
            self.api('PATCH', f'{PARTNERS}/{self.foreign_vendor.id}', json={'fiscal_position_id': override['id']}).status_code,
            200,
        )
        note_res = self.api('POST', f'{INVOICES}/{bill["id"]}/credit-note', json={'date': '2026-10-20'})
        self.assertEqual(note_res.status_code, 201, note_res.text)
        note = note_res.json()
        self.assertEqual(note['lines'][0]['purchase_nature'], 'goods')
        self.assertEqual(note['lines'][0]['taxes'][0]['id'], self.sa_import_base.id)
        self.assertEqual(self.post_invoice(note['id'])['state'], 'posted')
        report = self.api('GET', f'{VAT_RETURN}?{PERIOD}').json()
        self.assertEqual((self._box(report, 'sa_8')['base'], self._box(report, 'sa_8')['tax']), (0.0, 0.0))
        self.assertEqual(
            self.api('PATCH', f'{PARTNERS}/{self.foreign_vendor.id}', json={'fiscal_position_id': None}).status_code,
            200,
        )

    def test_tax_preview_scoping_auth_validation_and_draft(self):
        goods = {
            'move_type': 'in_invoice', 'partner_id': self.foreign_vendor.id, 'invoice_date': '2026-10-18',
            'lines': [{'price_unit': 1000, 'quantity': 1, 'purchase_nature': 'goods'}],
        }
        self.user_with('preview_reader', ['finance.invoices.read'])
        self.authenticate('preview_reader', PASSWORD)
        self.assertEqual(self.api('POST', PREVIEW, json=goods).status_code, 403)
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        for body, field in (
            ({**goods, 'extra': True}, 'extra'),
            ({**goods, 'lines': []}, 'lines'),
            ({**goods, 'lines': [{'price_unit': 1000, 'purchase_nature': 'mixed'}]}, 'lines[0].purchase_nature'),
            ({**goods, 'lines': [{'quantity': 1}]}, 'lines[0].price_unit'),
            ({**goods, 'move_type': 'entry'}, 'move_type'),
        ):
            with self.subTest(field=field):
                self.assertRefused(self.api('POST', PREVIEW, json=body), 422, 'invalid', field)
        before = self.env['account.move'].search_count([('company_id', '=', self.company.id)])
        draft = self.create_invoice({
            'move_type': 'in_invoice', 'partner_id': self.foreign_vendor.id, 'invoice_date': '2026-10-18',
            'lines': [{'name': 'Draft service', 'quantity': 1, 'price_unit': 1000, 'purchase_nature': 'service'}],
        })
        previewed = self.api('POST', PREVIEW, json={
            'invoice_id': draft['id'], 'move_type': 'in_invoice', 'partner_id': self.foreign_vendor.id,
            'invoice_date': '2026-10-18', 'lines': [{'price_unit': 500, 'quantity': 1, 'purchase_nature': 'service'}],
        })
        self.assertEqual(previewed.status_code, 200, previewed.text)
        self.assertEqual(previewed.json()['lines'][0]['taxes'][0]['id'], self.sa_rcp_15.id)
        self.assertEqual(self.env['account.move'].search_count([('company_id', '=', self.company.id)]), before + 1)
        unchanged = self.api('GET', f'{INVOICES}/{draft["id"]}').json()
        self.assertEqual(
            (unchanged['lines'][0]['price_unit'], unchanged['lines'][0]['purchase_nature']), (1000.0, 'service'),
        )
        self.assertRefused(
            self.api('POST', PREVIEW, json={**goods, 'invoice_id': draft['id'], 'move_type': 'out_invoice'}),
            422, 'invalid', 'move_type',
        )
        hidden = self.api('POST', PREVIEW, json={**goods, 'invoice_id': self.other_invoice.id})
        self.assertEqual((hidden.status_code, hidden.json()['code']), (404, 'not_found'))
        export = self.api('POST', PREVIEW, json={
            'move_type': 'out_invoice', 'partner_id': self.foreign_customer.id, 'invoice_date': '2026-10-18',
            'lines': [{'price_unit': 1000, 'quantity': 1, 'tax_ids': [self.sa_sales_15.id]}],
        })
        self.assertEqual(export.status_code, 200, export.text)
        self.assertEqual(export.json()['fiscal_position']['id'], self.gcc.id)
        self.assertEqual(export.json()['lines'][0]['taxes'][0]['id'], self.sa_export_0.id)

    def test_orthogonal_withholding_tax_is_preserved_by_the_resolver(self):
        wht = resolve_template_record(self.env, self.company, 'sa_withholding_tax_5_rental')
        self.assertTrue(wht, 'the Saudi withholding tax template is installed')
        self.assertTrue(is_wht_tax(wht))
        taxes, nature = resolve_line_taxes(
            self.env, self.company, 'in_invoice', self.foreign_vendor, self.gcc,
            explicit_taxes=self.sa_rcp_15 | wht, purchase_nature='service',
        )
        self.assertEqual((set(taxes.ids), nature), ({self.sa_rcp_15.id, wht.id}, 'service'))

    def test_non_saas_mode_keeps_import_vat_and_preview_working(self):
        set_probe_feature(self, key='finance.enabled', enabled=True)
        self.env['ir.config_parameter'].sudo().set_param('liwan.hosting_mode', 'non_saas')
        preview = self.api('POST', PREVIEW, json={
            'move_type': 'in_invoice', 'partner_id': self.foreign_vendor.id, 'invoice_date': '2026-10-18',
            'lines': [{'price_unit': 1000, 'quantity': 1, 'purchase_nature': 'service'}],
        })
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json()['lines'][0]['taxes'][0]['id'], self.sa_rcp_15.id)
        bill = self.posted_invoice({
            'move_type': 'in_invoice', 'partner_id': self.foreign_vendor.id, 'invoice_date': '2026-10-18',
            'lines': [{'name': 'Cross-border SaaS', 'quantity': 1, 'price_unit': 1000, 'purchase_nature': 'service'}],
        })
        self.assertEqual(bill['lines'][0]['taxes'][0]['id'], self.sa_rcp_15.id)

    def test_purchase_nature_is_locked_on_posted_lines_and_vendor_only(self):
        draft = self.create_invoice({
            'move_type': 'in_invoice', 'partner_id': self.saudi_customs.id, 'invoice_date': '2026-10-18',
            'lines': [{
                'name': 'Local goods', 'quantity': 1, 'price_unit': 1000,
                'tax_ids': [self.sa_purchase_15.id], 'purchase_nature': 'goods',
            }],
        })
        bill = self.env['account.move'].with_company(self.company).browse(draft['id'])
        line = bill.invoice_line_ids
        line.write({'liwan_purchase_nature': 'service'})
        self.assertEqual(line.liwan_purchase_nature, 'service')
        line.write({'liwan_purchase_nature': 'goods'})
        self.post_invoice(draft['id'])
        with self.assertRaises(UserError):
            line.write({'liwan_purchase_nature': 'service'})
        self.assertEqual(line.liwan_purchase_nature, 'goods')

        sale_draft = self.create_invoice({
            'move_type': 'out_invoice', 'partner_id': self.partner.id, 'invoice_date': '2026-10-18',
            'lines': [{'name': 'Sale', 'quantity': 1, 'price_unit': 100, 'tax_ids': [self.sa_sales_15.id]}],
        })
        sale_line = self.env['account.move'].with_company(self.company).browse(sale_draft['id']).invoice_line_ids
        with self.assertRaises(ValidationError):
            sale_line.write({'liwan_purchase_nature': 'goods'})

    def _new_purchase_tax(self, name):
        account = self.env['account.account'].with_company(self.company).search([
            ('company_ids', 'in', self.company.ids), ('account_type', '=', 'liability_current'),
        ], limit=1)
        tax = self.env['account.tax'].with_company(self.company).create({
            'name': name, 'company_id': self.company.id, 'type_tax_use': 'purchase',
            'amount_type': 'percent', 'amount': 0.0,
        })
        tax.invoice_repartition_line_ids.filtered(lambda line: line.repartition_type == 'tax').account_id = account
        tax.refund_repartition_line_ids.filtered(lambda line: line.repartition_type == 'tax').account_id = account
        return tax

    def _require_vendor_bill_approval(self):
        settings = self.api('GET', SETTINGS).json()
        enabled = self.api('PATCH', SETTINGS, json={'revision': settings['revision'], 'modules': {'approvals': True}})
        self.assertEqual(enabled.status_code, 200, enabled.text)
        default_proc = self.api('POST', '/api/v1/finance/approval-processes/vendor_bill/default', json={
            'revision': enabled.json()['revision'],
        })
        self.assertIn(default_proc.status_code, (200, 201), default_proc.text)
        policy = self.api('PATCH', SETTINGS, json={
            'revision': self.api('GET', SETTINGS).json()['revision'],
            'policy': {'vendor_bill': {'approval': 'always'}},
        })
        self.assertEqual(policy.status_code, 200, policy.text)

    def test_mapping_change_invalidates_pending_approval_and_resubmission_works(self):
        self._require_vendor_bill_approval()
        dst1 = self._new_purchase_tax('Approval Dest One 0%')
        dst2 = self._new_purchase_tax('Approval Dest Two 0%')
        position = self.api('POST', FPOS, json={
            'name': 'Approval Mapping',
            'mappings': [{'source_tax_id': self.sa_purchase_15.id, 'destination_tax_id': dst1.id}],
        }).json()
        self.assertEqual(
            self.api('PATCH', f'{PARTNERS}/{self.saudi_customs.id}', json={'fiscal_position_id': position['id']}).status_code,
            200,
        )
        draft = self.create_invoice({
            'move_type': 'in_invoice', 'partner_id': self.saudi_customs.id, 'invoice_date': '2026-10-18',
            'lines': [{'name': 'Mapped local service', 'quantity': 1, 'price_unit': 1000, 'tax_ids': [self.sa_purchase_15.id]}],
        })
        self.assertEqual(draft['fiscal_position']['id'], position['id'])
        self.assertEqual(draft['lines'][0]['taxes'], [{'id': dst1.id, 'name': dst1.name, 'withholding': None}])
        self.user_with('mapping_reviewer', ['finance.invoices.read', 'finance.approvals.review'])
        submitted = self.api('POST', f'{INVOICES}/{draft["id"]}/approval/submit', json={
            'document_revision': draft['approval']['document_revision'],
        })
        self.assertEqual(submitted.status_code, 201, submitted.text)
        approval = submitted.json()['approval']
        decision = {key: approval[key] for key in ('request_id', 'revision')}
        changed = self.api('PATCH', f'{FPOS}/{position["id"]}', json={
            'revision': position['revision'],
            'mappings': [{'source_tax_id': self.sa_purchase_15.id, 'destination_tax_id': dst2.id}],
        })
        self.assertEqual(changed.status_code, 200, changed.text)

        # The mapping revision is part of the approval digest: the pending approval goes stale, cannot be approved,
        # and can be withdrawn and resubmitted; the new mapping applies to new documents only.
        self.authenticate('mapping_reviewer', PASSWORD)
        reviewer_detail = self.api('GET', f'{INVOICES}/{draft["id"]}').json()
        self.assertIn({'action': 'approve', 'reason': 'approval_stale'}, reviewer_detail['approval']['blocked_actions'])
        stale = self.api('POST', f'{INVOICES}/{draft["id"]}/approval/approve', json=decision)
        self.assertEqual((stale.status_code, stale.json()['code']), (422, 'approval_stale'))
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        released = self.api('POST', f'{INVOICES}/{draft["id"]}/approval/withdraw', json={
            **decision, 'reason': 'Fiscal position mapping changed',
        })
        self.assertEqual(released.status_code, 200, released.text)
        fresh = self.api('GET', f'{INVOICES}/{draft["id"]}').json()
        resubmitted = self.api('POST', f'{INVOICES}/{draft["id"]}/approval/submit', json={
            'document_revision': fresh['approval']['document_revision'],
        })
        self.assertEqual(resubmitted.status_code, 201, resubmitted.text)
        second = resubmitted.json()['approval']
        self.authenticate('mapping_reviewer', PASSWORD)
        approved = self.api('POST', f'{INVOICES}/{draft["id"]}/approval/approve', json={
            'request_id': second['request_id'], 'revision': second['revision'],
        })
        self.assertEqual(approved.status_code, 200, approved.text)
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        posted = self.post_invoice(draft['id'])
        self.assertEqual(posted['lines'][0]['taxes'], [{'id': dst1.id, 'name': dst1.name, 'withholding': None}])
        new_draft = self.create_invoice({
            'move_type': 'in_invoice', 'partner_id': self.saudi_customs.id, 'invoice_date': '2026-10-19',
            'lines': [{'name': 'New mapped service', 'quantity': 1, 'price_unit': 500, 'tax_ids': [self.sa_purchase_15.id]}],
        })
        self.assertEqual(new_draft['lines'][0]['taxes'], [{'id': dst2.id, 'name': dst2.name, 'withholding': None}])

    def _new_sale_tax(self, name, amount=0.0):
        account = self.env['account.account'].with_company(self.company).search([
            ('company_ids', 'in', self.company.ids), ('account_type', '=', 'liability_current'),
        ], limit=1)
        tax = self.env['account.tax'].with_company(self.company).create({
            'name': name, 'company_id': self.company.id, 'type_tax_use': 'sale',
            'amount_type': 'percent', 'amount': amount,
        })
        tax.invoice_repartition_line_ids.filtered(lambda line: line.repartition_type == 'tax').account_id = account
        tax.refund_repartition_line_ids.filtered(lambda line: line.repartition_type == 'tax').account_id = account
        return tax

    def test_blocked_actions_exposes_invalid_tax_mapping(self):
        dst = self._new_sale_tax('Stripped Mapping Dest 0%')
        position = self.api('POST', FPOS, json={
            'name': 'Temporarily Mapped Pos',
            'mappings': [{'source_tax_id': self.sa_sales_15.id, 'destination_tax_id': dst.id}],
        }).json()
        # A second position keeps ``dst`` scoped to a fiscal position so an empty position strips it.
        self.api('POST', FPOS, json={
            'name': 'Holder Pos',
            'mappings': [{'source_tax_id': self.sa_sales_15.id, 'destination_tax_id': dst.id}],
        })
        buyer = self.api('POST', PARTNERS, json={
            'name': 'Blocked Mapping Buyer', 'country_id': self.sa.id, 'fiscal_position_id': position['id'],
        }).json()
        draft = self.create_invoice({
            'move_type': 'out_invoice', 'partner_id': buyer['id'], 'invoice_date': '2026-10-18',
            'lines': [{'name': 'Mapped sale', 'quantity': 1, 'price_unit': 1000, 'tax_ids': [self.sa_sales_15.id]}],
        })
        self.assertEqual(draft['lines'][0]['taxes'][0]['id'], dst.id)
        # Clearing all mappings leaves an empty fiscal position that strips the scoped destination tax on the draft.
        latest_rev = self.api('GET', f'{FPOS}/{position["id"]}').json()['revision']
        cleared = self.api('PATCH', f'{FPOS}/{position["id"]}', json={
            'revision': latest_rev, 'mappings': [],
        })
        self.assertEqual(cleared.status_code, 200, cleared.text)
        detail = self.api('GET', f'{INVOICES}/{draft["id"]}').json()
        self.assertIn({'action': 'post', 'reason': 'invalid_tax_mapping'}, detail['blocked_actions'])
        self._assert_reason(
            self.api('POST', f'{INVOICES}/{draft["id"]}/post', json={}),
            'invalid_tax_mapping', 'lines[0].tax_ids',
        )

    def test_lines_only_patch_updates_stale_fiscal_position_id(self):
        buyer = self.api('POST', PARTNERS, json={'name': 'Stale FP Buyer', 'country_id': self.sa.id}).json()
        draft = self.create_invoice({
            'move_type': 'out_invoice', 'partner_id': buyer['id'], 'invoice_date': '2026-10-18',
            'lines': [{'name': 'Initial sale', 'quantity': 1, 'price_unit': 1000, 'tax_ids': [self.sa_sales_15.id]}],
        })
        self.assertEqual(draft['fiscal_position']['id'], self.ksa.id)

        dst = self._new_sale_tax('Override Zero 0%')
        override_fp = self.api('POST', FPOS, json={
            'name': 'Post-Draft Override FP',
            'mappings': [{'source_tax_id': self.sa_sales_15.id, 'destination_tax_id': dst.id}],
        }).json()
        self.assertEqual(
            self.api('PATCH', f'{PARTNERS}/{buyer["id"]}', json={'fiscal_position_id': override_fp['id']}).status_code,
            200,
        )
        stale = self.api('GET', f'{INVOICES}/{draft["id"]}').json()
        self.assertIn({'action': 'post', 'reason': 'fiscal_position_changed'}, stale['blocked_actions'])

        # Lines-only PATCH (without partner_id) must persist the live fiscal_position_id and unblock posting.
        patched = self.api('PATCH', f'{INVOICES}/{draft["id"]}', json={
            'lines': [{'name': 'Reviewed sale', 'quantity': 1, 'price_unit': 1000, 'tax_ids': [self.sa_sales_15.id]}],
        })
        self.assertEqual(patched.status_code, 200, patched.text)
        body = patched.json()
        self.assertEqual(body['fiscal_position']['id'], override_fp['id'])
        self.assertEqual(body['lines'][0]['taxes'], [{'id': dst.id, 'name': dst.name, 'withholding': None}])
        self.assertNotIn('post', [blocked['action'] for blocked in body['blocked_actions']])
        self.assertEqual(self.post_invoice(draft['id'])['state'], 'posted')

        # Clearing an override back to no fiscal position (partner without country) also clears fiscal_position_id.
        no_country = self.env['res.partner'].create({'name': 'No Country Clear FP', 'liwan_party': True})
        self.assertEqual(
            self.api('PATCH', f'{PARTNERS}/{no_country.id}', json={'fiscal_position_id': override_fp['id']}).status_code,
            200,
        )
        draft2 = self.create_invoice({
            'move_type': 'out_invoice', 'partner_id': no_country.id, 'invoice_date': '2026-10-18',
            'lines': [{'name': 'Sale', 'quantity': 1, 'price_unit': 500, 'tax_ids': [self.sa_sales_15.id]}],
        })
        self.assertEqual(draft2['fiscal_position']['id'], override_fp['id'])
        self.assertEqual(
            self.api('PATCH', f'{PARTNERS}/{no_country.id}', json={'fiscal_position_id': None}).status_code,
            200,
        )
        patched2 = self.api('PATCH', f'{INVOICES}/{draft2["id"]}', json={
            'lines': [{'name': 'Sale reviewed', 'quantity': 1, 'price_unit': 500, 'tax_ids': [self.sa_sales_15.id]}],
        })
        self.assertEqual(patched2.status_code, 200, patched2.text)
        self.assertIsNone(patched2.json()['fiscal_position'])
        self.assertEqual(patched2.json()['lines'][0]['taxes'], [{'id': self.sa_sales_15.id, 'name': self.sa_sales_15.name, 'withholding': None}])

    def test_preview_create_and_patch_match_journal_default_account_taxes(self):
        revenue = self.env['account.account'].with_company(self.company).create({
            'code': '409988', 'name': 'Default Taxed Revenue', 'account_type': 'income',
            'company_ids': [Command.set(self.company.ids)],
            'tax_ids': [Command.set(self.sa_sales_15.ids)],
        })
        journal = self.env['account.journal'].with_company(self.company).create({
            'name': 'Taxed Default Sales', 'code': 'TDS1', 'type': 'sale',
            'company_id': self.company.id, 'default_account_id': revenue.id,
        })
        domestic_buyer = self.api('POST', PARTNERS, json={'name': 'Default Tax Domestic', 'country_id': self.sa.id}).json()
        for partner_id, expected_tax, expected_tax_amount, expected_total in (
            (self.foreign_customer.id, self.sa_export_0, 0.0, 1000.0),
            (domestic_buyer['id'], self.sa_sales_15, 150.0, 1150.0),
        ):
            with self.subTest(partner_id=partner_id):
                preview = self.api('POST', PREVIEW, json={
                    'move_type': 'out_invoice', 'partner_id': partner_id,
                    'journal_id': journal.id, 'invoice_date': '2026-10-18',
                    'lines': [{'price_unit': 1000, 'quantity': 1}],
                })
                self.assertEqual(preview.status_code, 200, preview.text)
                pline = preview.json()['lines'][0]
                self.assertEqual(pline['taxes'], [{'id': expected_tax.id, 'name': expected_tax.name, 'withholding': None}])
                self.assertEqual((pline['untaxed'], pline['tax'], pline['total']), (1000.0, expected_tax_amount, expected_total))

                created = self.create_invoice({
                    'move_type': 'out_invoice', 'partner_id': partner_id,
                    'journal_id': journal.id, 'invoice_date': '2026-10-18',
                    'lines': [{'name': 'Free-text retainer', 'quantity': 1, 'price_unit': 1000}],
                })
                self.assertEqual(created['lines'][0]['taxes'], pline['taxes'])
                self.assertEqual(
                    (created['amount_untaxed'], created['amount_tax'], created['amount_total']),
                    (pline['untaxed'], pline['tax'], pline['total']),
                )

                patch_preview = self.api('POST', PREVIEW, json={
                    'invoice_id': created['id'], 'move_type': 'out_invoice', 'partner_id': partner_id,
                    'invoice_date': '2026-10-18', 'lines': [{'price_unit': 2000, 'quantity': 1}],
                })
                self.assertEqual(patch_preview.status_code, 200, patch_preview.text)
                patched = self.api('PATCH', f'{INVOICES}/{created["id"]}', json={
                    'lines': [{'name': 'Free-text updated', 'quantity': 1, 'price_unit': 2000}],
                })
                self.assertEqual(patched.status_code, 200, patched.text)
                pp = patch_preview.json()['lines'][0]
                pbody = patched.json()
                self.assertEqual(pbody['lines'][0]['taxes'], pp['taxes'])
                self.assertEqual(
                    (pbody['amount_untaxed'], pbody['amount_tax'], pbody['amount_total']),
                    (pp['untaxed'], pp['tax'], pp['total']),
                )

    def test_draft_distinct_delivery_address_country_preserved_on_preview_and_patch(self):
        sa_buyer = self.env['res.partner'].create({
            'name': 'Riyadh HQ Buyer', 'country_id': self.sa.id, 'customer_rank': 1, 'liwan_party': True,
        })
        uk_delivery = self.env['res.partner'].create({
            'name': 'London Warehouse', 'country_id': self.gb.id, 'liwan_party': True,
        })
        draft = self.env['account.move'].with_company(self.company).create({
            'move_type': 'out_invoice',
            'partner_id': sa_buyer.id,
            'partner_shipping_id': uk_delivery.id,
            'invoice_date': '2026-10-18',
            'invoice_line_ids': [Command.create({
                'name': 'Export shipment', 'quantity': 1, 'price_unit': 1000,
                'tax_ids': [Command.set(self.sa_export_0.ids)],
            })],
        })
        self.assertEqual(draft.fiscal_position_id, self.gcc)

        preview = self.api('POST', PREVIEW, json={
            'invoice_id': draft.id,
            'move_type': 'out_invoice',
            'partner_id': sa_buyer.id,
            'invoice_date': '2026-10-18',
            'lines': [{'price_unit': 500, 'quantity': 1, 'tax_ids': [self.sa_sales_15.id]}],
        })
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json()['fiscal_position']['id'], self.gcc.id)
        self.assertEqual(preview.json()['lines'][0]['taxes'], [{'id': self.sa_export_0.id, 'name': self.sa_export_0.name, 'withholding': None}])

        patched = self.api('PATCH', f'{INVOICES}/{draft.id}', json={
            'lines': [{'name': 'Updated export shipment', 'quantity': 1, 'price_unit': 500, 'tax_ids': [self.sa_sales_15.id]}],
        })
        self.assertEqual(patched.status_code, 200, patched.text)
        self.assertEqual(patched.json()['fiscal_position']['id'], self.gcc.id)
        self.assertEqual(patched.json()['lines'][0]['taxes'], [{'id': self.sa_export_0.id, 'name': self.sa_export_0.name, 'withholding': None}])

    def test_taxless_product_falls_back_to_account_default_taxes_in_preview_and_create(self):
        taxless_product = self.env['product.template'].create({
            'name': 'Taxless Advisory Service', 'type': 'service', 'list_price': 1000.0,
            'company_id': self.company.id, 'liwan_product': True,
            'taxes_id': [Command.clear()],
        })
        revenue = self.env['account.account'].with_company(self.company).create({
            'code': '409987', 'name': 'Default Taxed Service Revenue', 'account_type': 'income',
            'company_ids': [Command.set(self.company.ids)],
            'tax_ids': [Command.set(self.sa_sales_15.ids)],
        })
        journal = self.env['account.journal'].with_company(self.company).create({
            'name': 'Taxed Product Sales', 'code': 'TPS1', 'type': 'sale',
            'company_id': self.company.id, 'default_account_id': revenue.id,
        })
        domestic_buyer = self.api('POST', PARTNERS, json={'name': 'Taxless Product Domestic', 'country_id': self.sa.id}).json()

        for partner_id, expected_tax, expected_tax_amount, expected_total in (
            (domestic_buyer['id'], self.sa_sales_15, 150.0, 1150.0),
            (self.foreign_customer.id, self.sa_export_0, 0.0, 1000.0),
        ):
            for mode, extra_header, extra_line in (
                ('explicit_account', {}, {'account_id': revenue.id}),
                ('journal_default_account', {'journal_id': journal.id}, {}),
            ):
                with self.subTest(partner_id=partner_id, mode=mode):
                    preview = self.api('POST', PREVIEW, json={
                        'move_type': 'out_invoice', 'partner_id': partner_id,
                        'invoice_date': '2026-10-18', **extra_header,
                        'lines': [{'product_id': taxless_product.id, 'quantity': 1, 'price_unit': 1000, **extra_line}],
                    })
                    self.assertEqual(preview.status_code, 200, preview.text)
                    pline = preview.json()['lines'][0]
                    self.assertEqual(pline['taxes'], [{'id': expected_tax.id, 'name': expected_tax.name, 'withholding': None}])
                    self.assertEqual(
                        (pline['untaxed'], pline['tax'], pline['total']),
                        (1000.0, expected_tax_amount, expected_total),
                    )

                    created = self.create_invoice({
                        'move_type': 'out_invoice', 'partner_id': partner_id,
                        'invoice_date': '2026-10-18', **extra_header,
                        'lines': [{'product_id': taxless_product.id, 'quantity': 1, 'price_unit': 1000, **extra_line}],
                    })
                    self.assertEqual(created['lines'][0]['taxes'], pline['taxes'])
                    self.assertEqual(
                        (created['amount_untaxed'], created['amount_tax'], created['amount_total']),
                        (pline['untaxed'], pline['tax'], pline['total']),
                    )

        # When a shared account carries both an ancestor tax and a branch tax, _filter_taxes_by_company picks the branch tax alone.
        branch = self.env['res.company'].create({
            'name': 'Account Tax Branch', 'parent_id': self.company.id, 'country_id': self.sa.id,
        })
        branch_tax = self.env['account.tax'].with_company(branch).create({
            'name': 'Branch Sale Tax 5%', 'company_id': branch.id, 'type_tax_use': 'sale',
            'amount_type': 'percent', 'amount': 5.0,
        })
        revenue.write({
            'company_ids': [Command.link(branch.id)],
            'tax_ids': [Command.link(branch_tax.id)],
        })
        resolved_branch = _default_line_taxes(self.env, branch, 'out_invoice', taxless_product, revenue)
        self.assertEqual(resolved_branch, branch_tax)
