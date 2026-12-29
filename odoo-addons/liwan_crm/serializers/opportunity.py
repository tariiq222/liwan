# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tools import email_normalize, html2plaintext

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_api.serializers.common import iso, ref
from odoo.addons.liwan_api.serializers.properties import (
    dump_record_properties,
)
from odoo.addons.liwan_api.serializers.properties import (
    filter_domain as property_domain,
)
from odoo.addons.liwan_api.serializers.properties import (
    parse_values as parse_property_values,
)
from odoo.addons.liwan_crm.models.crm_lead import EMAIL_MAX, NAME_MAX, PROPERTIES_FIELD
from odoo.addons.liwan_crm.serializers.sales_request import dump_sales_request

# Stable machine codes in `details.reason` of the 422 on `phone` and `email`; the UI translates them.
INVALID_PHONE_REASON = 'invalid_phone'
INVALID_EMAIL_REASON = 'invalid_email'
CREATE_FIELDS = ('contact_name', 'phone', 'email', 'source_id', 'user_id')
PATCH_FIELDS = ('contact_name', 'phone', 'email', 'source_id', 'stage_id', 'probability', 'properties')
REQUIRED_ON_CREATE = ('contact_name', 'phone')
BOOLEAN_FILTERS = ('due', 'unassigned', 'needs_manager')
ID_FILTERS = ('stage_id', 'user_id', 'source_id', 'customer_id')
STATUS_FILTERS = ('open', 'won', 'lost', 'all')
# A query argument `property.<key>=<raw>` filters the opportunity's custom fields.
PROPERTY_PREFIX = 'property.'


def dump_customer_ref(lead, visible_customers=None):
    """The customer an opportunity is linked to as ``{id, name}``: none when unlinked, when the caller cannot see it or
    when the caller may not pick a customer. A list passes the customers it resolved once for its whole page."""
    customer = lead._liwan_linked_customer() if visible_customers is None else lead.partner_id & visible_customers
    return lead.env['liwan.customers.service']._liwan_link_ref(customer)


def dump_opportunity_ref(lead):
    """The row of an opportunity another application shows: who it is about, where it stands, whether it is archived."""
    return {
        'id': lead.id, 'contact_name': lead.contact_name or '', 'stage': ref(lead.stage_id, label='display_name'),
        'status': lead.won_status, 'active': lead.active,
    }


def dump_reference(reference):
    """One external record of a lead, as its page shows it."""
    return {
        'kind': reference.kind,
        'id': reference.external_id,
        'title': reference.title,
        'state': reference.state,
        'detail': reference.detail or None,
        'url': reference.url or None,
        'expires_at': iso(reference.expires_at),
        'reported_at': iso(reference.reported_at),
    }


def dump_opportunity(lead, visible_customers=None, win=None, *, include_sales_requests=True):
    """``win`` is ``lead._liwan_win_shape()``; a list reads it once for every row."""
    customer = dump_customer_ref(lead, visible_customers)
    return {
        'id': lead.id,
        'contact_name': lead.contact_name or '',
        # Stock can copy partner_name from a linked customer: keep that customer
        # visibility boundary, and never fall back to reading a partner's name.
        'company_name': (lead.partner_name or '') if not lead.partner_id or customer else '',
        'tags': [ref(tag) for tag in lead.tag_ids],
        'phone': lead.phone or '',
        'email': lead.email_from or '',
        'notes': html2plaintext(lead.description or '').strip(),
        'stage': ref(lead.stage_id, label='display_name'),
        'user': ref(lead.user_id, label='display_name'),
        'source': ref(lead.source_id, label='display_name'),
        'customer': customer,
        'package': ref(lead.liwan_package_id, label='display_name'),
        'lost_reason': ref(lead.lost_reason_id, label='display_name'),
        'status': lead.won_status,
        # `win_by_order`: an order, not a package, wins opportunities now (the package form steps aside); `can_quote`: the caller may write it.
        **(win or lead._liwan_win_shape()),
        'list_price': lead.liwan_list_price,
        'discount_percent': lead.liwan_discount_percent,
        'final_price': lead.liwan_final_price,
        'expected_revenue': lead.expected_revenue,
        'probability': lead.probability,
        'attempt_count': lead.liwan_attempt_count,
        'next_call_at': iso(lead.liwan_next_call_at),
        'cycle': lead.liwan_cycle,
        'recycle_at': iso(lead.liwan_recycle_at),
        'needs_manager': lead.liwan_needs_manager,
        'sales_hot': lead.liwan_sales_hot,
        'sales_requests': [dump_sales_request(row) for row in lead.liwan_sales_request_ids] if include_sales_requests else [],
        'active': lead.active,
        'created_at': iso(lead.create_date),
        # Stock stamps `date_closed` on a loss too, so it is the won date only while the opportunity is won.
        'won_at': iso(lead.date_closed) if lead.won_status == 'won' else None,
        'properties': dump_record_properties(lead, PROPERTIES_FIELD),
        'references': [dump_reference(reference) for reference in lead.liwan_reference_ids],
    }


