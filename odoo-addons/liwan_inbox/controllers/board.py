# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""/api/v1/inbox/board/layout: where the company placed the nodes of the auto-reply board. Layout only."""
import re

from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    parse_positive_int,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_inbox.controllers.automation_parsing import parse_int
from odoo.addons.liwan_inbox.controllers.helpers import (
    check_fields,
    holds,
    no_content,
    reject,
)
from odoo.addons.liwan_inbox.controllers.reply_parsing import parse_list, parse_object
from odoo.addons.liwan_inbox.models.access_service import (
    MANAGE_AUTOMATION,
    MANAGE_CHANNELS,
    MANAGE_SETTINGS,
)
from odoo.addons.liwan_inbox.models.board_node import MAX_COORDINATE, NODE_KEY_PATTERN
from odoo.addons.liwan_inbox.serializers.board import dump_board_node

LAYOUT = '/api/v1/inbox/board/layout'
NODE_FIELDS = ('key', 'rule_id', 'x', 'y')
MAX_PATCH_NODES = 100


def require_manager():
    """403 unless the caller holds a manage capability in the working company, whose layout every route serves.

    The route gate admits a session whose grant is in a branch only.
    """
    if not any(holds(capability, request.env.company) for capability in (MANAGE_AUTOMATION, MANAGE_SETTINGS, MANAGE_CHANNELS)):
        raise ApiError(403, 'forbidden', 'a manage capability of the inbox is required in the current company')


def parse_node(value):
    """((key, rule id), (x, y)) of one InboxBoardNode."""
    node = parse_object(value, 'nodes', NODE_FIELDS, NODE_FIELDS)
    key, rule_id = node['key'], node['rule_id']
    if (key is None) == (rule_id is None):
        reject('a node has either a key or a rule_id', 'nodes')
    if key is None:
        rule_id = parse_positive_int(rule_id, 'rule_id')
    elif not isinstance(key, str) or not re.fullmatch(NODE_KEY_PATTERN, key):
        reject('key must be 1 to 32 lowercase letters, digits or underscores, starting with a letter', 'key')
    x, y = (parse_int(node[axis], axis, -MAX_COORDINATE, MAX_COORDINATE) for axis in ('x', 'y'))
    return (key, rule_id), (x, y)


def check_rules(rule_ids):
    """422 unless each id is a rule of the current company the caller can read: a hidden rule answers like a missing one."""
    Rule = request.env['liwan.inbox.rule'].with_context(active_test=False)
    domain = [('id', 'in', list(rule_ids)), ('company_id', '=', request.env.company.id)]
    if rule_ids and (not Rule.has_access('read') or Rule.search_count(domain) != len(rule_ids)):
        reject('rule_id names a rule that does not exist', 'rule_id')


def dump_layout():
    nodes = request.env['liwan.inbox.board.node']._liwan_layout()
    return {'items': [dump_board_node(node) for node in nodes], 'total': len(nodes)}


class BoardController(http.Controller):

    @http.route(LAYOUT, type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inbox.enabled', operation='read')
    @requires_capability(MANAGE_AUTOMATION, MANAGE_SETTINGS, MANAGE_CHANNELS, match='any')
    def get_layout(self, **_):
        require_manager()
        return dump_layout()

    @http.route(LAYOUT, type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('inbox.enabled', operation='write')
    @requires_capability(MANAGE_AUTOMATION, MANAGE_SETTINGS, MANAGE_CHANNELS, match='any')
    def patch_layout(self, **payload):
        """Move the named nodes only; answers the whole layout."""
        require_manager()
        check_fields(payload, {'nodes'}, required=('nodes',))
        points = dict(parse_node(node) for node in parse_list(payload['nodes'], 'nodes', 1, MAX_PATCH_NODES))
        check_rules({rule_id for _key, rule_id in points if rule_id})
        request.env['liwan.inbox.board.node']._liwan_place(points)
        return dump_layout()

    @http.route(LAYOUT, type='json2', auth='user', methods=['DELETE'], readonly=False)
    @api_handler
    @requires_feature('inbox.enabled', operation='write')
    @requires_capability(MANAGE_AUTOMATION, MANAGE_SETTINGS, MANAGE_CHANNELS, match='any')
    def delete_layout(self, **_):
        """Back to the automatic arrangement."""
        require_manager()
        request.env['liwan.inbox.board.node']._liwan_layout().unlink()
        return no_content()
