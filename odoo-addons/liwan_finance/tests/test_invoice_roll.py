# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Thermal output renders real invoice data without changing its native tax decisions."""
import base64
from io import BytesIO
from unittest.mock import patch

from lxml import html
from PIL import Image

from odoo import Command
from odoo.tests import new_test_user, tagged

from .common import LiwanFinanceCase
from .test_invoice_print_amounts import assert_saudi_riyal_amount


@tagged('liwan', 'post_install', '-at_install')
class InvoiceRollCase(LiwanFinanceCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['res.lang']._activate_lang('ar_001')
        cls.company.vat = '300000000000003'
        cls.invoice_reader = new_test_user(
            cls.env, login='roll_invoice_reader', name='Invoice reader',
            groups='liwan_core.group_employee', company_id=cls.company.id, company_ids=[Command.set(cls.company.ids)],
        )
        role = cls.env['liwan.access.role'].with_company(cls.company).create({
            'key': 'roll_invoice_reader', 'name_ar': 'Invoice reader', 'name_en': 'Invoice reader', 'type': 'custom',
            'permission_ids': [Command.set(cls.env['liwan.access.permission'].search([
                ('key', '=', 'finance.invoices.read'),
            ]).ids)],
        })
        cls.env['liwan.access.service']._liwan_replace_assignments(
            cls.invoice_reader, [{'role_id': role.id, 'company_id': cls.company.id}],
        )

    def render_roll(self, invoice, width=80, payments=False, user=None):
        reports = self.env['ir.actions.report'].with_user(user or self.manager).with_context(
            allowed_company_ids=self.company.ids, lang='ar_001', liwan_sa_invoice_money=True,
        )
        content, _kind = reports._render_qweb_html(
            'liwan_finance.action_invoice_roll_80' if width == 80 else 'liwan_finance.action_invoice_roll_58',
            invoice.ids, data={'roll_width': width, 'print_with_payments': payments},
        )
        return html.fromstring(content)

    def test_both_widths_render_native_type_totals_and_qr(self):
        for kind in ('company', 'person'):
            self.partner.company_type = kind
            invoice = self._sale_invoice(self.company, self.partner)
            for width in (80, 58):
                with self.subTest(kind=kind, width=width):
                    page = self.render_roll(invoice, width)
                    receipt = page.xpath('//div[@name="liwan_invoice_roll"]')[0]
                    self.assertEqual(receipt.get('dir'), 'rtl')
                    self.assertIn(f'liwan-roll-{width}', receipt.get('class'))
                    title = page.xpath('//h1')[0].text_content()
                    self.assertEqual(title, 'فاتورة ضريبية مبسطة' if kind == 'person' else 'فاتورة ضريبية')
                    self.assertIn(invoice.name, receipt.text_content())
                    self.assertIn(self.partner.name, receipt.text_content())
                    self.assertTrue(page.xpath('//img[@name="liwan_roll_qr"]/@src')[0].startswith('data:image/png;base64,'))
                    gross = page.xpath('//*[@name="liwan_roll_gross"]')[0]
                    self.assertIn('1,150.00', gross.text_content())
                    assert_saudi_riyal_amount(self, gross)
                    self.assertFalse(page.xpath('//*[@name="liwan_roll_payments"]'))

    def test_only_uploaded_logo_is_shown(self):
        invoice = self._sale_invoice(self.company, self.partner)
        self.assertFalse(self.render_roll(invoice).xpath('//img[@name="liwan_roll_logo"]'))
        output = BytesIO()
        Image.new('RGB', (120, 40), 'black').save(output, format='PNG')
        self.company.with_company(self.company)._liwan_write_company_profile({'logo': base64.b64encode(output.getvalue())})
        logos = self.render_roll(invoice).xpath('//img[@name="liwan_roll_logo"]')
        self.assertEqual(len(logos), 1)
        self.assertTrue(logos[0].get('src').startswith('data:image/png;base64,'))

    def test_collapsed_prices_hide_private_item_prices(self):
        invoice = self._draft_sale_invoice(self.company, self.partner)
        invoice.invoice_line_ids.sequence = 20
        invoice.invoice_line_ids.price_unit = 123.45
        invoice.invoice_line_ids.name = 'Visible item with hidden price'
        invoice.invoice_line_ids = [Command.create({
            'display_type': 'line_section', 'name': 'Service package', 'sequence': 10, 'collapse_prices': True,
        })]
        invoice.action_post()
        for width in (58, 80):
            page = self.render_roll(invoice, width)
            self.assertIn('Visible item with hidden price', page.text_content())
            self.assertFalse(page.xpath('//*[@name="liwan_roll_unit_price"]'))
            self.assertFalse(page.xpath('//*[@name="liwan_roll_line_net"]'))

    def test_legal_warning_and_qr_follow_native_decision(self):
        invoice = self._sale_invoice(self.company, self.partner)
        with patch.object(type(invoice), '_l10n_sa_is_legal', return_value=False):
            page = self.render_roll(invoice)
        self.assertTrue(page.xpath('//*[@name="liwan_roll_not_legal"]'))
        self.assertFalse(page.xpath('//img[@name="liwan_roll_qr"]'))

    def test_payment_rows_follow_the_separate_payments_permission(self):
        invoice = self._sale_invoice(self.company, self.partner)
        model = type(invoice)
        original_compute = model._compute_payments_widget_reconciled_info

        def payment_widget(moves):
            original_compute(moves)
            for move in moves:
                if move.id == invoice.id:
                    move.invoice_payments_widget = {'content': [{
                        'date': '2026-10-18', 'amount': 75.25, 'is_exchange': False, 'is_refund': False,
                    }]}

        with patch.object(model, '_compute_payments_widget_reconciled_info', payment_widget):
            invoice.invalidate_recordset(['invoice_payments_widget'])
            for width in (58, 80):
                manager = self.render_roll(invoice, width, payments=True)
                payment_rows = manager.xpath('//*[@name="liwan_roll_payments"]')
                self.assertEqual(len(payment_rows), 1)
                self.assertIn('75.25', payment_rows[0].text_content())
                assert_saudi_riyal_amount(self, payment_rows[0])
                reader = self.render_roll(invoice, width, payments=True, user=self.invoice_reader)
                self.assertFalse(reader.xpath('//*[@name="liwan_roll_payments"]'))
                self.assertNotIn('75.25', reader.text_content())
                hidden = self.render_roll(invoice, width, payments=False)
                self.assertFalse(hidden.xpath('//*[@name="liwan_roll_payments"]'))
