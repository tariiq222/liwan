# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The platform center capabilities of the signed-in person (the Platform API names, without the namespace).

The route needs the feature on and at least one platform capability; it answers the ones the caller holds, in the
platform list order. It reads nothing else and calls no control plane.
"""
from odoo import http
from odoo.http import request

from .cache import no_store
from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_platform_center.models.access_service import (
    CAPABILITY_KEYS,
    PLATFORM_CAPABILITY_KEYS,
)
from odoo.addons.liwan_platform_center.models.feature_registry import (
    PLATFORM_CENTER_FEATURE,
)


class PlatformCenterCapabilitiesController(http.Controller):

    @http.route('/api/v1/platform-center/capabilities', type='json2', auth='user', methods=['GET'], readonly=True)
    @no_store
    @api_handler
    @requires_feature(PLATFORM_CENTER_FEATURE, operation='read')
    @requires_capability(*PLATFORM_CAPABILITY_KEYS, match='any')
    def get_capabilities(self, **_):
        service = request.env['liwan.access.service']
        user = request.env.user
        return {
            'capabilities': [name for name, key in CAPABILITY_KEYS.items() if service._liwan_has_capability(user, key)],
            'actor_subject': user.liwan_platform_actor_subject,
            'actor_user_id': user.id,
        }
