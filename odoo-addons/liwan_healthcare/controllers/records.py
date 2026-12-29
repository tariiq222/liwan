# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import (
    get_visible_record,
    parse_bool_arg,
    parse_page,
)
from odoo.addons.liwan_healthcare.models.access_service import (
    AUDIT_READ,
    ENCOUNTERS_MANAGE,
    PATIENTS_MANAGE,
    PATIENTS_READ,
    PRESCRIPTIONS_SIGN,
    RECORDS_BREAK_GLASS,
    RECORDS_CONFIDENTIAL,
    RECORDS_EXPORT,
    RECORDS_READ,
    RECORDS_WRITE,
    SETTINGS_MANAGE,
)

# Every capability of the application, spelled out because the route gate tools read the keys statically.
READ_CAPABILITIES = (
    PATIENTS_READ, PATIENTS_MANAGE, ENCOUNTERS_MANAGE, RECORDS_READ, RECORDS_WRITE, RECORDS_CONFIDENTIAL,
    RECORDS_BREAK_GLASS, RECORDS_EXPORT, PRESCRIPTIONS_SIGN, AUDIT_READ, SETTINGS_MANAGE,
)


def require_settings_manager():
    """403 ``forbidden`` unless the caller holds the settings capability in the working company. A write route starts with it:
    ``requires_capability`` also lets through the holder of a descendant company, who would learn what the parent stores."""
    request.env['liwan.access.service']._liwan_require_capability(SETTINGS_MANAGE)


def get_company_record(model, rec_id):
    """The record the caller's record rules show, archived ones included; a hidden and a missing id are both not found.

    Only the model's own record rule on the current company keeps out the records of the other companies the caller works in:
    a model without one does not go through here.
    """
    # Before the lookup, which finds nothing for a caller who holds no capability in this company.
    request.env['liwan.access.service']._liwan_require_healthcare_reader()
    return get_visible_record(model, rec_id)


def dump_page(model, domain, dump):
    """One page of the active records of ``domain``, or of the archived ones with ``?archived=true``, filtered by ``?q=``."""
    request.env['liwan.access.service']._liwan_require_healthcare_reader()
    args = request.httprequest.args
    limit, offset = parse_page(args)
    domain = [*domain, ('active', '=', not parse_bool_arg(args, 'archived'))]
    query = args.get('q', '').strip()
    if query:
        domain.append(('display_name', 'ilike', query))
    Model = request.env[model]
    return {
        'items': [dump(record) for record in Model.search(domain, limit=limit, offset=offset)],
        'total': Model.search_count(domain),
    }
