# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""/api/v1/hr/expenses/custody: money the company hands an employee to spend for it.

HR drafts, edits and cancels a custody; the finance bridge adds issue, return and close. Every route answers 409
`custody_off` while the company has custody off, except the list, which answers an empty page (the settings tell
a client why). A custody is read through the caller's record rules: an employee
reads their own, a manager their reports', the custody and expense capability holders the company's.
"""
from odoo import http
from odoo.exceptions import MissingError
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    parse_page,
    parse_positive_int,
    require_capabilities,
    requires_capability,
    requires_feature,
    serves_own_data,
)
from odoo.addons.liwan_hr.controllers.common import asks_for_own_data
from odoo.addons.liwan_hr.serializers.expenses.custody import (
    dump_custody,
    parse_custody_create,
    parse_custody_patch,
)
from odoo.addons.liwan_hr.serializers.warnings.warning import parse_revision_only

CUSTODY = 'liwan.hr.custody'


def find_custody(custody_id):
    """A custody of the current company the caller's record rules show → 404 otherwise (never a 403)."""
    custody = request.env[CUSTODY].search([('id', '=', custody_id), ('company_id', '=', request.env.company.id)], limit=1)
    if not custody:
        raise MissingError(request.env._('liwan.hr.custody %(id)s does not exist', id=custody_id))
    return custody


def custody_to_decide(custody_id, keys):
    """The custody of a step (issue, return, close) that the customer's own holders of all ``keys`` decide.

    The decider rule is asked before the capabilities, so vendor support meets its own reason even where it lacks one.
    """
    request.env['liwan.access.service']._liwan_require_decider()
    require_capabilities(*keys)
    return find_custody(custody_id)


def _state_filter(value):
    if value in (None, ''):
        return None
    states = request.env[CUSTODY]._fields['state'].get_values(request.env)
    if value not in states:
        raise ApiError(422, 'invalid', f"state must be one of {', '.join(states)}", field='state')
    return value


class HrCustodyController(http.Controller):

    @http.route('/api/v1/hr/expenses/custody', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @serves_own_data(asks_for_own_data)
    @requires_feature('hr.enabled', 'hr.expenses', 'hr.custody', operation='read')
    @requires_capability(
        'hr.expenses.submit', 'hr.expenses.approve', 'hr.expenses.post', 'hr.custody.manage', match='any',
    )
    def list_custody(self, **_):
        Custody = request.env[CUSTODY]
        if not Custody._liwan_is_on():
            return {'items': [], 'total': 0}
        args = request.httprequest.args
        limit, offset = parse_page(args)
        domain = [('company_id', '=', request.env.company.id)]
        state = _state_filter(args.get('state'))
        if state:
            domain.append(('state', '=', state))
        if args.get('employee_id'):
            domain.append(('employee_id', '=', parse_positive_int(args['employee_id'], 'employee_id')))
        if args.get('mine') == '1':
            domain.append(('employee_user_id', '=', request.env.uid))
        rows = Custody.search(domain, limit=limit, offset=offset)
        return {'items': [dump_custody(row) for row in rows], 'total': Custody.search_count(domain)}

    @http.route('/api/v1/hr/expenses/custody', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('hr.enabled', 'hr.expenses', 'hr.custody', operation='write')
    @requires_capability('hr.custody.manage')
    def create_custody(self, **payload):
        request.env[CUSTODY]._liwan_require_on()
        vals = parse_custody_create(payload)
        employee = request.env['hr.employee'].search([
            ('id', '=', vals['employee_id']), ('company_id', '=', request.env.company.id),
        ], limit=1)
        if not employee:
            raise ApiError(422, 'invalid', 'employee_id does not reference an employee of the current company', field='employee_id')
        return request.make_json_response(dump_custody(request.env[CUSTODY].action_create(vals)), status=201)

    @http.route('/api/v1/hr/expenses/custody/<int:custody_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('hr.enabled', 'hr.expenses', 'hr.custody', operation='read')
    @requires_capability(
        'hr.expenses.submit', 'hr.expenses.approve', 'hr.expenses.post', 'hr.custody.manage', match='any',
    )
    def get_custody(self, custody_id, **_):
        request.env[CUSTODY]._liwan_require_on()
        return dump_custody(find_custody(custody_id))

    @http.route('/api/v1/hr/expenses/custody/<int:custody_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('hr.enabled', 'hr.expenses', 'hr.custody', operation='write')
    @requires_capability('hr.custody.manage')
    def patch_custody(self, custody_id, **payload):
        request.env[CUSTODY]._liwan_require_on()
        revision, vals = parse_custody_patch(payload)
        return dump_custody(find_custody(custody_id).action_edit(revision, vals))

    @http.route(
        '/api/v1/hr/expenses/custody/<int:custody_id>/cancel', type='json2', auth='user', methods=['POST'],
        readonly=False,
    )
    @api_handler
    @requires_feature('hr.enabled', 'hr.expenses', 'hr.custody', operation='write')
    @requires_capability('hr.custody.manage')
    def cancel_custody(self, custody_id, **payload):
        request.env[CUSTODY]._liwan_require_on()
        revision = parse_revision_only(payload)
        return dump_custody(find_custody(custody_id).action_cancel(revision))