def dump_view(row):
    return {
        'id': row.id,
        'user': ref(row.user_id, label='display_name'),
        'opportunity_id': row.lead_id.id,
        'viewed_at': iso(row.viewed_at),
    }


def parse_text(value, field, maximum):
    text = value.strip() if isinstance(value, str) else ''
    if not text or len(text) > maximum:
        raise ApiError(422, 'invalid', f'must be text of 1 to {maximum} characters', field=field)
    return text


def parse_id(value, field):
    if type(value) is not int or value <= 0:
        raise ApiError(422, 'invalid', 'must be an id', field=field)
    return value


def parse_id_or_null(value, field):
    return False if value is None else parse_id(value, field)


def parse_probability(value, field):
    """A chance-to-win percentage: a real number from 0 to 100, booleans refused."""
    if type(value) not in (int, float) or not 0 <= value <= 100:
        raise ApiError(422, 'invalid', 'must be a number from 0 to 100', field=field)
    return value


def _email(value, field):
    if value in (None, ''):
        return False
    text = parse_text(value, field, EMAIL_MAX)
    if not email_normalize(text):
        raise ApiError(422, 'invalid', 'must be an email address', field=field, details={'reason': INVALID_EMAIL_REASON})
    return text


def parse_opportunity_body(payload, creating, definition=None):
    """Whitelisted, typed values of a create or patch body (field names as on the wire).

    ``phone`` is returned raw: the controller normalises it in the company's country.
    ``properties`` is validated against the company's lead properties ``definition``.
    """
    allowed = CREATE_FIELDS if creating else PATCH_FIELDS
    unknown = sorted(set(payload) - set(allowed))
    if unknown:
        raise ApiError(422, 'invalid', 'field is not writable', field=unknown[0])
    if creating:
        missing = [name for name in REQUIRED_ON_CREATE if name not in payload]
        if missing:
            raise ApiError(422, 'invalid', 'field is required', field=missing[0])
    elif not payload:
        raise ApiError(422, 'invalid', 'nothing to change')
    parsed = {}
    for name, value in payload.items():
        if name in ('contact_name', 'phone'):
            parsed[name] = parse_text(value, name, NAME_MAX)
        elif name == 'email':
            parsed[name] = _email(value, name)
        elif name == 'stage_id':
            parsed[name] = parse_id(value, name)
        elif name == 'probability':
            parsed[name] = parse_probability(value, name)
        elif name == 'properties':
            parsed[name] = parse_property_values(value, definition)
        else:
            parsed[name] = parse_id_or_null(value, name)
    return parsed


def parse_list_filters(args, definition):
    """Typed list filters from the query string: ids, booleans, ``status``, the search text ``q``
    and the custom-field filters ``property.<key>``."""
    filters = {}
    for name in ID_FILTERS:
        if name in args:
            raw = args[name]
            if not (raw.isascii() and raw.isdecimal()) or int(raw) <= 0:
                raise ApiError(422, 'invalid', 'must be an id', field=name)
            filters[name] = int(raw)
    for name in BOOLEAN_FILTERS:
        if name in args:
            if args[name] not in ('true', 'false'):
                raise ApiError(422, 'invalid', 'must be true or false', field=name)
            filters[name] = args[name] == 'true'
    if 'status' in args:
        if args['status'] not in STATUS_FILTERS:
            raise ApiError(422, 'invalid', 'must be open, won, lost or all', field='status')
        filters['status'] = args['status']
    if args.get('q'):
        filters['q'] = args['q'].strip()[:NAME_MAX]
    properties = [
        property_domain(PROPERTIES_FIELD, definition, name[len(PROPERTY_PREFIX):], args[name])
        for name in args if name.startswith(PROPERTY_PREFIX)
    ]
    if properties:
        filters['properties'] = properties
    return filters
