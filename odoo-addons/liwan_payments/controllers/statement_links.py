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

    One link shows the invoices of the root company and all its branches, so whoever is told its address holds the right in
    the root company and in every active branch, whatever company the session works in. Revoking tells no address and needs
    the right in the root company alone. The work runs in the root company's environment.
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
        service, customer = self._authorized(customer_id, tells_address=False)
        service._liwan_statement_revoke(customer, service.env.company)
        return dump_statement_link(customer.id, None, None)

    @classmethod
    def _authorized(cls, customer_id, *, tells_address=True):
        """The payments service in the root company and the customer, for a caller who may manage statement links.

        :param tells_address: whether the answer may hold the link's address, which every branch then decides too.
        """
        root = request.env.company.root_id
        if not cls._holds_authority(root, root) or (tells_address and not cls._holds_authority_in_branches(root)):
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
    def _holds_authority_in_branches(cls, root):
        """Whether the caller, a member of ``root``, holds the authority in every active branch below it.

        A branch the caller is no member of refuses too. A right in a branch counts when the branch policy gives it in a
        session of the branch itself (a role held there, in every mode) or of a company above it (an inherited role).
        """
        access = request.env['liwan.access.service'].with_company(root)
        companies = access._liwan_descendant_memberships() | root
        return companies._all_branches_selected() and all(
            any(cls._holds_authority(company, session) for session in company.parent_ids & companies)
            for company in companies - root
        )

    @staticmethod
    def _holds_authority(company, session):
        """Whether the caller, working in ``session``, manages links in ``company`` and reads its invoices, or is a system
        administrator ``company`` lets create links: that setting is each company's own, as for the link of one invoice.
        """
        user = request.env.user
        if session not in user.company_ids:
            return False
        access = request.env['liwan.access.service'].with_context(allowed_company_ids=(session | company).ids)

        def holds(key):
            return access._liwan_has_capability(user, key, company=company)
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
        return cls._dump(service, customer, statement)

    @staticmethod
    def _dump(service, customer, statement):
        return dump_statement_link(customer.id, statement, service._liwan_statement_path(statement) if statement else None)
