# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.exceptions import MissingError
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_payments.controllers.payer import FEATURE, reject_unknown_fields
from odoo.addons.liwan_payments.models.access_service import (
    INVOICES_READ,
    LINKS_MANAGE,
    SYSTEM_ADMIN,
)
from odoo.addons.liwan_payments.models.statement_service import (
    MAX_RECORD_ID,
    StatementConflict,
    StatementOff,
)
from odoo.addons.liwan_payments.serializers.statement import dump_statement_link


class StatementLinkController(http.Controller):
    """The statement link of a customer, for staff: see it, issue it, replace it, revoke it.

    One link shows the invoices of the root company and all its branches, so the caller's right is checked in the root company
    whatever company the session works in, and the work runs in the root company's environment.
    """

    @http.route('/api/v1/payments/statements/<int:customer_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(FEATURE, operation='read')
    @requires_capability(LINKS_MANAGE)
    def get_statement_link(self, customer_id, **_):
        service, customer = self._authorized(customer_id)
        return self._dump(service, customer, service._liwan_statement_of(customer, service.env.company))

    @http.route('/api/v1/payments/statements/<int:customer_id>', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(LINKS_MANAGE)
    def issue_statement_link(self, customer_id, **payload):
        reject_unknown_fields(payload, set())
        service, customer = self._authorized(customer_id)
        return self._issued(service, customer, service._liwan_statement_issue)

    @http.route('/api/v1/payments/statements/<int:customer_id>/rotate', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(LINKS_MANAGE)
    def rotate_statement_link(self, customer_id, **payload):
        reject_unknown_fields(payload, set())
        service, customer = self._authorized(customer_id)
        return self._issued(service, customer, service._liwan_statement_rotate)

    @http.route('/api/v1/payments/statements/<int:customer_id>', type='json2', auth='user', methods=['DELETE'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(LINKS_MANAGE)
    def revoke_statement_link(self, customer_id, **payload):
        reject_unknown_fields(payload, set())
        service, customer = self._authorized(customer_id)
        service._liwan_statement_revoke(customer, service.env.company)
        return dump_statement_link(customer.id, None, None)

    @classmethod
    def _authorized(cls, customer_id):
        """The payments service in the root company, for a caller who may manage statement links there, and the customer."""
        root = request.env.company.root_id
        if not cls._holds_authority(root):
            raise ApiError(
                403, 'link_access_required',
                f"a statement link needs the {INVOICES_READ} capability in the root company, or its setting that lets a system administrator create links",
                details={'capability': INVOICES_READ},
            )
        service = request.env['liwan.payments.service'].with_company(root)
        customer = service.env['res.partner']
        if customer_id <= MAX_RECORD_ID:
            # Searched, so a customer the record rules hide is not found, like a missing one.
            customer = customer.with_context(active_test=False).search([('id', '=', customer_id)])
        if not customer:
            raise MissingError(request.env._("Record does not exist"))
        if customer != customer.commercial_partner_id:
            raise ApiError(422, 'contact_has_no_statement', "a contact of a customer has no statement of its own; use the customer's")
        return service, customer

    @staticmethod
    def _holds_authority(root):
        """Whether the caller manages links in ``root`` and reads its invoices, or is a system administrator the company lets create links.

        The root's grants are read from the root's own session, so a right held in a branch alone never counts.
        """
        user = request.env.user
        if root not in user.company_ids:
            return False
        access = request.env['liwan.access.service'].with_company(root)

        def holds(key):
            return access._liwan_has_capability(user, key, company=root)
        if not holds(LINKS_MANAGE):
            return False
        # The capability first: only a settings manager, as a system administrator is, may read the settings row.
        return holds(INVOICES_READ) or (
            holds(SYSTEM_ADMIN) and access.env['liwan.payments.settings']._liwan_system_admin_links(root)
        )

    @classmethod
    def _issued(cls, service, customer, issue):
        try:
            statement = issue(customer, service.env.company)
        except StatementOff as error:
            raise ApiError(409, 'statement_off', str(error)) from error
        except StatementConflict as error:
            raise ApiError(409, 'conflict', str(error)) from error
        return cls._dump(service, customer, statement)

    @staticmethod
    def _dump(service, customer, statement):
        return dump_statement_link(customer.id, statement, service._liwan_statement_path(statement) if statement else None)
