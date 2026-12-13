# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from .telephony_session import _user_extension
from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_telephony.models.feature_registry import EVENTS_FEATURE
from odoo.addons.liwan_telephony.serializers.telephony_routing import dump_my_routing


def owned_extension():
    extension = _user_extension()
    if not extension:
        raise ApiError(404, 'not_found', request.env._('This user has no extension in the current company.'))
    return extension


class TelephonyRoutingController(http.Controller):
    @http.route('/api/v1/telephony/my-routing', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(EVENTS_FEATURE, operation='read')
    @requires_capability('telephony.use')
    def get_my_routing(self, **_):
        """Null for a user without an extension in the current company."""
        extension = _user_extension()
        return dump_my_routing(extension) if extension else None

    @http.route('/api/v1/telephony/my-routing', type='json2', auth='user', methods=['PATCH'])
    @api_handler
    @requires_feature(EVENTS_FEATURE, operation='write')
    @requires_capability('telephony.use')
    def patch_my_routing(self, **payload):
        extension = owned_extension()
        extension._liwan_set_routing(payload)
        return dump_my_routing(extension)
