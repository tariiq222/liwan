# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from .cache import no_store
from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_platform_center.models.feature_registry import (
    PLATFORM_CENTER_FEATURE,
)


class PlatformCenterSupportPrincipalController(http.Controller):

    @http.route('/api/v1/platform-center/support-principal', type='json2', auth='user', methods=['GET'], readonly=False)
    @no_store
    @api_handler
    @requires_feature(PLATFORM_CENTER_FEATURE)
    @requires_capability('platform_center.workspaces.support.enter', 'platform_center.workspaces.read')
    def get_support_principal(self, **values):
        # Neither query parameters nor a JSON body can choose any part of a staff identity.
        if values or request.httprequest.args:
            raise ApiError(422, 'invalid', 'This request accepts no input.')
        if request.session.get('liwan_support_visit'):
            raise ApiError(403, 'forbidden', 'Support principal is unavailable.')
        return request.env['liwan.access.service']._liwan_support_principal()
