# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Helpers the finance write routes share: record lookups named by a request field. The mapping of Odoo's
refusals to stable 422 codes is ``models/posting_gate.py``.
"""
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import ApiError


def company_records(model, ids, field, domain=()):
    """The records of ``ids`` visible in the caller's environment and ``domain``.

    A missing, hidden or foreign-company id is a 422 on ``field``: the id came from the
    request body, so the route itself is still found (a 404 is for the path record). A model
    the caller may not read at all raises AccessError, which ``api_handler`` answers with 403.
    """
    records = request.env[model].search([('id', 'in', ids), *domain])
    if len(records) != len(set(ids)):
        raise ApiError(422, 'invalid', f'{field} does not reference an available record', field=field)
    return records


def currency_id_of(code):
    """The id of the currency named ``code``; ``False`` for ``None``, which clears a currency field."""
    if code is None:
        return False
    currency = request.env['res.currency'].search([('name', '=', code)], limit=1)
    if not currency:
        raise ApiError(422, 'invalid', 'currency does not reference an available currency', field='currency')
    return currency.id


def require_state(record, state, code):
    if record.state != state:
        raise ApiError(422, code, f'the record must be in the {state} state, it is {record.state}')


def require_active_accounts(*settings):
    """Settings brought back from the archive post to their accounts again, so none of these may be archived."""
    if any(request.env['account.account']._liwan_archived_in(records) for records in settings):
        raise ApiError(422, 'account_archived', 'an account used here is archived: restore the account or choose another one')
