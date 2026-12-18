# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""/api/v1/hr/expenses/claims/<id>/lines/<id>/attachments: the receipts of an expense line.

A receipt is added and removed by the claimant while the claim is a draft; whoever reads the claim downloads it
through the claim's own route, never through a generic file route.
"""
from odoo import http
from odoo.exceptions import MissingError
from odoo.http import request

from odoo.addons.liwan_api.controllers.attachment_download import (
    download_linked_attachment,
)
from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_api.serializers.attachment import (
    dump_attachment,
    parse_attachment_upload,
)
from odoo.addons.liwan_hr.controllers.expenses.claims import (
    FEATURES,
    READERS,
    find_claim,
)
from odoo.addons.liwan_hr.serializers.expenses.claim import receipts_of, receipts_route

ROUTE = '/api/v1/hr/expenses/claims/<int:claim_id>/lines/<int:line_id>/attachments'


def _line(claim_id, line_id):
    line = find_claim(claim_id).line_ids.filtered(lambda row: row.id == line_id)
    if not line:
        raise MissingError(request.env._('liwan.hr.expense.line %(id)s does not exist', id=line_id))
    return line


def _editable(line):
    """Receipts change only on the caller's own draft: a claim past draft answers 409, someone else's claim 403."""
    claim = line.claim_id
    claim._liwan_require_claimant()
    if claim.state != 'draft':
        raise ApiError(409, 'conflict', 'receipts change only while the claim is a draft')


class HrExpenseReceiptController(http.Controller):

    @http.route(ROUTE, type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(*FEATURES, operation='read')
    @requires_capability(*READERS, match='any')
    def list_receipts(self, claim_id, line_id, **_):
        line = _line(claim_id, line_id)
        route = receipts_route(claim_id, line_id)
        items = [dump_attachment(receipt, route) for receipt in receipts_of(line)[line.id]]
        return {'items': items, 'total': len(items)}

    @http.route(ROUTE, type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(*FEATURES, operation='write')
    @requires_capability('hr.expenses.submit')
    def upload_receipt(self, claim_id, line_id, **payload):
        line = _line(claim_id, line_id)
        _editable(line)
        values = parse_attachment_upload(payload)
        receipt = request.env['ir.attachment'].create({
            'name': values['name'], 'raw': values['raw'], 'mimetype': values['mimetype'], 'public': False,
            'res_model': line._name, 'res_id': line.id, 'type': 'binary',
        })
        return request.make_json_response(dump_attachment(receipt, receipts_route(claim_id, line_id)), status=201)

    @http.route(f'{ROUTE}/<int:attachment_id>/download', type='http', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(*FEATURES, operation='read')
    @requires_capability(*READERS, match='any')
    def download_receipt(self, claim_id, line_id, attachment_id, **_):
        line = _line(claim_id, line_id)
        return download_linked_attachment(receipts_of(line)[line.id], attachment_id)

    @http.route(f'{ROUTE}/<int:attachment_id>', type='json2', auth='user', methods=['DELETE'], readonly=False)
    @api_handler
    @requires_feature(*FEATURES, operation='write')
    @requires_capability('hr.expenses.submit')
    def delete_receipt(self, claim_id, line_id, attachment_id, **_):
        line = _line(claim_id, line_id)
        _editable(line)
        receipt = receipts_of(line)[line.id].filtered(lambda row: row.id == attachment_id)
        if not receipt:
            raise MissingError(request.env._('Attachment %(id)s is not linked to this record', id=attachment_id))
        receipt.unlink()
        return request.make_json_response('', status=204)
