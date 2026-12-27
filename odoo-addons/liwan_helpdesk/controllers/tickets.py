# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""``/api/v1/helpdesk/tickets``: the ticket list, one ticket, its transitions and its thread."""
from odoo import http
from odoo.exceptions import MissingError
from odoo.fields import Domain
from odoo.http import request

from odoo.addons.liwan_api.controllers.attachment_download import (
    download_linked_attachment,
)
from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    parse_page,
    parse_positive_int,
    require_capabilities,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_api.serializers.attachment import parse_attachment_upload
from odoo.addons.liwan_api.serializers.common import iso
from odoo.addons.liwan_helpdesk.models.access_service import (
    ASSIGN,
    CLOSE,
    MERGE,
    READ,
    REQUESTS_CREATE,
    REQUESTS_READ,
    WRITE,
)
from odoo.addons.liwan_helpdesk.models.helpdesk_request_type import (
    REQUEST_TYPE_CODES,
)
from odoo.addons.liwan_helpdesk.serializers.ticket import (
    PRIORITIES,
    dump_row,
    dump_ticket,
    parse_comment,
    parse_create,
    parse_update,
)

MAX_QUERY = 200
ATTACHMENT_MODEL = 'helpdesk.ticket'


def service():
    return request.env['liwan.helpdesk.service']


def body(allowed=None):
    payload = request.get_json_data()
    if not isinstance(payload, dict) or (allowed is not None and set(payload) - allowed):
        raise ApiError(422, 'invalid', 'Invalid request fields.')
    return payload


def settings(company):
    return request.env['liwan.helpdesk.settings']._liwan_for(company)


def keys(company):
    """The caller's capability keys in ``company``: the desk role is per company, not per session."""
    return request.env['liwan.access.service']._liwan_capability_keys(request.env.user, company=company)


def is_desk_reader(company=None):
    """Whether the caller holds the desk's ``READ`` capability in ``company``: an agent reads the whole thread and the types.

    The question is asked for the company that owns the record, never for the company the browser has
    active: an agent of one company and a requester of another would otherwise read the other company's
    internal notes, and an agent of the ticket's company would lose them.
    """
    return READ in keys(company or request.env.company)


def thread(ticket):
    """The ticket's thread as this caller may read it: an agent reads the notes, a requester the public replies."""
    return request.env['mail.message']._liwan_ticket_thread(
        ticket, public_only=not is_desk_reader(ticket.company_id))


def detail(ticket):
    """The ticket's detail body, the same shape for a read and for every write.

    A write answers the full detail so the screen can replace its copy at once; the attachments and the customer's link
    belong to it. The link is issued only for whoever may write the ticket, since it is their tool to send, and only
    while the customer page exists: a tenant without the portal (or with it switched off) has no link, and the ticket
    still opens. Vendor support never gets it: whoever holds it replies and closes in the customer's name.
    """
    link = None
    support = request.env['liwan.access.service']._liwan_is_vendor_support(request.env.user)
    if WRITE in keys(ticket.company_id) and not support:
        try:
            link = request.env['liwan.helpdesk.portal']._liwan_link(ticket)
        except MissingError:
            link = None
    return {
        **dump_ticket(ticket, settings(ticket.company_id), is_desk_reader(ticket.company_id), link),
        'attachments': attachments(ticket),
    }


def find(ticket_id, *capabilities):
    """The ticket the caller may read, or the capability the action needs."""
    return service()._liwan_visible(ticket_id, *capabilities)


def find_visible(ticket_id):
    """The ticket inside the caller's visibility, for a route that already gated its own capabilities."""
    return service()._liwan_visible_to(ticket_id)


