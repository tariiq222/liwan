# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from .common import require_finance_module
from .finance_entries import _find_entry
from .finance_invoices import _find_invoice
from .finance_payments import _find_payment
from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    error_response,
    parse_positive_int,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_approval_service.models.operation_request import (
    OperationExecutionError,
)
from odoo.addons.liwan_approval_service.serializers.operations import dump_process
from odoo.addons.liwan_finance.models.finance_approval_process import can_read_kind
from odoo.addons.liwan_finance.models.ir_rule_finance_approval import PREFIX
from odoo.addons.liwan_finance.serializers.approval import dump_approval, dump_binding
from odoo.addons.liwan_finance.serializers.entry import dump_entry_detail
from odoo.addons.liwan_finance.serializers.invoice import dump_invoice_detail
from odoo.addons.liwan_finance.serializers.payment import dump_payment


def _validate(payload, required, optional=()):
    unknown = set(payload) - set(required) - set(optional)
    missing = set(required) - set(payload)
    if unknown or missing:
        raise ApiError(422, 'invalid', 'Invalid approval fields.', field=sorted(unknown or missing)[0])
    for field in ('request_id', 'process_id', 'revision', 'document_revision'):
        if field in payload and (type(payload[field]) is not int or payload[field] < int(field.endswith('_id'))):
            raise ApiError(422, 'invalid', 'Invalid identifier or revision.', field=field)


def _approval(doc, dump, action=None, payload=None):
    kind = doc._liwan_posting_kind()
    if not kind.policy or not can_read_kind(doc.env, doc.env.user, doc.company_id, kind):
        raise ApiError(404, 'not_found', 'Approval target is unavailable.')
    if doc._name == 'account.payment' and doc.liwan_is_cheque:
        require_finance_module('cheques', doc.company_id)
    require_finance_module('approvals', doc.company_id)
    if not action:
        return dump_approval(doc, detail=True)
    requests = doc.env['liwan.operation.request']
    if action == 'submit':
        _validate(payload, ('document_revision',))
        requests._liwan_submit_finance(doc, payload['document_revision'])
        return request.make_json_response(dump(doc), status=201)
    extra = {'approve': (), 'reject': ('comment',), 'withdraw': ('reason',)}[action]
    _validate(payload, ('request_id', 'revision', *extra), optional=('comment',) if action == 'approve' else ())
    try:
        requests.browse(payload['request_id'])._liwan_finance_decide(
            doc, action, payload['revision'], payload.get('reason', payload.get('comment', '')),
        )
    except OperationExecutionError:
        return error_response(422, 'execution_failed', request.env._('The approval could not be completed. No decision was saved.'))
    return dump(doc)


