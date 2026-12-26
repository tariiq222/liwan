# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Wire shape and write parsing of the company profile (``/api/v1/admin/company``)."""
import base64
import binascii
import re

from odoo.tools import html2plaintext, plaintext2html
from odoo.tools.mimetypes import guess_mimetype

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_api.controllers.vat import check_vat
from odoo.addons.liwan_api.controllers.write_state import session_may_write
from odoo.addons.liwan_api.serializers.company import dump_logo_url

MAX_TEXT_LENGTH = 255
MAX_LOGO_BYTES = 2 * 1024 * 1024
# Four base64 characters encode three bytes: the longest canonical encoding of MAX_LOGO_BYTES.
MAX_LOGO_ENCODED_CHARS = 4 * ((MAX_LOGO_BYTES + 2) // 3)
LOGO_MIMETYPES = frozenset({'image/png', 'image/jpeg'})
EMAIL_PATTERN = re.compile(r'[^@\s]+@[^@\s]+\.[^@\s]+')
TEXT_FIELDS = ('company_registry', 'vat', 'street', 'street2', 'city', 'zip', 'email', 'phone', 'website')
# The country is set at provisioning and read-only here; the state is validated against it.
# Fields added by installed applications come from ``res.company._liwan_company_profile_extensions``.
EDITABLE_FIELDS = ('name', 'report_header', 'vat_registered', *TEXT_FIELDS, 'state_id')
# The wire name of a field whose ORM name carries the module prefix; every other one is written under its own name.
ORM_FIELDS = {'vat_registered': 'liwan_vat_registered'}
# What a finished profile holds; ``completeness`` counts the filled ones.
COMPLETENESS_FIELDS = ('company_registry', 'vat', 'street', 'city', 'zip', 'email', 'phone')


def _ref(record, *extra):
    return {'id': record.id, 'name': record.name, **{key: record[key] for key in extra}} if record else None


def _extension_specs(company):
    return {spec['name']: spec for spec in company._liwan_company_profile_extension_specs()}


def _dump_extension(company, spec):
    field = company._fields[spec['name']]
    dumped = {
        'name': spec['name'],
        'section': spec['section'],
        'kind': spec['kind'],
        'label': spec.get('label') or field._description_string(company.env),
        'value': company[spec['name']] or None,
    }
    if spec.get('inputmode'):
        dumped['inputmode'] = spec['inputmode']
    if spec['kind'] == 'selection':
        dumped['options'] = [
            {'value': key, 'label': label} for key, label in field._description_selection(company.env)
        ]
    return dumped


def _tagline(company):
    return html2plaintext(company.report_header or '').strip() or None


def _completeness(company, logo_url):
    filled = [bool(company.name), bool(logo_url), bool(company.country_id)]
    # The VAT number is part of a finished profile only for a company registered for VAT.
    fields = COMPLETENESS_FIELDS if company._liwan_vat_registered() else tuple(
        field for field in COMPLETENESS_FIELDS if field != 'vat'
    )
    filled += [bool(company[field]) for field in fields]
    return {'done': sum(filled), 'total': len(filled)}


def dump_company_profile(company):
    logo_url = dump_logo_url(company)
    return {
        'id': company.id,
        'name': company.name,
        'logo_url': logo_url,
        'report_header': _tagline(company),
        'company_registry': company.company_registry or None,
        # The establishment's one registration, whoever asks: a branch answers its root's value and cannot change it.
        'vat_registered': company._liwan_vat_registered(),
        # Whether a change would be accepted now: the root, the VAT right, and a session no read-only fence refuses.
        'vat_registration_editable': company._liwan_vat_registration_editable() and session_may_write(company),
        # Why a branch session shows the registration read-only: it is set on the root, not on this company.
        'is_root_company': not company.parent_id,
        # The number the establishment registered under: a branch carries its root's and cannot change it. The form offers
        # it only while the company is registered, and only then does any document, price or pay page show a tax.
        'vat': company.vat or None,
        'address': {
            'street': company.street or None,
            'street2': company.street2 or None,
            'city': company.city or None,
            'zip': company.zip or None,
            'state': _ref(company.state_id),
            'country': _ref(company.country_id, 'code'),
        },
        'email': company.email or None,
        'phone': company.phone or None,
        'website': company.website or None,
        'currency': _ref(company.currency_id, 'symbol'),
        'extensions': [_dump_extension(company, spec) for spec in company._liwan_company_profile_extension_specs()],
        'completeness': _completeness(company, logo_url),
    }


def _parse_text(value, field):
    if value is not None and not isinstance(value, str):
        raise ApiError(422, 'invalid', f'{field} must be a string or null', field=field)
    text = (value or '').strip()
    if len(text) > MAX_TEXT_LENGTH:
        raise ApiError(422, 'invalid', f'{field} must be at most {MAX_TEXT_LENGTH} characters', field=field)
    if field == 'email' and text and not EMAIL_PATTERN.fullmatch(text):
        raise ApiError(422, 'invalid', 'email is not a valid address', field=field)
    return text or False


def _parse_state(env, value):
    if value is None:
        return False
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ApiError(422, 'invalid', 'state_id must be a positive integer or null', field='state_id')
    if not env['res.country.state'].browse(value).exists():
        raise ApiError(422, 'invalid', 'state_id does not exist', field='state_id')
    return value


def _parse_option(company, field, value):
    if value is not None and not isinstance(value, str):
        raise ApiError(422, 'invalid', f'{field} must be a string or null', field=field)
    allowed = {key for key, _label in company._fields[field]._description_selection(company.env)}
    if value and value not in allowed:
        raise ApiError(422, 'invalid', f'{field} is not one of the allowed options', field=field)
    return value or False


def _parse_field(company, field, value, extensions):
    if field == 'name':
        name = _parse_text(value, field)
        if not name:
            raise ApiError(422, 'invalid', 'name must not be empty', field=field)
        return name
    if field == 'report_header':
        text = _parse_text(value, field)
        return plaintext2html(text) if text else False
    if field == 'vat_registered':
        if type(value) is not bool:
            raise ApiError(422, 'invalid', 'vat_registered must be true or false', field=field)
        return value
    if field == 'state_id':
        return _parse_state(company.env, value)
    if field in extensions and extensions[field]['kind'] == 'selection':
        return _parse_option(company, field, value)
    return _parse_text(value, field)


def check_vat_registration(company, vals):
    """A registered establishment needs a valid VAT number: the payload's own or the saved one.

    The registration and the number are one decision for the establishment, held on its root company, so the rule
    is enforced there. A branch shows both and can change neither, so the root's check is the one that matters.
    """
    if company.parent_id or not vals.get('vat_registered', company._liwan_vat_registered()):
        return
    vat = vals.get('vat', company.vat or False)
    if not vat:
        raise ApiError(
            422, 'invalid_vat',
            'أدخل الرقم الضريبي قبل تسجيل الشركة في ضريبة القيمة المضافة.', field='vat',
        )
    # The number is new, or newly relied on: it must pass the country check. An edit of anything else leaves it be.
    if 'vat' in vals or not company._liwan_vat_registered():
        check_vat(company.country_id, vat, vals.get('name', company.name), required=True)


def parse_company_profile_vals(payload, company):
    """Validated ORM values of a PATCH body; any unknown field rejects the whole request.

    The body speaks the wire names; ``ORM_FIELDS`` maps the ones whose ORM name carries the module prefix.
    """
    if not isinstance(payload, dict) or not payload:
        raise ApiError(422, 'invalid', 'no fields to update')
    extensions = _extension_specs(company)
    for field in payload:
        if field not in EDITABLE_FIELDS and field not in extensions:
            raise ApiError(422, 'invalid', f'field {field!r} is not writable', field=field)
    # Before any value is validated: a caller without the right learns nothing about the number's state.
    if 'vat_registered' in payload:
        company._liwan_require_vat_registration_right(payload['vat_registered'])
    vals = {field: _parse_field(company, field, value, extensions) for field, value in payload.items()}
    state = company.env['res.country.state'].browse(vals.get('state_id') or [])
    if state and state.country_id != company.country_id:
        raise ApiError(422, 'invalid', 'state_id does not belong to the company country', field='state_id')
    # Before the number is checked: a branch, or a caller without the VAT right, may only resend the present one, and
    # that one is not checked again.
    changes = company._liwan_vat_number_change(vals)
    if 'vat' in changes:
        check_vat(company.country_id, changes['vat'], vals.get('name', company.name))
    check_vat_registration(company, changes)
    return {ORM_FIELDS.get(field, field): value for field, value in vals.items()}


def parse_logo_upload(payload):
    """The decoded-and-checked base64 ``data`` of a logo upload (PNG or JPEG, up to 2 MiB)."""
    if not isinstance(payload, dict) or set(payload) != {'data'}:
        raise ApiError(422, 'invalid', 'the body must be {"data": <base64 image>}', field='data')
    data = payload['data']
    if not isinstance(data, str) or not data.strip():
        raise ApiError(422, 'invalid', 'data is required', field='data')
    cleaned = ''.join(data.split())
    if len(cleaned) > MAX_LOGO_ENCODED_CHARS:
        raise ApiError(422, 'invalid', 'the logo exceeds 2MB', field='data')
    try:
        raw = base64.b64decode(cleaned, validate=True)
    except (binascii.Error, ValueError):
        raise ApiError(422, 'invalid', 'data must be valid base64', field='data') from None
    if not raw or len(raw) > MAX_LOGO_BYTES:
        raise ApiError(422, 'invalid', 'the logo must be a non-empty file of at most 2MB', field='data')
    if guess_mimetype(raw) not in LOGO_MIMETYPES:
        raise ApiError(422, 'invalid', 'the logo must be a PNG or JPEG image', field='data')
    return cleaned
