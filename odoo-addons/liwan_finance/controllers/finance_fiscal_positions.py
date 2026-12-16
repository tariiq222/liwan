# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.exceptions import MissingError
from odoo.http import request

from .common import list_page, parse_choice, require_capability
from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    requires_feature,
)
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_finance.models.posting_gate import attempt
from odoo.addons.liwan_finance.serializers.common import UNSET
from odoo.addons.liwan_finance.serializers.fiscal_position import (
    dump_fiscal_position_detail,
    dump_fiscal_positions,
    parse_fiscal_position_create,
    parse_fiscal_position_patch,
    parse_fiscal_position_transition,
)


def _readable_positions_domain():
    return request.env['account.fiscal.position']._check_company_domain(request.env.companies)


def _find_fiscal_position(position_id):
    position = request.env['account.fiscal.position'].with_context(active_test=False).search(
        [('id', '=', position_id), *_readable_positions_domain()], limit=1,
    )
    if not position:
        raise MissingError(request.env._('account.fiscal.position %(id)s does not exist', id=position_id))
    return position


def _require_manage_owner(position):
    """Require ``finance.taxes.manage`` in the owning company and forbid mutating ancestor positions from a branch."""
    if position.company_id not in request.env.companies:
        code = 'forbidden'
        raise LiwanAccessRule(code, request.env._('A fiscal position can only be modified from its owning company.'), status=403)
    request.env['liwan.access.service'].with_company(position.company_id)._liwan_require_capability('finance.taxes.manage')


class FinanceFiscalPositionController(http.Controller):

    @http.route('/api/v1/finance/fiscal-positions', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def list_fiscal_positions(self, **_):
        require_capability('finance.taxes.read')
        args = request.httprequest.args
        archived = parse_choice(args.get('archived'), {'true', 'false'}, 'archived') == 'true'
        domain = [*_readable_positions_domain(), ('active', '=', not archived)]
        query = (args.get('q') or '').strip()
        if query:
            domain.append(('name', 'ilike', query))
        return list_page('account.fiscal.position', domain, dump_fiscal_positions)

    @http.route('/api/v1/finance/fiscal-positions/<int:position_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    def get_fiscal_position(self, position_id):
        require_capability('finance.taxes.read')
        return dump_fiscal_position_detail(_find_fiscal_position(position_id))

    @http.route('/api/v1/finance/fiscal-positions', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def create_fiscal_position(self, **payload):
        require_capability('finance.taxes.manage')
        parsed = parse_fiscal_position_create(payload)
        position = attempt(
            lambda: request.env['account.fiscal.position']._liwan_create_fiscal_position(
                parsed['name'], parsed['mappings'],
            ),
        )
        return request.make_json_response(dump_fiscal_position_detail(position), status=201)

    @http.route('/api/v1/finance/fiscal-positions/<int:position_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def patch_fiscal_position(self, position_id, **payload):
        require_capability('finance.taxes.manage')
        position = _find_fiscal_position(position_id)
        _require_manage_owner(position)
        parsed = parse_fiscal_position_patch(payload)
        updated = attempt(
            lambda: position._liwan_update_fiscal_position(
                parsed['revision'],
                name=parsed.get('name', UNSET),
                mappings=parsed.get('mappings', UNSET),
            ),
        )
        return dump_fiscal_position_detail(updated)

    @http.route('/api/v1/finance/fiscal-positions/<int:position_id>/archive', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def archive_fiscal_position(self, position_id, **payload):
        require_capability('finance.taxes.manage')
        position = _find_fiscal_position(position_id)
        _require_manage_owner(position)
        parsed = parse_fiscal_position_transition(payload)
        archived = attempt(lambda: position._liwan_archive_fiscal_position(parsed['revision']))
        return dump_fiscal_position_detail(archived)

    @http.route('/api/v1/finance/fiscal-positions/<int:position_id>/unarchive', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    def unarchive_fiscal_position(self, position_id, **payload):
        require_capability('finance.taxes.manage')
        position = _find_fiscal_position(position_id)
        _require_manage_owner(position)
        parsed = parse_fiscal_position_transition(payload)
        restored = attempt(lambda: position._liwan_unarchive_fiscal_position(parsed['revision']))
        return dump_fiscal_position_detail(restored)
