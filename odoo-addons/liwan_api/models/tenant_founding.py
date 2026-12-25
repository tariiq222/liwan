# Part of Odoo. See LICENSE file for full copyright and licensing details.
import base64
from io import BytesIO

from PIL import Image

from odoo import api, models
from odoo.exceptions import (
    AccessDenied,
    AccessError,
    LockError,
    MissingError,
    UserError,
)
from odoo.tools.image import IMAGE_MAX_RESOLUTION
from odoo.tools.mimetypes import guess_mimetype

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_api.serializers.company_profile import (
    parse_company_profile_vals,
    parse_logo_upload,
)
from odoo.addons.liwan_api.serializers.image import inspect_image

# What the founding request calls a company profile field: the field of the profile parser.
PROFILE_FIELDS = {
    'legalName': 'liwan_legal_name', 'taxNumber': 'vat', 'commercialRegistration': 'company_registry',
    'street': 'street', 'street2': 'street2', 'city': 'city', 'zip': 'zip', 'phone': 'phone', 'website': 'website',
    'email': 'email',
}
TAX_NUMBER = 'taxNumber'
VAT_REGISTERED = 'vatRegistered'
LOGO = 'logo'


def _storable(value):
    """Whether PostgreSQL can hold VALUE: text without a NUL or an unpaired surrogate."""
    return isinstance(value, str) and not any(char == '\x00' or '\ud800' <= char <= '\udfff' for char in value)


def _decodes(raw):
    """Whether the image itself can be read, and not only its header: stock resizes it after the write."""
    header = inspect_image(raw)
    if not header or header[1] * header[2] > IMAGE_MAX_RESOLUTION:
        return False
    try:
        with Image.open(BytesIO(raw)) as image:
            image.load()
    except (OSError, SyntaxError, ValueError):
        # What PIL raises for a broken file.
        return False
    return True


class LiwanTenantFounding(models.AbstractModel):
    """What the customer said about its company at enrolment, written once to the root company by the operator.

    Every value is optional and goes through the parser and the writer of the company profile, so founding accepts what
    the profile page would. A refused value is left out and only its name is reported.
    """
    _name = 'liwan.tenant.founding'
    _description = 'LiwanOS tenant founding'
    _liwan_scope = 'global'

    @api.model
    def _liwan_apply_founding(self, profile, logo):
        """Write PROFILE and LOGO to the root company (trusted operator only); the names of what was refused.

        A tax number that passes the country's check also registers the establishment for VAT. A company that has a logo
        of its own keeps it. A second call with the same values changes nothing.
        """
        tenant = self.env.ref('liwan_platform.tenant_profile')
        tenant._liwan_require_operator()
        if set(profile) - set(PROFILE_FIELDS):
            msg = 'unknown founding field'
            raise ValueError(msg)
        company = tenant.root_company_id.with_company(tenant.root_company_id)
        parsed = {name: self._liwan_parse(company, name, profile[name]) for name in PROFILE_FIELDS if name in profile}
        if parsed.get(TAX_NUMBER) and not company._liwan_vat_registered():
            parsed[VAT_REGISTERED] = self._liwan_parse_registration(company, profile[TAX_NUMBER])
        if logo and company.uses_default_logo:
            parsed[LOGO] = self._liwan_parse_logo(logo)
        skipped = [name for name, vals in parsed.items() if not vals]
        accepted = {name: vals for name, vals in parsed.items() if vals}
        everything = {field: value for vals in accepted.values() for field, value in vals.items()}
        if not everything or self._liwan_write(company, everything):
            return skipped
        # The write itself refused something: one value at a time, so only that one is lost.
        for name, vals in accepted.items():
            if name == VAT_REGISTERED and TAX_NUMBER in skipped:
                continue
            if not self._liwan_write(company, vals):
                skipped.append(name)
        return skipped

    @api.model
    def _liwan_parse_payload(self, company, payload):
        """The ORM values of a company profile PAYLOAD, none when the profile page would refuse it."""
        try:
            return parse_company_profile_vals(payload, company)
        except ApiError:
            return {}

    @api.model
    def _liwan_parse(self, company, name, value):
        # A blank value clears a field of the profile; founding only fills.
        if not _storable(value) or not value.strip():
            return {}
        return self._liwan_parse_payload(company, {PROFILE_FIELDS[name]: value})

    @api.model
    def _liwan_parse_registration(self, company, tax_number):
        return self._liwan_parse_payload(company, {PROFILE_FIELDS[TAX_NUMBER]: tax_number, 'vat_registered': True})

    @api.model
    def _liwan_parse_logo(self, logo):
        try:
            data = parse_logo_upload({'data': logo['dataBase64']})
        except ApiError:
            return {}
        raw = base64.b64decode(data)
        return {'logo': data} if guess_mimetype(raw) == logo['contentType'] and _decodes(raw) else {}

    @api.model
    def _liwan_write(self, company, vals):
        """Write VALS through the company profile; false when a value is refused. A write that leaves every field as it
        was is taken back, with its entry in the access log."""
        def stored():
            return {field: company[field] for field in vals}
        before = stored()
        try:
            with self.env.cr.savepoint() as savepoint:
                company._liwan_write_company_profile(vals)
                self.env.flush_all()
                # Stock normalises some values on the partner (a website gets its scheme): read what was stored.
                company.invalidate_recordset(list(vals))
                if stored() == before:
                    savepoint.close(rollback=True)
        except (AccessDenied, AccessError, LockError, MissingError):
            raise
        except UserError:
            return False
        return True