class FinanceApprovalController(http.Controller):

    @http.route('/api/v1/finance/invoices/<int:invoice_id>/approval', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    @requires_capability('finance.invoices.read')
    def invoice_approval(self, invoice_id, **_):
        return _approval(_find_invoice(invoice_id, receipts=False), dump_invoice_detail)

    @http.route('/api/v1/finance/invoices/<int:invoice_id>/approval/submit', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.invoices.read', 'finance.invoices.manage')
    def invoice_submit(self, invoice_id, **payload):
        return _approval(_find_invoice(invoice_id, writable=True), dump_invoice_detail, 'submit', payload)

    @http.route('/api/v1/finance/invoices/<int:invoice_id>/approval/approve', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.invoices.read', 'finance.approvals.review')
    def invoice_approve(self, invoice_id, **payload):
        return _approval(_find_invoice(invoice_id, writable=True), dump_invoice_detail, 'approve', payload)

    @http.route('/api/v1/finance/invoices/<int:invoice_id>/approval/reject', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.invoices.read', 'finance.approvals.review')
    def invoice_reject(self, invoice_id, **payload):
        return _approval(_find_invoice(invoice_id, writable=True), dump_invoice_detail, 'reject', payload)

    @http.route('/api/v1/finance/invoices/<int:invoice_id>/approval/withdraw', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.invoices.read', 'finance.invoices.manage')
    def invoice_withdraw(self, invoice_id, **payload):
        return _approval(_find_invoice(invoice_id, writable=True), dump_invoice_detail, 'withdraw', payload)

    @http.route('/api/v1/finance/entries/<int:entry_id>/approval', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    @requires_capability('finance.entries.read')
    def entry_approval(self, entry_id, **_):
        return _approval(_find_entry(entry_id), dump_entry_detail)

    @http.route('/api/v1/finance/entries/<int:entry_id>/approval/submit', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.entries.read', 'finance.entries.manage')
    def entry_submit(self, entry_id, **payload):
        return _approval(_find_entry(entry_id), dump_entry_detail, 'submit', payload)

    @http.route('/api/v1/finance/entries/<int:entry_id>/approval/approve', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.entries.read', 'finance.approvals.review')
    def entry_approve(self, entry_id, **payload):
        return _approval(_find_entry(entry_id), dump_entry_detail, 'approve', payload)

    @http.route('/api/v1/finance/entries/<int:entry_id>/approval/reject', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.entries.read', 'finance.approvals.review')
    def entry_reject(self, entry_id, **payload):
        return _approval(_find_entry(entry_id), dump_entry_detail, 'reject', payload)

    @http.route('/api/v1/finance/entries/<int:entry_id>/approval/withdraw', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.entries.read', 'finance.entries.manage')
    def entry_withdraw(self, entry_id, **payload):
        return _approval(_find_entry(entry_id), dump_entry_detail, 'withdraw', payload)

    @http.route('/api/v1/finance/payments/<int:payment_id>/approval', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    @requires_capability('finance.payments.read')
    def payment_approval(self, payment_id, **_):
        return _approval(_find_payment(payment_id), dump_payment)

    @http.route('/api/v1/finance/payments/<int:payment_id>/approval/submit', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.payments.read', 'finance.payments.manage')
    def payment_submit(self, payment_id, **payload):
        return _approval(_find_payment(payment_id), dump_payment, 'submit', payload)

    @http.route('/api/v1/finance/payments/<int:payment_id>/approval/approve', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.payments.read', 'finance.approvals.review')
    def payment_approve(self, payment_id, **payload):
        return _approval(_find_payment(payment_id), dump_payment, 'approve', payload)

    @http.route('/api/v1/finance/payments/<int:payment_id>/approval/reject', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.payments.read', 'finance.approvals.review')
    def payment_reject(self, payment_id, **payload):
        return _approval(_find_payment(payment_id), dump_payment, 'reject', payload)

    @http.route('/api/v1/finance/payments/<int:payment_id>/approval/withdraw', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.payments.read', 'finance.payments.manage')
    def payment_withdraw(self, payment_id, **payload):
        return _approval(_find_payment(payment_id), dump_payment, 'withdraw', payload)

    @http.route('/api/v1/finance/approval-processes/<string:kind>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    @requires_capability('finance.setup.read')
    def binding(self, kind, **_):
        return dump_binding(request.env, kind)

    @http.route('/api/v1/finance/approval-processes/<string:kind>/default', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.setup.manage')
    def default(self, kind, **payload):
        _validate(payload, ('revision',))
        request.env['liwan.operation.process']._liwan_default_process(kind, payload['revision'])
        return request.make_json_response(dump_binding(request.env, kind), status=201)

    @http.route('/api/v1/finance/approval-processes/<string:kind>/editor', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    @requires_capability('finance.setup.manage')
    def editor(self, kind, **_):
        processes = request.env['liwan.operation.process']
        processes._liwan_finance_settings(kind, manage=True)
        process_id = parse_positive_int(request.httprequest.args.get('process_id'), 'process_id')
        return dump_process(processes._liwan_finance_process(kind, process_id))

    @http.route('/api/v1/finance/approval-processes/<string:kind>/editor/resolvers', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('finance.enabled', operation='read')
    @requires_capability('finance.setup.manage')
    def resolvers(self, kind, **_):
        processes = request.env['liwan.operation.process']
        processes._liwan_finance_settings(kind, manage=True)
        items = [{'key': row['key'], 'label': row['label']} for row in processes._operations_reviewer_resolvers(PREFIX + kind)]
        return {'items': items, 'total': len(items)}

    @http.route('/api/v1/finance/approval-processes/<string:kind>/editor', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.setup.manage')
    def edit(self, kind, **payload):
        _validate(payload, ('process_id', 'revision', 'name', 'steps'), ('description', 'stage_approval_mode'))
        steps = payload['steps']
        if not isinstance(steps, list) or any(not isinstance(step, dict) or not isinstance(step.get('reviewer_ids'), list) for step in steps):
            raise ApiError(422, 'invalid', 'Invalid approval stages.', field='steps')
        if 'stage_approval_mode' in payload and payload['stage_approval_mode'] not in ('single', 'per_stage'):
            raise ApiError(422, 'invalid', 'Invalid stage approval mode.', field='stage_approval_mode')
        return dump_process(request.env['liwan.operation.process']._liwan_edit_process(kind, **payload))

    @http.route('/api/v1/finance/approval-processes/<string:kind>/<int:process_id>', type='json2', auth='user', methods=['DELETE'], readonly=False)
    @api_handler
    @requires_feature('finance.enabled', operation='write')
    @requires_capability('finance.setup.manage')
    def archive(self, kind, process_id, **payload):
        _validate(payload, ('revision',))
        request.env['liwan.operation.process']._liwan_archive_process(kind, process_id, payload['revision'])
        return dump_binding(request.env, kind)
