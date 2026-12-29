# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Saudi report projections use native tax treatment without changing accounting values."""
from lxml import html

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import LiwanFinanceCase


@tagged('liwan', 'post_install', '-at_install')
class InvoicePrintAmountsCase(LiwanFinanceCase):

    def invoice_with_tax(self, *, included=False, discount=0, quantity=3, rate=15, reason=False, price_unit=None):
        tax = self.env['account.tax'].search([
            ('company_id', '=', self.company.id), ('type_tax_use', '=', 'sale'),
            ('amount_type', '=', 'percent'), ('amount', '=', 15),
        ], limit=1).copy({
            'name': f'Print VAT {included}/{discount}/{quantity}/{rate}/{reason}/{price_unit}/{self.company.tax_calculation_rounding_method}',
            'amount': rate,
            'price_include_override': 'tax_included' if included else 'tax_excluded',
            'l10n_sa_exemption_reason_code': reason,
        })
        invoice = self._draft_sale_invoice(self.company, self.partner)
        invoice.invoice_line_ids.write({
            'quantity': quantity, 'price_unit': price_unit if price_unit is not None else (115 if included else 100),
            'discount': discount, 'tax_ids': [Command.set(tax.ids)],
        })
        return invoice

    def test_vat_excluded_unit_and_discount_for_both_price_modes(self):
        for included in (False, True):
            for discount in (0, 10, 100):
                with self.subTest(included=included, discount=discount):
                    invoice = self.invoice_with_tax(included=included, discount=discount)
                    line = invoice.invoice_line_ids
                    projection = invoice._liwan_sa_invoice_print_values()[line.id]
                    self.assertAlmostEqual(projection['price_unit_excluded'], 100, places=6)
                    self.assertEqual(projection['unit_price_digits'], 2)
                    self.assertAlmostEqual(projection['discount_amount_excluded'], 3 * discount, places=2)
                    self.assertAlmostEqual(line.price_subtotal, 300 - 3 * discount, places=2)
                    self.assertEqual(projection['tax_reasons'], [])

    def test_rendered_repeating_inclusive_unit_preserves_extended_amounts(self):
        self.env['res.lang']._activate_lang('ar_001')
        reports = self.env['ir.actions.report'].with_user(self.manager).with_context(allowed_company_ids=self.company.ids)
        for rounding in ('round_per_line', 'round_globally'):
            self.company.tax_calculation_rounding_method = rounding
            for price, quantity, discount, expected, digits in (
                (250, 6, 0, '217.391', 3),
                (250, 6, 10, '217.391', 3),
                (250, 6, 100, '217.391', 3),
                (0.01, 100, 0, '0.0087', 4),
                (0.01, 100, 10, '0.0087', 4),
            ):
                with self.subTest(rounding=rounding, price=price, quantity=quantity, discount=discount):
                    invoice = self.invoice_with_tax(
                        included=True, price_unit=price, quantity=quantity, discount=discount,
                    )
                    line = invoice.invoice_line_ids
                    projection = invoice._liwan_sa_invoice_print_values()[line.id]
                    self.assertEqual(projection['unit_price_digits'], digits)
                    content, _type = reports._render_qweb_html('account.account_invoices', invoice.ids)
                    page = html.fromstring(content)
                    cell = page.xpath("//td[@name='td_price_unit']")[0]
                    # Assert the actual template's printed numeric token, not merely the Python projection.
                    self.assertIn(expected, cell.text_content())
                    self.assertIn(invoice.currency_id.name, cell.text_content())
                    shown = float(expected)
                    self.assertEqual(
                        invoice.currency_id.compare_amounts(shown * quantity * (1 - discount / 100), line.price_subtotal),
                        0,
                    )
                    if digits > 2:
                        self.assertNotEqual(
                            invoice.currency_id.compare_amounts(round(shown, 2) * quantity, price * quantity / 1.15), 0,
                        )

    def test_zero_quantity_keeps_tax_excluded_unit_price(self):
        invoice = self.invoice_with_tax(included=True, discount=100, quantity=0)
        values = invoice._liwan_sa_invoice_print_values()[invoice.invoice_line_ids.id]
        self.assertAlmostEqual(values['price_unit_excluded'], 100, places=6)
        self.assertEqual(values['discount_amount_excluded'], 0)

    def test_configured_export_reason_uses_stock_localized_narration(self):
        field = self.env['account.tax']._fields['l10n_sa_exemption_reason_code']
        arabic = dict(field._description_selection(self.env(context={**self.env.context, 'lang': 'ar_001'})))
        english = dict(field._description_selection(self.env(context={**self.env.context, 'lang': 'en_US'})))
        for code in ('VATEX-SA-32', 'VATEX-SA-33', 'VATEX-SA-29'):
            with self.subTest(code=code):
                invoice = self.invoice_with_tax(rate=0, reason=code)
                values = invoice._liwan_sa_invoice_print_values()[invoice.invoice_line_ids.id]
                self.assertEqual(values['tax_reasons'], [(code, arabic[code], english[code])])
                self.assertGreater(len(values['tax_reasons'][0][1]), len(code))

    def test_missing_zero_rate_reason_is_not_invented(self):
        invoice = self.invoice_with_tax(rate=0)
        self.assertEqual(invoice._liwan_sa_invoice_print_values()[invoice.invoice_line_ids.id]['tax_reasons'], [])

    def test_posted_invoice_values_and_lines_are_unchanged(self):
        invoice = self.invoice_with_tax(included=True, discount=10)
        invoice.action_post()
        move_fields = ['state', 'amount_untaxed', 'amount_tax', 'amount_total', 'write_date']
        line_fields = ['price_unit', 'quantity', 'discount', 'price_subtotal', 'price_total', 'balance', 'write_date']
        before = invoice.read(move_fields), invoice.line_ids.read(line_fields)
        invoice.with_user(self.manager)._liwan_sa_invoice_print_values()
        invoice.invalidate_recordset()
        invoice.line_ids.invalidate_recordset()
        self.assertEqual((invoice.read(move_fields), invoice.line_ids.read(line_fields)), before)

    def test_projection_preserves_foreign_company_access_denial(self):
        foreign = self.other_invoice.with_user(self.manager).with_context(allowed_company_ids=self.company.ids)
        with self.assertRaises(AccessError):
            foreign._liwan_sa_invoice_print_values()

    def test_sections_and_notes_have_no_amount_projection(self):
        invoice = self.invoice_with_tax()
        invoice.write({'invoice_line_ids': [
            Command.create({'display_type': 'line_section', 'name': 'Services'}),
            Command.create({'display_type': 'line_note', 'name': 'Additional details'}),
        ]})
        self.assertEqual(
            set(invoice._liwan_sa_invoice_print_values()),
            set(invoice.invoice_line_ids.filtered(lambda line: line.display_type == 'product').ids),
        )
