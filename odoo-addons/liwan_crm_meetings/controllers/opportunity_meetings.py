# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import http
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    parse_page,
    parse_positive_int,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_crm.controllers.opportunities import find_opportunity
from odoo.addons.liwan_meetings.controllers.meetings import (
    CREATE_FIELDS,
    create_meeting_from_body,
    request_body,
)
from odoo.addons.liwan_meetings.serializers.meeting import dump_meeting, dump_meetings

ORDER = 'meeting_date desc, id desc'
# The opportunity comes from the URL, under a name apart from the body's lead_id, which is refused.
# A meeting made here is not part of a series or a project.
BODY_FIELDS = CREATE_FIELDS - {'series_id', 'project_id', 'minutes_form'}
# The people the body names; vendor support is none of them.
PEOPLE_FIELDS = ('secretary_id', 'attendee_ids')


def _refuse_support(body):
    """422 on the first field of BODY that names vendor support; the meetings application checks everything else.

    An id is read as that application reads it, so one sent as text names the same person.
    """
    support_ids = request.env['liwan.access.service']._liwan_vendor_support_users().ids
    for field in PEOPLE_FIELDS:
        value = body.get(field)
        named = value if isinstance(value, list) else [value]
        if any(parse_positive_int(user_id, field) in support_ids for user_id in named if user_id is not None):
            raise ApiError(
                422, 'invalid', 'vendor support takes no part in a meeting', field=field,
                details={'reason': 'crm_meeting_person_not_eligible'},
            )


def _link_values(lead):
    """What the bridge adds to the meeting: its opportunity, and for vendor support, which organizes no meeting, the
    opportunity's agent as the organizer (422 when it has none)."""
    service = request.env['liwan.access.service']
    if not service._liwan_is_vendor_support(request.env.user):
        return {'lead_id': lead.id}
    organizer = lead.user_id.filtered(lambda user: not service._liwan_is_vendor_support(user))
    if not organizer:
        raise ApiError(422, 'invalid', 'the opportunity needs an agent to organize its meeting', field='organizer_id')
    return {'lead_id': lead.id, 'organizer_id': organizer.id}


class OpportunityMeetingsController(http.Controller):

    @http.route('/api/v1/crm/opportunities/<int:opportunity_id>/meetings', type='json2', auth='user', methods=['GET'],
                readonly=True)
    @api_handler
    @requires_feature('crm.enabled', 'meetings.enabled', operation='read')
    @requires_capability('crm.leads.read', 'meetings.read')
    def list_opportunity_meetings(self, opportunity_id, **_):
        lead = find_opportunity(opportunity_id)
        limit, offset = parse_page(request.httprequest.args)
        Meeting = request.env['liwan.meeting.minute']
        domain = [('lead_id', '=', lead.id)]
        return {
            'items': dump_meetings(Meeting.search(domain, order=ORDER, limit=limit, offset=offset)),
            'total': Meeting.search_count(domain),
        }

    @http.route('/api/v1/crm/opportunities/<int:opportunity_id>/meetings', type='json2', auth='user', methods=['POST'],
                readonly=False)
    @api_handler
    @requires_feature('crm.enabled', 'meetings.enabled', operation='write')
    @requires_capability('crm.leads.work', 'meetings.create')
    def create_opportunity_meeting(self, opportunity_id, **payload):
        extra = set(payload) - BODY_FIELDS
        if extra:
            raise ApiError(422, 'invalid', 'unsupported meeting fields: %s' % ', '.join(sorted(extra)))
        lead = find_opportunity(opportunity_id)
        request.env['liwan.crm.visibility']._liwan_check_write(lead, request.env.user)
        if not lead.active:
            raise ApiError(422, 'invalid', 'an archived opportunity takes no new meeting', field='lead_id')
        body = request_body()
        _refuse_support(body)
        meeting = create_meeting_from_body(body, _link_values(lead))
        return request.make_json_response(dump_meeting(meeting, detail=True), status=201)
