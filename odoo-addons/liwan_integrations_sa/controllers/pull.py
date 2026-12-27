# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Request rules of an application's machine routes: the keyset pull query and what its write bodies share with it.

A pull route refuses a bound key, then reads its query (spec section 10)::

    refuse_bound_key()
    updated_since, after_id, limit = parse_pull_query(request.httprequest.args)
"""
import re
from datetime import datetime

from odoo.addons.liwan_integrations_sa.controllers.helpers import reject
from odoo.addons.liwan_integrations_sa.controllers.integration import integration_key
from odoo.addons.liwan_integrations_sa.models.errors import IntegrationRefused

# The limits of the zod pull query schemas: keep them equal.
PULL_PAGE_DEFAULT = 100
PULL_PAGE_MAX = 200
# Far above any stored id; ``int`` raises on a string of thousands of digits.
DIGITS_MAX = 18
# ``z.iso.datetime()``: a UTC instant written with ``Z``, seconds required, any number of fraction digits (dropped).
UTC_TIMESTAMP = re.compile(r'([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})(?:\.[0-9]+)?Z')
DIGITS = re.compile(r'[0-9]+')


def refuse_unknown_fields(payload, allowed):
    """422 on the first key of ``payload`` that ``allowed`` does not name."""
    unknown = sorted(set(payload) - set(allowed))
    if unknown:
        # A JSON key may hold a lone surrogate, which the response cannot encode.
        name = unknown[0].encode('utf-8', 'backslashreplace').decode()
        reject(f'field {name!r} is not accepted', name)


def parse_utc_timestamp(value, field):
    """A UTC ``Z`` timestamp as the naive UTC datetime Odoo stores."""
    message = f'{field} must be a UTC timestamp such as 2030-01-15T10:30:00Z'
    match = UTC_TIMESTAMP.fullmatch(value) if isinstance(value, str) else None
    if not match:
        reject(message, field)
    try:
        # To the second, as Odoo stores a datetime: two reports of one second are one instant.
        return datetime.strptime(match.group(1), '%Y-%m-%dT%H:%M:%S')
    except ValueError:
        reject(message, field)


def _is_digits(text):
    return len(text) <= DIGITS_MAX and DIGITS.fullmatch(text) is not None


def parse_pull_query(args):
    """``(updated_since, after_id, limit)`` of the keyset pull; the query is strict like the zod schema."""
    refuse_unknown_fields(args, ('updated_since', 'after_id', 'limit'))
    if 'updated_since' not in args:
        reject('updated_since is required', 'updated_since')
    updated_since = parse_utc_timestamp(args['updated_since'], 'updated_since')
    after_id = args.get('after_id', '0')
    if not _is_digits(after_id):
        reject('after_id must be an integer of at least 0', 'after_id')
    limit = args.get('limit', str(PULL_PAGE_DEFAULT))
    if not _is_digits(limit) or not 1 <= int(limit) <= PULL_PAGE_MAX:
        reject(f'limit must be an integer from 1 to {PULL_PAGE_MAX}', 'limit')
    return updated_since, int(after_id), int(limit)


def refuse_bound_key():
    """For routes whose scopes take no bound record: a key that carries one is outside what they serve. Judged before
    the body or the query is read, so such a key learns nothing from it."""
    if integration_key().bound_model:
        raise IntegrationRefused()
