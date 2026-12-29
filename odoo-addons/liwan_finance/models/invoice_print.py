# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The two thermal paper sizes share one authorized report, without stored print state."""
from io import BytesIO
from math import isfinite

from odoo import api, models
from odoo.exceptions import MissingError, ValidationError
from odoo.tools.pdf import (
    ArrayObject,
    NameObject,
    PdfFileReader,
    PdfFileWriter,
    PdfReadError,
    generic,
)

ROLL_TEMPLATE = 'liwan_finance.report_invoice_roll'
ROLL_REFERENCES = (ROLL_TEMPLATE, 'liwan_finance.action_invoice_roll_58', 'liwan_finance.action_invoice_roll_80')
ROLL_WIDTHS = (58, 80)
ROLL_PAGE_HEIGHT = 600
ROLL_END_URI = 'urn:liwan:invoice-roll-end'
POINTS_PER_MM = 72 / 25.4
ROLL_BOTTOM_MARGIN = 4 * POINTS_PER_MM


def _trim_roll_pdf(content, width, document_count):
    """Trim each receipt's final sheet at its rendered footer, preserving all page content.

    wkhtmltopdf emits an inert link annotation around the final footer. PDF coordinates run upwards from the
    bottom: its lowest rectangle plus a 4 mm gutter is the exact lower edge of the printable receipt. Wrapped
    bilingual footer runs may yield several rectangles on that one page. No glyph, amount or row is inspected.
    """
    reader = PdfFileReader(BytesIO(content), strict=False)
    writer = PdfFileWriter()
    marked_pages = []
    for index in range(reader.getNumPages()):
        page = reader.getPage(index)
        bounds = [float(value) for value in page.mediaBox]
        left, bottom, right, top = bounds
        if (not all(isfinite(value) for value in bounds) or page.get('/Rotate', 0) != 0
                or page.get('/UserUnit', 1) != 1 or abs(right - left - width * POINTS_PER_MM) > 1
                or abs(top - bottom - ROLL_PAGE_HEIGHT * POINTS_PER_MM) > 1):
            message = 'unexpected thermal page bounds'
            raise ValueError(message)
        retained = []
        marker_bottoms = []
        annotations = page.get('/Annots', [])
        if hasattr(annotations, 'getObject'):
            annotations = annotations.getObject()
        for reference in annotations:
            annotation = reference.getObject()
            if not isinstance(annotation, generic.DictionaryObject):
                message = 'malformed thermal annotation'
                raise TypeError(message)
            action = annotation.get('/A')
            if not isinstance(action, generic.DictionaryObject) or action.get('/URI') != ROLL_END_URI:
                retained.append(reference)
                continue
            rectangle = annotation.get('/Rect', [])
            if annotation.get('/Subtype') != '/Link' or action.get('/S') != '/URI' or len(rectangle) != 4:
                message = 'malformed thermal footer marker'
                raise ValueError(message)
            x1, y1, x2, y2 = [float(value) for value in rectangle]
            if (not all(isfinite(value) for value in (x1, y1, x2, y2))
                    or not left <= x1 < x2 <= right or not bottom <= y1 < y2 <= top):
                message = 'thermal footer marker outside page'
                raise ValueError(message)
            marker_bottoms.append(y1)
        if marker_bottoms:
            marked_pages.append(index)
            lower_edge = max(bottom, min(marker_bottoms) - ROLL_BOTTOM_MARGIN)
            # Shrink both boxes so viewers and printer drivers agree on the physical length. Keep the original
            # upper edge and every content stream unchanged; remove only the exact inert footer annotations.
            box = generic.RectangleObject((left, lower_edge, right, top))
            page[NameObject('/MediaBox')] = box
            page[NameObject('/CropBox')] = generic.RectangleObject(box)
            if retained:
                page[NameObject('/Annots')] = ArrayObject(retained)
            else:
                del page['/Annots']
        writer.addPage(page)
    if len(marked_pages) != document_count or not marked_pages or marked_pages[-1] != reader.getNumPages() - 1:
        message = 'missing or misplaced thermal footer marker'
        raise ValueError(message)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


class LiwanFinanceInvoiceRoll(models.AbstractModel):
    _name = 'report.liwan_finance.report_invoice_roll'
    _description = 'LiwanOS thermal tax invoice'

    @api.model
    def _liwan_assert_invoices(self, invoices):
        """Native report entry points keep the same feature, record and capability gates as the API."""
        self.env['liwan.entitlement.service'].require_read('finance.enabled')
        service = self.env['liwan.access.service']
        if not invoices or invoices.exists() != invoices:
            raise MissingError(self.env._('Invoice does not exist.'))
        invoices.check_access('read')
        for invoice in invoices:
            service._liwan_require_capability('finance.invoices.read', record=invoice)
            if (invoice.state != 'posted' or invoice.move_type != 'out_invoice'
                    or invoice.company_id.country_code != 'SA' or invoice.debit_origin_id):
                raise ValidationError(self.env._('Thermal printing is available only for posted Saudi customer invoices.'))

    @api.model
    def _get_report_values(self, docids, data=None):
        data = data or {}
        width = data.get('roll_width', 80)
        if type(width) is not int or width not in ROLL_WIDTHS:
            raise ValidationError(self.env._('Paper width must be 58 or 80 mm.'))
        docs = self.env['account.move'].browse(docids).with_context(liwan_sa_invoice_money=True)
        self._liwan_assert_invoices(docs)
        service = self.env['liwan.access.service']
        # A forged data dictionary cannot expose the separate payments capability. Mixed-company batches hide
        # payments altogether unless the caller can read them for every document.
        with_payments = data.get('print_with_payments') is True and all(
            service._liwan_has_capability(self.env.user, 'finance.payments.read', record=invoice) for invoice in docs
        )
        return {
            'doc_ids': docs.ids, 'doc_model': 'account.move', 'docs': docs,
            'roll_width': width, 'print_with_payments': with_payments,
        }


class IrActionsReport(models.Model):
    _inherit = 'ir.actions.report'

    def _render_qweb_pdf(self, report_ref, res_ids=None, data=None):
        if isinstance(report_ref, str) and report_ref not in ROLL_REFERENCES:
            return super()._render_qweb_pdf(report_ref, res_ids=res_ids, data=data)
        report = self._get_report(report_ref)
        if report.report_name != ROLL_TEMPLATE:
            return super()._render_qweb_pdf(report_ref, res_ids=res_ids, data=data)
        model = self.env['report.liwan_finance.report_invoice_roll']
        width = int(report.paperformat_id.page_width)
        values = model._get_report_values(res_ids, {**(data or {}), 'roll_width': width})
        scoped = self.with_context(liwan_sa_invoice_money=True)
        content, kind = super(IrActionsReport, scoped)._render_qweb_pdf(report_ref, res_ids=res_ids, data={
            **(data or {}), 'roll_width': width, 'print_with_payments': values['print_with_payments'],
        })
        if kind != 'pdf':
            return content, kind
        try:
            return _trim_roll_pdf(content, width, len(values['docs'])), kind
        except (PdfReadError, ValueError, TypeError, KeyError) as error:
            raise ValidationError(self.env._('The thermal invoice could not be sized safely. Try again or use A4.')) from error