def list_domain(args):
    """The domain of the list filters; every choice is validated, an unknown value is a 422."""
    domain = []
    state = args.get('state', 'open')
    if state not in ('open', 'closed', 'all'):
        raise ApiError(422, 'invalid', 'Invalid ticket state.', field='state')
    if state != 'all':
        domain.append(('stage_id.closed', '=', state == 'closed'))
    if args.get('team'):
        domain.append(('team_id', '=', parse_positive_int(args['team'], 'team')))
    if args.get('stage'):
        domain.append(('stage_id', '=', parse_positive_int(args['stage'], 'stage')))
    if args.get('category'):
        domain.append(('category_id', '=', parse_positive_int(args['category'], 'category')))
    if args.get('type'):
        domain.append(('type_id', '=', parse_positive_int(args['type'], 'type')))
    if args.get('channel'):
        domain.append(('channel_id', '=', parse_positive_int(args['channel'], 'channel')))
    if args.get('request_type'):
        if args['request_type'] not in REQUEST_TYPE_CODES:
            raise ApiError(422, 'invalid', 'Invalid request type.', field='request_type')
        domain.append(('liwan_request_type', '=', args['request_type']))
    if args.get('tag'):
        domain.append(('tag_ids', 'in', [parse_positive_int(args['tag'], 'tag')]))
    if args.get('priority'):
        if args['priority'] not in PRIORITIES.values():
            raise ApiError(422, 'invalid', 'Invalid priority.', field='priority')
        domain.append(('priority', '=', {name: key for key, name in PRIORITIES.items()}[args['priority']]))
    assignee = args.get('assignee')
    if assignee == 'me':
        domain.append(('user_id', '=', request.env.user.id))
    elif assignee == 'none':
        domain.append(('user_id', '=', False))
    elif assignee:
        domain.append(('user_id', '=', parse_positive_int(assignee, 'assignee')))
    if args.get('sla') == 'overdue':
        domain.append(('sla_expired', '=', True))
    elif args.get('sla'):
        raise ApiError(422, 'invalid', 'Invalid SLA filter.', field='sla')
    if args.get('q'):
        text = args['q'][:MAX_QUERY]
        domain += ['|', '|', ('number', 'ilike', text), ('name', 'ilike', text),
                   ('partner_id.display_name', 'ilike', text)]
    return domain


