# Part of Odoo. See LICENSE file for full copyright and licensing details.
import base64
import logging
from io import BytesIO

import psycopg2
from PIL import Image

from odoo import api, models
from odoo.exceptions import (
    AccessDenied,
    AccessError,
    ConcurrencyError,
    LockError,
)
from odoo.tools.image import IMAGE_MAX_RESOLUTION
from odoo.tools.mimetypes import guess_mimetype

from odoo.addons.liwan_api.serializers.company_profile import (
    parse_company_profile_vals,
    parse_logo_upload,
)
from odoo.addons.liwan_api.serializers.image import inspect_image

_logger = logging.getLogger(__name__)

# What the founding request calls a company profile field: the field of the profile parser.
PROFILE_FIELDS = {
    'legalName': 'liwan_legal_name', 'taxNumber': 'vat', 'commercialRegistration': 'company_registry',
    'street': 'street', 'street2': 'street2', 'city': 'city', 'zip': 'zip', 'phone': 'phone', 'website': 'website',
    'email': 'email',
}
TAX_NUMBER = 'taxNumber'
VAT_REGISTERED = 'vatRegistered'
LOGO = 'logo'


# What says nothing about the value being written: a missing right, a lock or serialization conflict, a lost connection.
NOT_THE_VALUE = (
    AccessDenied, AccessError, LockError, ConcurrencyError, psycopg2.OperationalError, psycopg2.InterfaceError,
)


def _storable(value):
    """Whether PostgreSQL can hold VALUE: text without a NUL or an unpaired surrogate. Asked before the write, because
    the driver's own refusal logs the query with its values."""
    return isinstance(value, str) and not any(char == '\x00' or '\ud800' <= char <= '\udfff' for char in value)


class LiwanTenantFounding(models.AbstractModel):
    """What the customer said about its company at enrolment, written once to the root company by the operator.

    Every value is optional and goes through the parser and the writer of the company profile. A value that fails, however
    it fails, costs only itself (``_liwan_attempt``): it is left out and only its name is reported.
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
        parsed = {
            name: self._liwan_attempt(name, self._liwan_parse, company, PROFILE_FIELDS[name], profile[name])
            for name in PROFILE_FIELDS if name in profile
        }
        if parsed.get(TAX_NUMBER) and not company._liwan_vat_registered():
            parsed[VAT_REGISTERED] = self._liwan_attempt(
                VAT_REGISTERED, parse_company_profile_vals, {**parsed[TAX_NUMBER], 'vat_registered': True}, company,
            )
        if logo and company.uses_default_logo:
            parsed[LOGO] = self._liwan_attempt(LOGO, self._liwan_parse_logo, logo)
        skipped = [name for name, vals in parsed.items() if not vals]
        accepted = {name: vals for name, vals in parsed.items() if vals}
        everything = {field: value for vals in accepted.values() for field, value in vals.items()}
        # One write and one entry in the access log, unless a value fails in it: then each is written alone.
        if not everything or self._liwan_attempt('all values together', self._liwan_write, company, everything):
            return skipped
        for name, vals in accepted.items():
            if name == VAT_REGISTERED and TAX_NUMBER in skipped:
                continue
            if not self._liwan_attempt(name, self._liwan_write, company, vals):
                skipped.append(name)
        return skipped

    @api.model
    def _liwan_attempt(self, name, step, *args):
        """What STEP returns for the value NAME, or None when the value makes it fail, with nothing of it kept.

        The one place that decides what a failure costs. Stock and the image library answer an odd value with any
        exception, and one that got out would stop the whole provisioning, so all count as a refusal but
        ``NOT_THE_VALUE``. The log names the field and the kind of error, never the value or the message.
        """
        try:
            with self.env.cr.savepoint():
                return step(*args)
        except NOT_THE_VALUE:
            raise
        except Exception as error:  # noqa: BLE001 - any failure of an optional value is a refusal of it, see above
            _logger.warning('founding: %s refused (%s)', name, type(error).__name__)
            return None

    @api.model
    def _liwan_parse(self, company, field, value):
        # A blank value clears a field of the profile; founding only fills.
        if not _storable(value) or not value.strip():
            return None
        vals = parse_company_profile_vals({field: value}, company)
        if field == PROFILE_FIELDS[TAX_NUMBER] and not self._liwan_validated(company, vals[field]):
            return None
        return vals

    @api.model
    def _liwan_validated(self, company, tax_number):
        """Whether the number was really checked for the company's country. Stock lets some texts through unchecked
        (``/`` for no number, any ``EU`` prefix) or checks them for another country, and answers which it was. Without a
        checker nothing is known: the number is saved and the registration, which needs one, is refused."""
        if not company._liwan_vat_number_is_checked():
            return True
        _number, checked_for = self.env['res.partner']._run_vat_checks(company.country_id, tax_number, company.name)
        return bool(checked_for) and checked_for == company.country_id.code

    @api.model
    def _liwan_parse_logo(self, logo):
        """The logo as it was uploaded, once its header fits and its pixels can be read."""
        data = parse_logo_upload({'data': logo['dataBase64']})
        raw = base64.b64decode(data)
        header = inspect_image(raw)
        if guess_mimetype(raw) != logo['contentType'] or not header or header[1] * header[2] > IMAGE_MAX_RESOLUTION:
            return None
        with Image.open(BytesIO(raw)) as image:
            image.load()
        return {'logo': data}

    @api.model
    def _liwan_write(self, company, vals):
        """Write VALS through the company profile. A write that leaves every field as it was is taken back, with its
        entry in the access log."""
        def stored():
            return {field: company[field] for field in vals}
        before = stored()
        with self.env.cr.savepoint() as savepoint:
            company._liwan_write_company_profile(vals)
            self.env.flush_all()
            # Stock normalises some values on the partner (a website gets its scheme): read what was stored.
            company.invalidate_recordset(list(vals))
            if stored() == before:
                savepoint.close(rollback=True)
        return True
