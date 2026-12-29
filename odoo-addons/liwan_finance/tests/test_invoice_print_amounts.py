# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Saudi report projections use native tax treatment without changing accounting values."""
import base64
import re
from contextlib import contextmanager
from decimal import ROUND_HALF_UP, Decimal
from unittest.mock import patch

from lxml import etree, html

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import LiwanFinanceCase


def assert_saudi_riyal_amount(case, cell):
    """Check the actual currency graphic and its left-to-right order inside a monetary cell."""
    wrappers = cell.xpath(".//span[@data-currency='SAR' and contains(concat(' ', normalize-space(@class), ' '), ' liwan-currency-amount ')]")
    case.assertTrue(wrappers, etree.tostring(cell, encoding='unicode'))
    for wrapper in wrappers:
        case.assertEqual(wrapper.get('dir'), 'ltr')
        children = [child for child in wrapper if isinstance(child.tag, str)]
        case.assertGreaterEqual(len(children), 2)
        symbol = children[0]
        case.assertEqual(symbol.tag, 'img')
        case.assertIn('liwan-riyal-symbol', symbol.get('class', '').split())
        case.assertEqual(symbol.get('alt'), 'ريال سعودي')
        case.assertTrue(symbol.get('src', '').startswith('data:image/svg+xml;base64,'))
        svg = etree.fromstring(base64.b64decode(symbol.get('src').split(',', 1)[1], validate=True))
        case.assertEqual(etree.QName(svg).localname, 'svg')
        case.assertTrue(svg.xpath('//*[local-name()="path"]'))
        values = wrapper.xpath(".//span[contains(concat(' ', normalize-space(@class), ' '), ' oe_currency_value ') or contains(concat(' ', normalize-space(@class), ' '), ' liwan-unit-price-value ') or contains(concat(' ', normalize-space(@class), ' '), ' liwan-discount-value ')]")
        case.assertEqual(len(values), 1)
        case.assertRegex(values[0].text_content(), r'\d')
        case.assertNotIn('SAR', wrapper.text_content())
        case.assertNotIn('ر.س', wrapper.text_content())
    case.assertNotRegex(cell.text_content(), r'\bSAR\b')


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

    @contextmanager
    def per_line_report_projection(self):
        """Exercise a native projection default without changing Saudi company/accounting policy."""
        move_model = type(self.env['account.move'])
        tax_model = type(self.env['account.tax'])
        original_report = move_model._liwan_sa_invoice_print_values
        original_tax = tax_model._add_tax_details_in_base_line

        def report_values(move):
            return original_report(move.with_context(liwan_test_per_line_projection=True))

        def tax_details(taxes, base_line, company, rounding_method=None):
            if taxes.env.context.get('liwan_test_per_line_projection') and rounding_method is None:
                rounding_method = 'round_per_line'
            return original_tax(taxes, base_line, company, rounding_method=rounding_method)

        with (
            patch.object(move_model, '_liwan_sa_invoice_print_values', report_values),
            patch.object(tax_model, '_add_tax_details_in_base_line', tax_details),
        ):
            yield

    def rendered_decimal(self, row, selector):
        nodes = row.xpath(selector)
        self.assertEqual(len(nodes), 1, f'Expected one numeric node for {selector}')
        language = self.env['res.lang']._lang_get('ar_001')
        text = nodes[0].text_content().replace('\N{ZERO WIDTH NO-BREAK SPACE}', '')
        if language.thousands_sep:
            text = text.replace(language.thousands_sep, '')
        text = text.replace(language.decimal_point, '.')
        tokens = re.findall(r'[-+]?\d+(?:\.\d+)?', text)
        self.assertEqual(len(tokens), 1, f'Expected one numeric token for {selector}: {text!r}')
        return Decimal(tokens[0])

    def assert_printed_line_arithmetic(self, invoice, line):
        reports = self.env['ir.actions.report'].with_user(self.manager).with_context(allowed_company_ids=self.company.ids)
        content, _type = reports._render_qweb_html('account.account_invoices', invoice.ids)
        page = html.fromstring(content)
        row = page.xpath("//tr[td[@name='td_price_unit']]")[0]
        shown_unit = self.rendered_decimal(row, "./td[@name='td_price_unit']//span[contains(@class, 'liwan-unit-price-value')]")
        shown_quantity = self.rendered_decimal(row, "./td[@name='td_quantity']/span[1]")
        shown_discount = self.rendered_decimal(row, "./td[@name='td_discount']/span[1]")
        shown_percentage = self.rendered_decimal(row, "./td[@name='td_discount']/small[span]/span")
        printed_net = self.rendered_decimal(row, "./td[@name='td_vat_excl']/span")
        quantum = Decimal(str(invoice.currency_id.rounding))

        def rounded(amount):
            return amount.quantize(quantum, rounding=ROUND_HALF_UP)

        self.assertEqual(shown_quantity, Decimal(str(line.quantity)))
        self.assertEqual(shown_percentage, Decimal(str(line.discount)))
        assert_saudi_riyal_amount(self, row.xpath("./td[@name='td_price_unit']")[0])
        self.assertEqual(printed_net, rounded(Decimal(str(line.price_subtotal))))
        with self.subTest(identity='quantity times unit minus printed discount'):
            self.assertEqual(rounded(shown_quantity * shown_unit - shown_discount), printed_net)
        with self.subTest(identity='quantity times unit times printed discount percentage'):
            self.assertEqual(rounded(shown_quantity * shown_unit * (1 - shown_percentage / 100)), printed_net)
        if line.discount:
            self.assertGreater(shown_discount, 0)

    def test_rendered_repeating_inclusive_unit_preserves_extended_amounts(self):
        self.env['res.lang']._activate_lang('ar_001')
        self.assertEqual(self.company.tax_calculation_rounding_method, 'round_globally')
        for price, quantity, discount in (
            (0.06, 1, 10),
            (250, 6, 0),
            (250, 6, 10),
            (250, 6, 100),
            (0.01, 100, 0),
            (0.01, 100, 10),
        ):
            invoice = self.invoice_with_tax(included=True, price_unit=price, quantity=quantity, discount=discount)
            line = invoice.invoice_line_ids
            if not discount:
                # Native QWeb exposes a discount column only if some line has a discount. The companion lets the
                # primary line's actual zero amount and percentage be parsed as well.
                invoice.write({'invoice_line_ids': [Command.create({
                    'name': 'Discount column companion', 'quantity': 1, 'price_unit': 115, 'discount': 10,
                    'tax_ids': [Command.set(line.tax_ids.ids)],
                })]})
            subtotal = line.price_subtotal
            with self.subTest(price=price, quantity=quantity, discount=discount, projection='global'):
                self.assert_printed_line_arithmetic(invoice, line)
            with self.per_line_report_projection():
                with self.subTest(price=price, quantity=quantity, discount=discount, projection='per_line_default'):
                    projection = invoice._liwan_sa_invoice_print_values()[line.id]
                    if discount:
                        self.assertGreater(projection['discount_amount_excluded'], 0)
                    self.assert_printed_line_arithmetic(invoice, line)
            self.assertEqual(line.price_subtotal, subtotal)
            self.assertEqual(self.company.tax_calculation_rounding_method, 'round_globally')

    def test_zero_quantity_keeps_tax_excluded_unit_price(self):
        invoice = self.invoice_with_tax(included=True, discount=100, quantity=0)
        values = invoice._liwan_sa_invoice_print_values()[invoice.invoice_line_ids.id]
        self.assertAlmostEqual(values['price_unit_excluded'], 100, places=6)
        self.assertEqual(values['discount_amount_excluded'], 0)

    def test_non_sar_invoice_keeps_its_own_currency_presentation(self):
        invoice = self.invoice_with_tax(included=True, discount=10)
        invoice.currency_id = self.env.ref('base.USD')
        reports = self.env['ir.actions.report'].with_user(self.manager).with_context(allowed_company_ids=self.company.ids)
        content, _type = reports._render_qweb_html('account.account_invoices', invoice.ids)
        page = html.fromstring(content)
        self.assertFalse(page.xpath("//table[@name='invoice_line_table']//span[@data-currency='SAR']|//table[@name='invoice_line_table']//img[contains(@class, 'liwan-riyal-symbol')]"))
        self.assertIn('USD', page.xpath("//td[@name='td_price_unit']")[0].text_content())
        self.assertTrue(page.xpath("//td[@name='td_vat_incl']//span[contains(@class, 'oe_currency_value')]"))

    def test_posted_printed_line_vat_and_gross_match_native_ubl_allocation(self):
        self.env['res.lang']._activate_lang('ar_001')
        self.assertEqual(self.company.tax_calculation_rounding_method, 'round_globally')
        invoice = self.invoice_with_tax(included=True, price_unit=0.06, quantity=1, discount=10)
        invoice.invoice_line_ids.write({'name': 'Small inclusive unit', 'sequence': 10})
        tax_ids = invoice.invoice_line_ids.tax_ids.ids
        invoice.write({'invoice_line_ids': [
            Command.create({
                'name': name, 'sequence': sequence, 'price_unit': price, 'quantity': quantity, 'discount': discount,
                'tax_ids': [Command.set(tax_ids)],
            })
            for sequence, name, price, quantity, discount in (
                (20, 'Repeating inclusive unit', 250, 6, 10),
                (30, 'Small inclusive batch', 0.01, 100, 10),
                (40, 'Fully discounted inclusive unit', 115, 1, 100),
            )
        ]})
        invoice.action_post()
        self.assertAlmostEqual(invoice.amount_tax, 176.21, places=2)
        self.assertAlmostEqual(invoice.amount_total, 1350.95, places=2)
        financial_fields = ['state', 'amount_untaxed', 'amount_tax', 'amount_total', 'write_date']
        before = invoice.read(financial_fields)

        # Stock UBL uses the move's globally allocated base/tax lines. Export locally without sending or signing.
        xml_content, _identity_errors = self.env['account.edi.xml.ubl_21.zatca']._export_invoice(invoice)
        namespaces = {
            'cac': 'urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2',
            'cbc': 'urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2',
        }
        ubl_lines = etree.fromstring(xml_content).findall('cac:InvoiceLine', namespaces)
        self.assertEqual(len(ubl_lines), 4)
        native_vat = [Decimal(line.findtext('cac:TaxTotal/cbc:TaxAmount', namespaces=namespaces)) for line in ubl_lines]
        native_gross = [Decimal(line.findtext('cac:TaxTotal/cbc:RoundingAmount', namespaces=namespaces)) for line in ubl_lines]
        self.assertEqual(native_vat[1], Decimal('176.08'))
        self.assertEqual(native_gross[1], Decimal('1349.99'))

        reports = self.env['ir.actions.report'].with_user(self.manager).with_context(allowed_company_ids=self.company.ids)
        content, _type = reports._render_qweb_html('account.account_invoices', invoice.ids)
        rows = html.fromstring(content).xpath("//tr[td[@name='td_price_unit']]")
        self.assertEqual(len(rows), 4)
        printed_vat, printed_gross, printed_net = [], [], []
        for position, row in enumerate(rows):
            vat = self.rendered_decimal(row, "./td[@name='td_vat_amount']/span")
            gross = self.rendered_decimal(row, "./td[@name='td_vat_incl']/span")
            net = self.rendered_decimal(row, "./td[@name='td_vat_excl']/span")
            printed_vat.append(vat)
            printed_gross.append(gross)
            printed_net.append(net)
            with self.subTest(line=position + 1):
                self.assertEqual(vat, native_vat[position])
                self.assertEqual(gross, native_gross[position])
                self.assertEqual(net + vat, gross)
        self.assertEqual(sum(printed_vat), Decimal('176.21'))
        self.assertEqual(sum(printed_gross), Decimal('1350.95'))
        quantum = Decimal(str(invoice.currency_id.rounding))
        for printed, native in (
            (printed_vat, invoice.amount_tax), (printed_gross, invoice.amount_total),
            (printed_net, invoice.amount_untaxed),
        ):
            self.assertEqual(sum(printed), Decimal(str(native)).quantize(quantum, rounding=ROUND_HALF_UP))
        invoice.invalidate_recordset()
        self.assertEqual(invoice.read(financial_fields), before)
        self.assertEqual(self.company.tax_calculation_rounding_method, 'round_globally')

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
