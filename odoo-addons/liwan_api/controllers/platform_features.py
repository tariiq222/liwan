# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import api_handler, require_capabilities
from odoo.addons.liwan_api.serializers.platform_features import dump_features


class PlatformFeaturesController(http.Controller):

    @http.route('/api/v1/platform/features', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    def platform_features(self):
        require_capabilities(*request.env['liwan.feature.registry']._liwan_registry_reader_capabilities(), match='any')
        items = dump_features(request.env['liwan.feature.registry'])
        return {'items': items, 'total': len(items)}
