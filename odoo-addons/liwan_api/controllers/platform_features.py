# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import api_handler, requires_capability
from odoo.addons.liwan_api.serializers.platform_features import dump_features


class PlatformFeaturesController(http.Controller):

    @http.route('/api/v1/platform/features', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_capability('settings.company.read')
    def platform_features(self):
        items = dump_features(request.env['liwan.feature.registry'])
        return {'items': items, 'total': len(items)}
