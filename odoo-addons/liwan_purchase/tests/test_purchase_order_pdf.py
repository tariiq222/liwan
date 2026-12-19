# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The purchase order PDF: the bilingual report, its route and the 503 of a missing PDF engine."""
from odoo.tests import tagged

from .order_common import ORDERS, LiwanPurchaseOrderCase

REPORT = 'liwan_purchase.action_report_purchase_order'


@tagged('post_install', '-at_install', 'liwan')
class TestPurchaseOrderPdf(LiwanPurchaseOrderCase):

    def render_html(self, order, language):
        html = self.env['ir.actions.report']._render_qweb_html(REPORT, [order['id']], data={'liwan_language': language})[0]
        return html.decode() if isinstance(html, bytes) else html

    def test_the_report_is_written_in_the_language_asked_for(self):
        order = self.create_order(body=self.body(vendor_reference='V-77'))
        arabic, english = self.render_html(order, 'ar'), self.render_html(order, 'en')
        for text in (order['number'], 'V-77', 'Order goods'):
            self.assertIn(text, arabic)
            self.assertIn(text, english)
        self.assertIn('مسودة أمر شراء', arabic)
        self.assertNotIn('Draft purchase order', arabic)
        self.assertIn('Draft purchase order', english)
        self.assertNotIn('مسودة أمر شراء', english)
        self.assertIn('dir="rtl"', arabic)

    def test_the_route_answers_a_pdf_named_after_the_order(self):
        order = self.create_order()
        self.patch(type(self.env['ir.actions.report']), '_render_qweb_pdf', lambda report, ref, ids=None, data=None: (b'%PDF-test', 'pdf'))
        for language in ('ar', 'en', None):
            with self.subTest(language=language):
                suffix = f'?lang={language}' if language else ''
                response = self.api_as(self.reader, 'GET', f"{ORDERS}/{order['id']}/pdf{suffix}")
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.headers['Content-Type'], 'application/pdf')
                self.assertIn(order['number'], response.headers['Content-Disposition'])
                self.assertEqual(response.content, b'%PDF-test')

    def test_a_missing_pdf_engine_is_a_503_and_another_language_a_422(self):
        order = self.create_order()

        def broken(report, ref, ids=None, data=None):
            message = 'wkhtmltopdf'
            raise OSError(message)

        self.patch(type(self.env['ir.actions.report']), '_render_qweb_pdf', broken)
        self.assert_refused(self.api_as(self.reader, 'GET', f"{ORDERS}/{order['id']}/pdf?lang=en"), 503, 'pdf_unavailable')
        self.assert_refused(self.api_as(self.reader, 'GET', f"{ORDERS}/{order['id']}/pdf?lang=fr"), 422, 'invalid', 'lang')

    def test_the_pdf_needs_the_read_capability_and_the_order_of_the_working_company(self):
        order = self.create_order()
        branch_order = self.create_order(user=self.branch_buyer)
        self.assert_refused(self.api_as(self.outsider, 'GET', f"{ORDERS}/{order['id']}/pdf"), 403, 'forbidden')
        self.assert_refused(self.api_as(self.buyer, 'GET', f"{ORDERS}/{branch_order['id']}/pdf"), 404, 'not_found')
