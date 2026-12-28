# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from .access_admin import require_exact
from .common import (
    api_handler,
    clear_security_caches_after_commit,
    requires_capability,
)


class SupportAccessController(http.Controller):
    """What the customer allows the vendor support account."""

    @http.route('/api/v1/admin/support-access', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_capability('access.roles.read')
    def support_access(self):
        return request.env['liwan.access.service']._liwan_support_access()

    @http.route('/api/v1/admin/support-access', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_capability('access.users.assign_roles', 'settings.company.manage')
    def update_support_access(self, **payload):
        service = request.env['liwan.access.service']
        service._liwan_require_account_administrator()
        fields = {'support_access_enabled', 'approval_settings', 'expected_version'}
        require_exact(payload, fields, fields)
        result = service._liwan_set_support_access(
            payload['expected_version'], payload['support_access_enabled'], payload['approval_settings'],
        )
        clear_security_caches_after_commit(request.env)
        return result
