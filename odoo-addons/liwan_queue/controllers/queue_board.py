# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_queue.controllers.queue_tickets import caller_capabilities
from odoo.addons.liwan_queue.models.access_service import BOARD_READ
from odoo.addons.liwan_queue.serializers.queue_board import dump_board


class QueueBoardController(http.Controller):

    @http.route('/api/v1/queue/board', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('queue.enabled', operation='read')
    @requires_capability(BOARD_READ)
    def get_board(self, **_):
        # The capability must be held in the working company, whose board is read, not only in a branch of it.
        request.env['liwan.access.service']._liwan_require_capability(BOARD_READ)
        board = request.env['liwan.queue.board']._liwan_board(request.env.company, request.env.user)
        return dump_board(board, caller_capabilities())
