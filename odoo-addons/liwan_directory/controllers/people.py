# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    parse_nonneg_int,
    requires_registered_feature,
)

MAX_LIMIT = 50


class PeopleController(http.Controller):

    @http.route('/api/v1/people', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_registered_feature(
        'liwan.directory', '_liwan_directory_feature_keys',
        keys=('registry:liwan.directory',), operation='read', match='any',
        open_method='_liwan_directory_has_base_consumer',
    )
    def list_people(self, **_):
        # json2 routes do not receive query-string params as kwargs; read them
        # from the raw request.
        args = request.httprequest.args
        limit = max(1, min(parse_nonneg_int(args.get('limit', 20), 'limit'), MAX_LIMIT))
        # The picker of an approver, a reviewer or a sponsor asks for the people who may decide.
        deciders = args.get('deciders')
        if deciders not in (None, '1'):
            raise ApiError(422, 'invalid', "deciders must be '1'", field='deciders')
        # A res.users lookup in the caller's environment, so a person-picking
        # user never traverses an HR employee access policy.
        offset = parse_nonneg_int(args.get('offset', 0), 'offset')
        users = request.env['liwan.directory']._liwan_search_people(
            args.get('q'), limit=limit, offset=offset, deciders=bool(deciders),
        )
        return [{'id': user.id, 'name': user.name, 'user_id': user.id} for user in users]