class HelpdeskTicketsController(http.Controller):

    @http.route('/api/v1/helpdesk/tickets', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('helpdesk.enabled', operation='read')
    @requires_capability(READ, REQUESTS_READ, match='any')
    def list_tickets(self, **_):
        require_capabilities(READ, REQUESTS_READ, match='any')
        args = request.httprequest.args
        limit, offset = parse_page(args)
        domain = Domain.AND([
            request.env['liwan.helpdesk.visibility']._liwan_domain(), Domain(list_domain(args)),
        ])
        model = request.env['helpdesk.ticket']
        tickets = model.search(domain, limit=limit, offset=offset, order='priority desc, create_date desc, id desc')
        rows = [dump_row(ticket, is_desk_reader(ticket.company_id)) for ticket in tickets]
        return {'items': rows, 'total': model.search_count(domain)}

    @http.route('/api/v1/helpdesk/tickets/<int:ticket_id>', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('helpdesk.enabled', operation='read')
    @requires_capability(READ, REQUESTS_READ, match='any')
    def get_ticket(self, ticket_id, **_):
        ticket = find(ticket_id)
        return detail(ticket)

    @http.route('/api/v1/helpdesk/tickets', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('helpdesk.enabled')
    def create_ticket(self, **_):
        require_capabilities(WRITE, REQUESTS_CREATE, match='any')
        values = parse_create(body())
        ticket = service()._liwan_create(values)
        return detail(ticket)

    @http.route('/api/v1/helpdesk/tickets/<int:ticket_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('helpdesk.enabled')
    @requires_capability(READ, REQUESTS_READ, match='any')
    def update_ticket(self, ticket_id, **_):
        ticket = find(ticket_id, READ)
        values = parse_update(body())
        service()._liwan_update(ticket, values)
        return detail(ticket)

    @http.route('/api/v1/helpdesk/tickets/<int:ticket_id>/<string:action>', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('helpdesk.enabled')
    @requires_capability(READ, REQUESTS_READ, match='any')
    def ticket_action(self, ticket_id, action, **_):
        if action == 'assign':
            payload = body({'assignee_id'})
            ticket = find(ticket_id, ASSIGN)
            assignee = payload.get('assignee_id')
            if assignee is not None:
                assignee = parse_positive_int(assignee, 'assignee_id')
            return detail(service()._liwan_assign(ticket, assignee))
        if action == 'stage':
            payload = body({'stage_id'})
            ticket = find(ticket_id, WRITE)
            stage_id = parse_positive_int(payload.get('stage_id'), 'stage_id')
            return detail(service()._liwan_move_stage(ticket, stage_id))
        if action == 'close':
            body(set())
            return detail(service()._liwan_close(find(ticket_id, CLOSE)))
        if action == 'reopen':
            body(set())
            return detail(service()._liwan_reopen(find(ticket_id, CLOSE)))
        raise ApiError(404, 'not_found', 'Unknown ticket action.')

    @http.route('/api/v1/helpdesk/tickets/<int:ticket_id>/merge', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('helpdesk.enabled', 'helpdesk.merge')
    @requires_capability(MERGE)
    def merge_tickets(self, ticket_id, **_):
        payload = body({'source_ids'})
        source_ids = payload.get('source_ids')
        if not isinstance(source_ids, list):
            raise ApiError(422, 'invalid', 'must be a list of ticket ids', field='source_ids')
        target = find(ticket_id, MERGE)
        service()._liwan_merge(target, source_ids)
        return detail(target)

    @http.route('/api/v1/helpdesk/tickets/<int:ticket_id>/messages', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('helpdesk.enabled', operation='read')
    @requires_capability(READ, REQUESTS_READ, match='any')
    def list_messages(self, ticket_id, **_):
        ticket = find(ticket_id, READ, REQUESTS_READ)
        messages = thread(ticket)
        return {'items': dump_thread(messages), 'total': len(messages)}

    @http.route('/api/v1/helpdesk/tickets/<int:ticket_id>/messages', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('helpdesk.enabled')
    @requires_capability(READ, REQUESTS_READ, match='any')
    def post_message(self, ticket_id, **_):
        ticket = find(ticket_id, READ, REQUESTS_READ)
        payload = parse_comment(body())
        service()._liwan_comment(ticket, payload['body'], internal=payload['internal'])
        return {'items': dump_thread(thread(ticket))}

    # ---------------------------------------------------------------- attachments

    @http.route('/api/v1/helpdesk/tickets/<int:ticket_id>/attachments', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('helpdesk.enabled', operation='read')
    @requires_capability(READ, REQUESTS_READ, match='any')
    def list_attachments(self, ticket_id, **_):
        items = attachments(find(ticket_id, READ, REQUESTS_READ))
        return {'items': items, 'total': len(items)}

    @http.route('/api/v1/helpdesk/tickets/<int:ticket_id>/attachments', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('helpdesk.enabled')
    @requires_capability(READ, REQUESTS_READ, match='any')
    def upload_attachment(self, ticket_id, **_):
        ticket = find(ticket_id, READ, REQUESTS_READ)
        service()._liwan_require(WRITE, REQUESTS_CREATE, company=ticket.company_id)
        if WRITE not in keys(ticket.company_id) and ticket.liwan_requester_user_id != request.env.user:
            raise ApiError(403, 'forbidden', 'only the requester may add a file to their request')
        if ticket.stage_id.closed:
            raise ApiError(422, 'invalid', 'the ticket is closed')
        values = parse_attachment_upload(body({'name', 'mimetype', 'data'}))
        request.env['ir.attachment'].create({
            'name': values['name'], 'raw': values['raw'], 'mimetype': values['mimetype'],
            'public': False, 'res_model': ATTACHMENT_MODEL, 'res_id': ticket.id, 'type': 'binary',
        })
        return {'items': attachments(ticket)}

    @http.route('/api/v1/helpdesk/tickets/<int:ticket_id>/attachments/<int:attachment_id>', type='json2', auth='user', methods=['DELETE'], readonly=False)
    @api_handler
    @requires_feature('helpdesk.enabled')
    @requires_capability(READ, REQUESTS_READ, match='any')
    def delete_attachment(self, ticket_id, attachment_id, **_):
        ticket = find(ticket_id, READ, REQUESTS_READ)
        service()._liwan_require(WRITE, company=ticket.company_id)
        attachment = ticket_attachments(ticket).filtered(lambda item: item.id == attachment_id)
        if not attachment:
            raise ApiError(404, 'not_found', 'Attachment not found.')
        attachment.unlink()
        return {'items': attachments(ticket)}

    @http.route('/api/v1/helpdesk/tickets/<int:ticket_id>/attachments/<int:attachment_id>/download', type='http', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('helpdesk.enabled', operation='read')
    @requires_capability(READ, REQUESTS_READ, match='any')
    def download_attachment(self, ticket_id, attachment_id, **_):
        ticket = find(ticket_id, READ, REQUESTS_READ)
        return download_linked_attachment(ticket_attachments(ticket), attachment_id)


def ticket_attachments(ticket):
    """The ticket's files as this caller may read them: a requester never sees what an internal note carries."""
    found = request.env['ir.attachment'].search([
        ('res_model', '=', ATTACHMENT_MODEL), ('res_id', '=', ticket.id), ('type', '=', 'binary'),
    ], order='id')
    if is_desk_reader(ticket.company_id):
        return found
    return found - request.env['mail.message']._liwan_internal_attachments(found)


def attachments(ticket):
    return [
        {'id': item.id, 'name': item.name, 'mimetype': item.mimetype, 'size': item.file_size,
         'created_at': iso(item.create_date)}
        for item in ticket_attachments(ticket)
    ]


def dump_thread(messages):
    """The thread's rows; ``internal`` is the verdict of the rule that hides a message from a requester."""
    internal = messages._liwan_internal()
    return [
        {
            'id': message.id,
            'body': message.body or '',
            'author': message.author_id.display_name or '',
            'author_id': message.author_id.id or None,
            'internal': message in internal,
            'created_at': iso(message.date),
        }
        for message in messages
    ]
