# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import MissingError
from odoo.http import request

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


def get_company_record(model, rec_id):
    """The record (archived ones included) of the current company; another company's and a missing id are both not found."""
    # Before the search, which the record access empties for a caller who holds nothing in this company.
    request.env['liwan.access.service']._liwan_require_healthcare_reader()
    found = request.env[model].with_context(active_test=False).search([
        ('id', '=', rec_id), ('company_id', '=', request.env.company.id),
    ])
    if not found:
        raise MissingError(request.env._('Record does not exist'))
    return request.env[model].browse(found.ids)
