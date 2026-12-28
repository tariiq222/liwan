# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from .finance_invoices import _find_invoice
from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_finance.models.action_service import CUSTOMER_MOVE_TYPES
from odoo.addons.liwan_finance.serializers.invoice import dump_invoice_detail
from odoo.addons.liwan_finance.serializers.parsing import parse_bool, reject_unknown
from odoo.addons.liwan_finance.serializers.zatca import is_other_environment_invoice

SEND_FIELDS = frozenset({'resend'})
REFUSALS = {
    'not_customer_document': (422, 'only a customer invoice, debit note or credit note is mailed to its customer'),
    'not_posted': (422, 'the document must be posted'),
    'zatca_test_document': (422, 'the document belongs to another ZATCA environment and was never reported to this one'),
    'zatca_pending': (422, 'ZATCA has not accepted the document yet'),
    'customer_email_missing': (422, 'neither the contact of the document nor its customer has a deliverable address'),
    'mail_waiting': (422, 'the last mail of the document has not left yet'),
    'already_sent': (422, 'the document was already sent; ask for a resend to mail it again'),
    'mail_unavailable': (422, 'no mail can be sent now; see details.reason'),
    'document_too_large': (422, 'the credit note is too large to mail'),
    'conflict': (409, 'the document is busy; refresh and retry'),
    'pdf_unavailable': (503, 'the document could not be prepared for mailing, try again later'),
}
# The refusal of every outcome of ``account.move._liwan_mail_to_customer`` but ``queued``.
OUTCOME_CODES = {
    'already_sent': 'already_sent', 'not_ready': 'zatca_pending', 'waiting': 'mail_waiting',
    'no_address': 'customer_email_missing', 'unavailable': 'mail_unavailable', 'too_large': 'document_too_large',
    'busy': 'conflict', 'failed': 'pdf_unavailable',
}


def _refusal(code, details=None):
    status, message = REFUSALS[code]
    return ApiError(status, code, message, details=details)


def _send_block(invoice):
    """The code this document is refused with before anything is prepared, or None."""
    if invoice.move_type not in CUSTOMER_MOVE_TYPES:
        return 'not_customer_document'
    if invoice.state != 'posted':
        return 'not_posted'
    if is_other_environment_invoice(invoice):
        return 'zatca_test_document'
    return request.env['liwan.finance.actions']._liwan_send_block(invoice)


class FinanceInvoiceSendController(http.Controller):

    @http.route('/api/v1/finance/invoices/<int:invoice_id>/send', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.invoices.post')
    def send_invoice(self, invoice_id, **payload):
        """Mail a posted customer invoice, debit note or credit note to its customer; ``resend`` mails a sent or failed one again."""
        reject_unknown(payload, SEND_FIELDS)
        resend = parse_bool(payload.get('resend', False), 'resend')
        invoice = _find_invoice(invoice_id, writable=True)
        block = _send_block(invoice)
        if block:
            raise _refusal(block)
        sent_before = invoice.is_move_sent
        outcome = invoice._liwan_mail_to_customer(resend=resend)[invoice.id]
        if outcome.code != 'queued':
            raise _refusal(OUTCOME_CODES[outcome.code], {'reason': outcome.reason} if outcome.reason else None)
        request.env['liwan.finance.audit.event']._liwan_log(
            'invoice_sent', invoice, fields_written=('is_move_sent',), outcome='resent' if sent_before else 'sent',
        )
        return dump_invoice_detail(invoice)
