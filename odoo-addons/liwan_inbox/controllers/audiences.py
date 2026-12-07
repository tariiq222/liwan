# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Audiences of the campaigns (capability inbox.campaigns.manage)."""
from odoo import http
from odoo.fields import Domain
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    api_handler,
    get_record,
    parse_page,
    requires_capability,
    requires_feature,
)
from odoo.addons.liwan_inbox.controllers.campaign_parsing import parse_audience
from odoo.addons.liwan_inbox.controllers.helpers import (
    holds,
    no_content,
    reject,
    unique_as_invalid,
)
from odoo.addons.liwan_inbox.models.access_service import CAMPAIGNS
from odoo.addons.liwan_inbox.models.campaign_constants import CONSENT_STATES
from odoo.addons.liwan_inbox.models.constants import CAMPAIGNS_FEATURE
from odoo.addons.liwan_inbox.serializers.campaigns import (
    dump_audience,
    dump_audience_member,
)

MAX_SEARCH = 128


def search_term(args):
    query = (args.get('q') or '').strip()
    if len(query) > MAX_SEARCH:
        reject(f'q must be at most {MAX_SEARCH} characters', 'q')
    return query


def require_campaigns(company):
    """403 unless the caller holds `inbox.campaigns.manage` in `company`, the company the audience is decided in.

    An audience belongs to one company: a create is decided in the working company and every action on an existing
    audience in `audience.company_id`. The route gate answers in every company the caller holds the capability in,
    so it admits a session whose working company carries no grant.
    """
    if not holds(CAMPAIGNS, company):
        raise ApiError(403, 'forbidden', f'{CAMPAIGNS} capability is required in the audience company')


def audience_of(audience_id):
    """The audience, which the caller must manage in the audience's own company."""
    audience = get_record('liwan.inbox.audience', audience_id)
    require_campaigns(audience.company_id)
    return audience


class AudienceController(http.Controller):

    @http.route('/api/v1/inbox/audiences', type='json2', auth='user', methods=['GET'], readonly=False)
    @api_handler
    @requires_feature('inbox.enabled', CAMPAIGNS_FEATURE, operation='read')
    @requires_capability(CAMPAIGNS)
    def list_audiences(self, **_):
        args = request.httprequest.args
        limit, offset = parse_page(args)
        domain = [('name', 'ilike', search_term(args))] if search_term(args) else []
        Audience = request.env['liwan.inbox.audience']
        return {
            'items': [dump_audience(a) for a in Audience.search(domain, limit=limit, offset=offset)],
            'total': Audience.search_count(domain),
        }

    @http.route('/api/v1/inbox/audiences', type='json2', auth='user', methods=['POST'], readonly=False)
    @api_handler
    @requires_feature('inbox.enabled', CAMPAIGNS_FEATURE, operation='write')
    @requires_capability(CAMPAIGNS)
    def create_audience(self, **payload):
        require_campaigns(request.env.company)
        values = parse_audience(payload, request.env.company)
        with unique_as_invalid('name', 'an audience with this name exists', 'inbox_audience_name_taken'):
            audience = request.env['liwan.inbox.audience'].create(values)
        return request.make_json_response(dump_audience(audience), status=201)

    @http.route('/api/v1/inbox/audiences/<int:audience_id>', type='json2', auth='user', methods=['GET'], readonly=False)
    @api_handler
    @requires_feature('inbox.enabled', CAMPAIGNS_FEATURE, operation='read')
    @requires_capability(CAMPAIGNS)
    def read_audience(self, audience_id, **_):
        return dump_audience(audience_of(audience_id))

    @http.route('/api/v1/inbox/audiences/<int:audience_id>', type='json2', auth='user', methods=['PATCH'], readonly=False)
    @api_handler
    @requires_feature('inbox.enabled', CAMPAIGNS_FEATURE, operation='write')
    @requires_capability(CAMPAIGNS)
    def patch_audience(self, audience_id, **payload):
        audience = audience_of(audience_id)
        values = parse_audience(payload, audience.company_id, partial=True)
        with unique_as_invalid('name', 'an audience with this name exists', 'inbox_audience_name_taken'):
            audience.write(values)
        return dump_audience(audience)

    @http.route('/api/v1/inbox/audiences/<int:audience_id>', type='json2', auth='user', methods=['DELETE'], readonly=False)
    @api_handler
    @requires_feature('inbox.enabled', CAMPAIGNS_FEATURE, operation='write')
    @requires_capability(CAMPAIGNS)
    def delete_audience(self, audience_id, **_):
        audience = audience_of(audience_id)
        if audience.campaign_ids:
            reject('an audience used by a campaign cannot be deleted')
        audience.unlink()
        return no_content()

    @http.route('/api/v1/inbox/audiences/<int:audience_id>/members', type='json2', auth='user', methods=['GET'], readonly=True)
    @api_handler
    @requires_feature('inbox.enabled', CAMPAIGNS_FEATURE, operation='read')
    @requires_capability(CAMPAIGNS)
    def list_members(self, audience_id, **_):
        audience = audience_of(audience_id)
        args = request.httprequest.args
        limit, offset = parse_page(args)
        domain = audience._liwan_contact_domain()
        if args.get('consent') is not None:
            if args['consent'] not in dict(CONSENT_STATES):
                reject(f'consent must be one of {sorted(dict(CONSENT_STATES))}', 'consent')
            domain &= Domain('marketing_consent', '=', args['consent'])
        query = search_term(args)
        if query:
            domain &= Domain('name', 'ilike', query) | Domain('phone', 'ilike', query)
        Contact = request.env['liwan.inbox.contact']
        return {
            'items': [dump_audience_member(c) for c in Contact.search(domain, limit=limit, offset=offset)],
            'total': Contact.search_count(domain),
        }
