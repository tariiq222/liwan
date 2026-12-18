# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""/api/v1/hr/expenses/claims: an employee's expense claims, from draft to the manager's or the process's decision.

A claim is read through the caller's record rules: the claimant reads their own, a manager their reports' submitted
claims, the approvers every submitted one. The finance bridge adds posting and payment on its own routes.
"""
from odoo import http
from odoo.exceptions import MissingError
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    error_response,
    parse_page,
    parse_positive_int,
    requires_capability,
    requires_feature,
    serves_own_data,
)
from odoo.addons.liwan_approval_service.models.operation_request import (
    OperationExecutionError,
)
from odoo.addons.liwan_hr.controllers.common import asks_for_own_data, own_employee
from odoo.addons.liwan_hr.serializers.expenses.claim import (
    dump_claim,
    dump_claim_summary,
)
from odoo.addons.liwan_hr.serializers.expenses.claim_write import (
    parse_claim_create,
    parse_claim_decision,
    parse_claim_patch,
    parse_claim_refuse,
)
from odoo.addons.liwan_hr.serializers.warnings.warning import parse_revision_only

CLAIM = 'liwan.hr.expense.claim'
FEATURES = ('hr.enabled', 'hr.expenses')
READERS = ('hr.expenses.submit', 'hr.expenses.approve', 'hr.expenses.post', 'hr.custody.manage')
DECIDERS = ('hr.expenses.submit', 'hr.expenses.approve')


def find_claim(claim_id):
    """A claim of the current company the caller's record rules show → 404 otherwise (never a 403)."""
    claim = request.env[CLAIM].search([('id', '=', claim_id), ('company_id', '=', request.env.company.id)], limit=1)
    if not claim:
        raise MissingError(request.env._('liwan.hr.expense.claim %(id)s does not exist', id=claim_id))
    return claim


def _state_filter(value):
    if value in (None, ''):
        return None
    states = request.env[CLAIM]._fields['state'].get_values(request.env)
    if value not in states:
        raise ApiError(422, 'invalid', f"state must be one of {', '.join(states)}", field='state')
    return value


class HrExpenseClaimController(http.Controller):

    @http.route('/api/v1/hr/expenses/claims', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @serves_own_data(asks_for_own_data)
    @requires_feature(*FEATURES, operation='read')
    @requires_capability(*READERS, match='any')
    def list_claims(self, **_):
        args = request.httprequest.args
        limit, offset = parse_page(args)
        domain = [('company_id', '=', request.env.company.id)]
        state = _state_filter(args.get('state'))
        if state:
            domain.append(('state', '=', state))
        if args.get('employee_id'):
            domain.append(('employee_id', '=', parse_positive_int(args['employee_id'], 'employee_id')))
        if asks_for_own_data(args):
            domain.append(('employee_user_id', '=', request.env.uid))
        Claim = request.env[CLAIM]
        rows = Claim.search(domain, limit=limit, offset=offset)
        return {'items': [dump_claim_summary(row) for row in rows], 'total': Claim.search_count(domain)}

    @http.route('/api/v1/hr/expenses/claims', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(*FEATURES, operation='write')
    @requires_capability('hr.expenses.submit')
    def create_claim(self, **payload):
        vals = parse_claim_create(payload)
        employee = own_employee(required=True)
        claim = request.env[CLAIM].action_create({**vals, 'employee_id': employee.id})
        return request.make_json_response(dump_claim(claim), status=201)

    @http.route('/api/v1/hr/expenses/claims/<int:claim_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature(*FEATURES, operation='read')
    @requires_capability(*READERS, match='any')
    def get_claim(self, claim_id, **_):
        return dump_claim(find_claim(claim_id))

    @http.route('/api/v1/hr/expenses/claims/<int:claim_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature(*FEATURES, operation='write')
    @requires_capability('hr.expenses.submit')
    def patch_claim(self, claim_id, **payload):
        revision, vals = parse_claim_patch(payload)
        return dump_claim(find_claim(claim_id).action_edit(revision, vals))

    @http.route('/api/v1/hr/expenses/claims/<int:claim_id>/submit', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(*FEATURES, operation='write')
    @requires_capability('hr.expenses.submit')
    def submit_claim(self, claim_id, **payload):
        return dump_claim(find_claim(claim_id).action_submit(parse_revision_only(payload)))

    @http.route('/api/v1/hr/expenses/claims/<int:claim_id>/withdraw', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(*FEATURES, operation='write')
    @requires_capability('hr.expenses.submit')
    def withdraw_claim(self, claim_id, **payload):
        return dump_claim(find_claim(claim_id).action_withdraw(parse_revision_only(payload)))

    @http.route('/api/v1/hr/expenses/claims/<int:claim_id>/cancel', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(*FEATURES, operation='write')
    @requires_capability('hr.expenses.submit')
    def cancel_claim(self, claim_id, **payload):
        return dump_claim(find_claim(claim_id).action_cancel(parse_revision_only(payload)))

    @http.route('/api/v1/hr/expenses/claims/<int:claim_id>/approve', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(*FEATURES, operation='write')
    @requires_capability(*DECIDERS, match='any')
    def approve_claim(self, claim_id, **payload):
        return dump_claim(find_claim(claim_id).action_approve(parse_revision_only(payload)))

    @http.route('/api/v1/hr/expenses/claims/<int:claim_id>/refuse', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(*FEATURES, operation='write')
    @requires_capability(*DECIDERS, match='any')
    def refuse_claim(self, claim_id, **payload):
        revision, reason = parse_claim_refuse(payload)
        return dump_claim(find_claim(claim_id).action_refuse(revision, reason))

    @http.route('/api/v1/hr/expenses/claims/<int:claim_id>/approval', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature(*FEATURES, operation='write')
    @requires_capability(*DECIDERS, match='any')
    def decide_approval(self, claim_id, **payload):
        """A reviewer of the approval process approves or refuses a claim in ``process`` mode through its request."""
        revision, approved, reason = parse_claim_decision(payload)
        claim = find_claim(claim_id)
        try:
            claim.action_decide(revision, approved, reason)
        except OperationExecutionError:
            return error_response(422, 'invalid', request.env._('The request could not be completed; the last approval was not saved.'))
        return dump_claim(claim)
