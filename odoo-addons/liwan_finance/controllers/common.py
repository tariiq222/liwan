# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re
from datetime import date

from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    ApiError,
    parse_page,
    parse_positive_int,
    require_capabilities,
)

ISO_DAY = re.compile(r'\d{4}-\d{2}-\d{2}', re.ASCII)


def require_finance_module(key, company=None):
    """Refuse an optional section switched off in its operating company (the session's by default).

    Call after the route's entitlement and capability checks, and after resolving any target records in the caller's
    normal scope. Hidden records must answer 404 without revealing their company's switch.
    """
    request.env['liwan.finance.settings']._liwan_require_module(key, company)


def require_capability(capability):
    require_capabilities(capability)


def require_company_capability(capability):
    """Refuse unless ``capability`` is held in the working company itself; return that company.

    ``require_capability`` also admits a grant held in a descendant branch. A route that acts on one company's own
    settings or books calls this after it, so the grant must be held in that same company."""
    if not request.env['liwan.finance.settings']._liwan_holds(capability):
        raise ApiError(403, 'forbidden', f'{capability} is required in the company it acts on')
    return request.env.company


def require_any_capability(capabilities):
    require_capabilities(*capabilities, match='any')


def parse_choice(value, allowed, field):
    """A query value that must be one of ``allowed``; None when it is absent."""
    if not value:
        return None
    if value not in allowed:
        raise ApiError(422, 'invalid', f'{field} must be one of {", ".join(sorted(allowed))}', field=field)
    return value


def parse_day(value, field):
    """A date that is exactly ``YYYY-MM-DD`` (the contract's pattern), else 422."""
    if isinstance(value, str) and ISO_DAY.fullmatch(value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise ApiError(422, 'invalid', f'{field} must be an ISO date (YYYY-MM-DD)', field=field)


def schedule_domain(args):
    state = parse_choice(args.get('schedule'), ('scheduled', 'held'), 'schedule')
    if not state:
        return []
    condition = ('auto_post', '!=', 'no') if state == 'scheduled' else ('liwan_hold_reason', '!=', False)
    return [('state', '=', 'draft'), condition]


def filter_domain(args, date_field):
    """The partner, date-range and free-text filters every finance list shares.

    ``q`` is matched by the caller, which knows its own searchable fields.
    """
    domain = []
    if args.get('partner_id'):
        domain.append(('partner_id', '=', parse_positive_int(args['partner_id'], 'partner_id')))
    date_from = parse_day(args['date_from'], 'date_from') if args.get('date_from') else None
    date_to = parse_day(args['date_to'], 'date_to') if args.get('date_to') else None
    if date_from and date_to and date_from > date_to:
        raise ApiError(422, 'invalid', 'date_to must be on or after date_from', field='date_to')
    if date_from:
        domain.append((date_field, '>=', date_from))
    if date_to:
        domain.append((date_field, '<=', date_to))
    return domain


def list_page(model, domain, dump_all):
    """Search one page (``limit``/``offset`` of the request) and wrap it in the {items, total} envelope."""
    limit, offset = parse_page(request.httprequest.args)
    records = request.env[model].search(domain, limit=limit, offset=offset)
    return {'items': dump_all(records), 'total': request.env[model].search_count(domain)}


def state_summary(model, domain, states):
    """Count authorized records once; emit only the declared tile keys, including zero matches."""
    # Keep the list's pagination validation even though totals never use its window.
    parse_page(request.httprequest.args)
    groups = request.env[model]._read_group(domain, groupby=['state'], aggregates=['__count'])
    counts = dict(groups)
    return {'total': sum(counts.values()), **{state: counts.get(state, 0) for state in states}}


def parse_period(args):
    """The required ``date_from`` and ``date_to`` query dates as ``(date_from, date_to)``."""
    days = {}
    for field in ('date_from', 'date_to'):
        if not args.get(field):
            raise ApiError(422, 'invalid', f'{field} is required', field=field)
        days[field] = parse_day(args[field], field)
    if days['date_from'] > days['date_to']:
        raise ApiError(422, 'invalid', 'date_to must be on or after date_from', field='date_to')
    return days['date_from'], days['date_to']
