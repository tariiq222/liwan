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
    SETTINGS_MANAGE,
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

    One link shows the invoices of the root company and all its active branches, so whoever is told its address holds the right in
    the root company and in every active branch. The right in the root company alone tells whether a link is issued, without
    its address, and revokes it. A session may work in any company where the caller manages links; a branch's own session does
    not know a role the branch only inherits, so whoever holds no other is judged while working in the root company. The work
    runs in the root company's environment.
    """

    @http.route('/api/v1/payments/statements/<int:customer_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(FEATURE, operation='read')
    @requires_capability(LINKS_MANAGE)
    def get_statement_link(self, customer_id, **_):
        service, customer = self._authorized(customer_id)
        statement = service._liwan_statement_of(customer, service.env.company)
        return self._dump(service, customer, statement, may_issue=self._may_issue())

    @http.route('/api/v1/payments/statements/<int:customer_id>', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(LINKS_MANAGE)
    def issue_statement_link(self, customer_id, **payload):
        reject_unknown_fields(payload, set())
        service, customer = self._authorized(customer_id, issues=True)
        return self._issued(service, customer, service._liwan_statement_issue)

    @http.route('/api/v1/payments/statements/<int:customer_id>/rotate', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(LINKS_MANAGE)
    def rotate_statement_link(self, customer_id, **payload):
        reject_unknown_fields(payload, set())
        service, customer = self._authorized(customer_id, issues=True)
        return self._issued(service, customer, service._liwan_statement_rotate)

    @http.route('/api/v1/payments/statements/<int:customer_id>', type='json2', auth='user', methods=['DELETE'], readonly=False)
    @api_handler
    @requires_feature(FEATURE, operation='write')
    @requires_capability(LINKS_MANAGE)
    def revoke_statement_link(self, customer_id, **payload):
        reject_unknown_fields(payload, set())
        service, customer = self._authorized(customer_id)
        service._liwan_statement_revoke(customer, service.env.company)
        return self._dump(service, customer, None, may_issue=self._may_issue())

    @classmethod
    def _authorized(cls, customer_id, *, issues=False):
        """The payments service in the root company and the customer, for a caller who may manage statement links.

        :param issues: whether the request issues or replaces the link and tells its address, which every branch decides too.
        """
        root = request.env.company.root_id
        if not (cls._may_issue() if issues else cls._holds_authority_in_root(root)):
            raise ApiError(
                403, 'link_access_required',
                f"a statement link shows the root company and every branch: it needs the {INVOICES_READ} capability in each of them, or the setting of that company that lets a system administrator create links",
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

    @classmethod
    def _may_issue(cls):
        """Whether the caller may issue and replace a link, and so be told its address."""
        return request.env['liwan.access.service']._liwan_holds_in_every_branch(cls._holds_authority)

    @classmethod
    def _holds_authority_in_root(cls, root):
        """Whether the caller holds the right in ``root``, read from the root's own session."""
        if root not in request.env.user.company_ids:
            return False
        return cls._holds_authority(request.env['liwan.access.service'].with_company(root), root)

    @staticmethod
    def _holds_authority(access, company):
        """Whether the caller, in the session of ``access``, manages links in ``company`` and reads its invoices, or is a system
        administrator ``company`` lets create links: that setting is each company's own, as for the link of one invoice.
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

    @classmethod
    def _issued(cls, service, customer, issue):
        try:
            statement = issue(customer, service.env.company)
        except StatementOff as error:
            raise ApiError(409, 'statement_off', str(error)) from error
        except StatementConflict as error:
            raise ApiError(409, 'conflict', str(error)) from error
        return cls._dump(service, customer, statement, may_issue=True)

    @staticmethod
    def _dump(service, customer, statement, *, may_issue):
        path = service._liwan_statement_path(statement) if statement and may_issue else None
        return dump_statement_link(customer.id, statement, path, can_issue=may_issue)
