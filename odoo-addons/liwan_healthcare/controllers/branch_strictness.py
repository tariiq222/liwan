# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.access_admin import require_exact
from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    requires_capability,
    requires_feature,
)


class HealthcareBranchStrictnessController(http.Controller):
    """«Stricter than the general policy» for the application and for its clinical content: their roles are never inherited
    into branches."""

    @http.route('/api/v1/healthcare/branch-strictness', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('healthcare.enabled', operation='read')
    @requires_capability('healthcare.settings.manage')
    def get_healthcare_strictness(self, **_):
        return request.env['liwan.access.service']._liwan_branch_strict_state('healthcare')

    @http.route('/api/v1/healthcare/branch-strictness', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('healthcare.enabled', operation='write')
    @requires_capability('healthcare.settings.manage')
    def patch_healthcare_strictness(self, **payload):
        require_exact(payload, {'enabled'}, {'enabled'})
        return request.env['liwan.access.service']._liwan_set_branch_strict('healthcare', payload['enabled'])

    @http.route('/api/v1/healthcare/records/branch-strictness', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('healthcare.enabled', operation='read')
    @requires_capability('healthcare.settings.manage')
    def get_records_strictness(self, **_):
        return request.env['liwan.access.service']._liwan_branch_strict_state('healthcare_records')

    @http.route('/api/v1/healthcare/records/branch-strictness', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('healthcare.enabled', operation='write')
    @requires_capability('healthcare.settings.manage')
    def patch_records_strictness(self, **payload):
        require_exact(payload, {'enabled'}, {'enabled'})
        return request.env['liwan.access.service']._liwan_set_branch_strict('healthcare_records', payload['enabled'])
