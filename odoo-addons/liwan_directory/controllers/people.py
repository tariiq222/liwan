# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    parse_nonneg_int,
    parse_positive_int,
    requires_registered_feature,
)
from odoo.addons.liwan_api.serializers.common import person_ref

MAX_LIMIT = 50
# Odoo's Id field is an int4, including res.users.id.
MAX_USER_ID = 2_147_483_647


def _parse_user_id(value):
    value = value.lstrip('0') or '0'
    if len(value) <= len(str(MAX_USER_ID)):
        user_id = parse_positive_int(value, 'user_id')
        if user_id <= MAX_USER_ID:
            return user_id
    raise ApiError(422, 'invalid', 'user_id must be a positive record id', field='user_id')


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
        # A res.users lookup in the caller's environment, so a person-picking
        # user never traverses an HR employee access policy.
        offset = parse_nonneg_int(args.get('offset', 0), 'offset')
        user_id = _parse_user_id(args['user_id']) if 'user_id' in args else None
        users = request.env['liwan.directory']._liwan_search_people(args.get('q'), limit=limit, offset=offset, user_id=user_id)
        return [person_ref(user) for user in users]
