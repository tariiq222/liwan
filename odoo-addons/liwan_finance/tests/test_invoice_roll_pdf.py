# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The PDF's actual footer determines paper feed without altering its printed content."""
from io import BytesIO

from reportlab.pdfgen import canvas

from odoo.tests import BaseCase, tagged
from odoo.tools.pdf import PdfFileReader

from odoo.addons.liwan_finance.models.invoice_print import (
    POINTS_PER_MM,
    ROLL_BOTTOM_MARGIN,
    ROLL_END_URI,
    ROLL_PAGE_HEIGHT,
    _trim_roll_pdf,
)


@tagged('liwan', 'post_install', '-at_install')
class TestInvoiceRollPdf(BaseCase):

    def make_pdf(self, width, footer_pages, regular_link=False):
        """Each entry gives marker lower edges on one page, including wrapped bilingual footer runs."""
        stream = BytesIO()
        document = canvas.Canvas(stream, pagesize=(width * POINTS_PER_MM, ROLL_PAGE_HEIGHT * POINTS_PER_MM))
        for index, markers in enumerate(footer_pages):
            document.drawString(12, ROLL_PAGE_HEIGHT * POINTS_PER_MM - 30, f'Invoice content {index}')
            document.rect(12, ROLL_PAGE_HEIGHT * POINTS_PER_MM - 100, 40, 40)
            if regular_link:
                document.linkURL('https://example.invalid/retained', (12, 400, 60, 410), relative=0)
            for lower in markers:
                document.linkURL(ROLL_END_URI, (12, lower, 100, lower + 9), relative=0)
            document.showPage()
        document.save()
        return stream.getvalue()

    def test_actual_footer_trims_both_boxes_at_both_widths_without_changing_content(self):
        for width in (58, 80):
            with self.subTest(width=width):
                source = self.make_pdf(width, [[900, 880]], regular_link=True)
                before = PdfFileReader(BytesIO(source)).getPage(0)
                result = PdfFileReader(BytesIO(_trim_roll_pdf(source, width, 1)))
                self.assertEqual(result.getNumPages(), 1)
                page = result.getPage(0)
                self.assertAlmostEqual(float(page.mediaBox[0]), 0)
                self.assertAlmostEqual(float(page.mediaBox[1]), 880 - ROLL_BOTTOM_MARGIN, places=4)
                self.assertAlmostEqual(float(page.mediaBox.getWidth()), width * POINTS_PER_MM, places=4)
                self.assertEqual(list(page.cropBox), list(page.mediaBox))
                self.assertEqual(page['/Contents'].getObject().getData(), before['/Contents'].getObject().getData())
                links = [item.getObject()['/A']['/URI'] for item in page['/Annots']]
                self.assertEqual(links, ['https://example.invalid/retained'])

    def test_long_receipt_keeps_full_earlier_sheets_and_crops_only_its_final_sheet(self):
        source = self.make_pdf(80, [[], [], [1100]])
        result = PdfFileReader(BytesIO(_trim_roll_pdf(source, 80, 1)))
        self.assertEqual(result.getNumPages(), 3)
        for index in (0, 1):
            self.assertAlmostEqual(float(result.getPage(index).mediaBox.getHeight()), 600 * POINTS_PER_MM, places=3)
        final = result.getPage(2)
        self.assertAlmostEqual(float(final.mediaBox[1]), 1100 - ROLL_BOTTOM_MARGIN, places=4)
        self.assertNotIn('/Annots', final)

    def test_each_document_in_a_native_batch_gets_its_own_final_paper_length(self):
        source = self.make_pdf(58, [[1000], [], [700]])
        result = PdfFileReader(BytesIO(_trim_roll_pdf(source, 58, 2)))
        self.assertEqual(result.getNumPages(), 3)
        self.assertAlmostEqual(float(result.getPage(0).mediaBox[1]), 1000 - ROLL_BOTTOM_MARGIN, places=4)
        self.assertEqual(float(result.getPage(1).mediaBox[1]), 0)
        self.assertAlmostEqual(float(result.getPage(2).mediaBox[1]), 700 - ROLL_BOTTOM_MARGIN, places=4)

    def test_missing_misplaced_or_out_of_bounds_markers_and_wrong_width_refuse_cropping(self):
        for pages, width, count in (
            ([[]], 80, 1), ([[500], []], 80, 1), ([[500], [500]], 80, 1),
            ([[500]], 58, 1), ([[-1]], 80, 1), ([[1700]], 80, 1),
        ):
            with self.subTest(pages=pages, width=width, count=count), self.assertRaises(ValueError):
                _trim_roll_pdf(self.make_pdf(80, pages), width, count)
