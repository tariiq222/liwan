# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.exceptions import AccessError, MissingError
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    get_record,
    parse_positive_int,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_payments.controllers.payer import reject_unknown_fields
from odoo.addons.liwan_payments.models.access_service import (
    INVOICES_READ,
    LINKS_MANAGE,
    SETTINGS_MANAGE,
    SYSTEM_ADMIN,
)
from odoo.addons.liwan_payments.models.order_service import (
    NoGateway,
    NotInvoiceable,
    NotPayable,
    OrderHeld,
)

FEATURE = 'payments.enabled'


def holds_link_authority(access, company):
    """Whether the caller, in the session of ``access``, manages links in ``company`` and reads its invoices, or is a system
    administrator ``company`` lets create links: that setting is each company's own.
    """
    def holds(key):
        return access._liwan_has_capability(access.env.user, key, company=company)
    if not holds(LINKS_MANAGE):
        return False
    # The capabilities first: only a settings manager may read the settings row.
    return holds(INVOICES_READ) or (
        holds(SYSTEM_ADMIN) and holds(SETTINGS_MANAGE)
        and access.env['liwan.payments.settings']._liwan_system_admin_links(company)
    )


def payment_path(document):
    """The pay-page path of an authorized document, with the service refusals as API errors."""
    try:
        return request.env['liwan.payments.service']._liwan_payment_path(document)
    except NotInvoiceable as error:
        raise ApiError(422, 'not_invoiceable', str(error)) from error
    except OrderHeld as error:
        raise ApiError(422, 'order_held', str(error)) from error
    except NotPayable as error:
        raise ApiError(409, 'not_payable', str(error)) from error
    except NoGateway as error:
        raise ApiError(422, 'no_gateway', str(error)) from error


class PaymentLinkController(http.Controller):

    @http.route('/api/v1/payments/links', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(LINKS_MANAGE)
    def create_link(self, **payload):
        """The pay-page path of a customer invoice the caller may name in a link."""
        reject_unknown_fields(payload, {'invoice_id'})
        invoice = self._readable_invoice(parse_positive_int(payload.get('invoice_id'), 'invoice_id'))
        if invoice.move_type != 'out_invoice':
            raise ApiError(422, 'invalid', "only a customer invoice can be paid by link", field='invoice_id')
        return {'path': payment_path(invoice)}

    @staticmethod
    def _readable_invoice(invoice_id):
        """The invoice the caller may name in a link: one of a company where they hold the right to its links.

        The stock record rules open some invoices to people whom Finance gives none (a salesman reads those without a
        salesperson), so reading the record is not enough: the right in the invoice's company decides.
        """
        try:
            invoice = get_record('account.move', invoice_id)
        except AccessError:
            try:
                invoice = request.env['liwan.payments.service']._liwan_system_admin_invoice(invoice_id)
            except AccessError:
                # A caller who cannot even read the setting is refused like any other without invoice access.
                invoice = None
        if invoice is None or (invoice and not holds_link_authority(request.env['liwan.access.service'], invoice.company_id)):
            raise ApiError(
                403, 'link_access_required',
                f"creating a payment link needs the {INVOICES_READ} capability, or the company setting that lets a system administrator create links",
                details={'capability': INVOICES_READ},
            )
        if not invoice:
            raise MissingError(request.env._("Record does not exist"))
        return invoice
