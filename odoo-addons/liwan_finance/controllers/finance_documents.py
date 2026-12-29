# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re

from odoo import http
from odoo.exceptions import MissingError, UserError
from odoo.http import content_disposition, request

from .common import require_capability
from .finance_invoices import company_invoices_domain
from .write_support import require_state
from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_feature,
)

INVOICE_REPORT = 'account.account_invoices'
# The same invoice without the payments section: payments are a separate capability.
INVOICE_REPORT_WITHOUT_PAYMENTS = 'account.account_invoices_without_payment'
ROLL_REPORTS = {paper: f'liwan_finance.action_invoice_roll_{paper}' for paper in ('58', '80')}
UNSAFE_FILENAME_CHARS = re.compile(r'[\x00-\x1f\x7f"\\/]+')
# wkhtmltopdf states in which the PDF cannot be produced (the others are quality warnings).
PDF_BROKEN_STATES = ('install', 'broken')


def _filename(invoice):
    """The file name the customer's mail gives the document, safe for a header: Arabic is kept, quotes, slashes and control characters go."""
    name = invoice._liwan_pdf_filename(invoice.env.ref(INVOICE_REPORT))
    base = UNSAFE_FILENAME_CHARS.sub('_', name.removesuffix('.pdf')).strip(' ._')
    return f'{base or "invoice"}.pdf'


def _render(report_ref, invoice, data=None):
    """The PDF bytes; a missing or failing wkhtmltopdf is the 503 ``pdf_unavailable``, any other error is untouched."""
    reports = invoice.env['ir.actions.report']
    unavailable = ApiError(503, 'pdf_unavailable', 'the PDF engine is not available, try again later')
    try:
        return reports._render_qweb_pdf(report_ref, invoice.ids, **({'data': data} if data is not None else {}))[0]
    except OSError:
        raise unavailable from None
    except UserError:
        # Odoo raises a plain UserError both for a missing and for a failing wkhtmltopdf, so ask its state.
        if reports.get_wkhtmltopdf_state() in PDF_BROKEN_STATES:
            raise unavailable from None
        raise


class FinanceDocumentController(http.Controller):

    @http.route(
        '/api/v1/finance/invoices/<int:invoice_id>/pdf', type='http', auth='user', methods=['GET'], readonly=True,
    )
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def invoice_pdf(self, invoice_id, paper=None, inline=None, **_):
        """A posted document's PDF, optionally using a fixed thermal width and browser-viewer disposition.

        A file download is not JSON, so the route is ``type='http'`` like the meeting minutes PDF; after
        authentication ``api_handler`` still answers every refusal with the JSON error shape. The report
        lists the invoice's payments, so it is the variant without them unless the caller may read payments.
        Ordinary downloads and A4 keep the stock action; thermal reports recheck permissions at their native entry too.
        """
        require_capability('finance.invoices.read')
        invoice = request.env['account.move'].search([('id', '=', invoice_id), *company_invoices_domain()], limit=1)
        if not invoice:
            raise MissingError(request.env._('account.move %(id)s does not exist', id=invoice_id))
        require_state(invoice, 'posted', 'not_posted')
        if paper is not None and paper not in ('a4', *ROLL_REPORTS):
            raise ApiError(422, 'invalid', 'paper must be a4, 80 or 58', field='paper')
        service = request.env['liwan.access.service']
        with_payments = service._liwan_has_capability(request.env.user, 'finance.payments.read', record=invoice)
        if paper in ROLL_REPORTS:
            # The report model also checks these constraints for native report calls.
            request.env['report.liwan_finance.report_invoice_roll']._liwan_assert_invoices(invoice)
            content = _render(ROLL_REPORTS[paper], invoice.with_context(liwan_sa_invoice_money=True), data={
                'roll_width': int(paper), 'print_with_payments': with_payments,
            })
        else:
            content = _render(INVOICE_REPORT if with_payments else INVOICE_REPORT_WITHOUT_PAYMENTS, invoice)
        disposition = content_disposition(_filename(invoice))
        if inline == '1':
            disposition = disposition.replace('attachment;', 'inline;', 1)
        return request.make_response(content, headers=[
            ('Content-Type', 'application/pdf'),
            ('Content-Disposition', disposition),
        ])
