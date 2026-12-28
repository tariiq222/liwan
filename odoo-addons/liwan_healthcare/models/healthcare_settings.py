# Part of Odoo. See LICENSE file for full copyright and licensing details.
from psycopg2.errors import UniqueViolation

from odoo import api, fields, models
from odoo.exceptions import AccessError

from .access_service import PERMISSIONS, SETTINGS_MANAGE
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

ENUMS = {
    # establishment: every branch finds the same patient file; branch: a file belongs to the branch that opened it.
    'patient_sharing': ('establishment', 'branch'),
    'identity_required': ('required', 'optional'),
    # Who reads a clinical file besides its capability: the care team, the specialty or the whole company.
    'record_visibility': ('care_team', 'specialty', 'company'),
    # Whether a reader without the confidential capability learns that a confidential note exists.
    'confidential_presence': ('hidden', 'shown'),
    # How a visiting practitioner's note is signed: by the supervisor, or by the visitor, who then needs an account.
    'visiting_note_policy': ('supervisor_signature', 'account_required'),
    'expired_license_policy': ('warn', 'blocked'),
}
# Inclusive (min, max) of every numeric setting; the database CHECKs and the API parser read this one table.
RANGES = {
    # 0: the reminder is off.
    'unsigned_note_reminder_hours': (0, 720),
    'prescription_valid_days': (1, 365),
    'clinical_retention_years': (1, 50),
}
BOOLEANS = ('break_glass', 'walk_in_encounters', 'finish_requires_signed_note', 'finish_requires_diagnosis')
FILE_NUMBER_PREFIX_MAX_LENGTH = 10
FILE_NUMBER_PREFIX_PATTERN = '[A-Z0-9]{1,%d}' % FILE_NUMBER_PREFIX_MAX_LENGTH
DEFAULTS = {
    'patient_sharing': 'establishment',
    'file_number_prefix': 'P',
    'identity_required': 'optional',
    'record_visibility': 'care_team',
    'break_glass': True,
    'confidential_presence': 'hidden',
    'walk_in_encounters': True,
    'finish_requires_signed_note': True,
    'finish_requires_diagnosis': False,
    'unsigned_note_reminder_hours': 24,
    'visiting_note_policy': 'supervisor_signature',
    'expired_license_policy': 'warn',
    'prescription_valid_days': 30,
    'clinical_retention_years': 10,
}
# The settings that bind every branch: kept once for the tenant and written from the root company.
TENANT_SETTINGS = ('patient_sharing',)


def _selection(name):
    return fields.Selection([(value, value) for value in ENUMS[name]], required=True, default=DEFAULTS[name])


def _range_check(name):
    low, high = RANGES[name]
    return models.Constraint(
        'CHECK(%s BETWEEN %d AND %d)' % (name, low, high), '%s must be between %d and %d' % (name, low, high),
    )


class LiwanHealthcareTenantSettings(models.Model):
    """The healthcare settings that every branch of the tenant shares: one record, installed with the defaults and changed
    only by a settings manager of the root company, whatever path the write takes."""
    _name = 'liwan.healthcare.tenant.settings'
    _description = 'LiwanOS healthcare tenant settings'
    _liwan_scope = 'tenant'

    patient_sharing = _selection('patient_sharing')

    @api.model
    def _liwan_current(self):
        return self.env.ref('liwan_healthcare.tenant_settings')

    def write(self, vals):
        # The capability group behind the ACL is the union of every company's grants, and the record has no company a rule
        # could compare, so the grant is checked here in the working company.
        if not self.env.is_superuser():
            self._liwan_require_root_manager(vals)
        return super().write(vals)

    @api.model
    def _liwan_require_root_manager(self, names):
        """403 ``forbidden`` unless the caller holds the settings capability in the working company and that company is the
        tenant's root; the second refusal names the first of the settings NAMES."""
        self.env['liwan.access.service']._liwan_require_capability(SETTINGS_MANAGE)
        if self.env.company != self.env['liwan.entitlement.service']._liwan_profile().root_company_id:
            code = 'forbidden'
            raise LiwanAccessRule(
                code, 'this setting is changed from the root company', field=next(iter(names), None), status=403,
            )


class LiwanHealthcareSettings(models.Model):
    """One company's healthcare policy. A company that never saved it has no row and uses ``DEFAULTS``; its first save
    creates the row. ``revision`` refuses a write based on a stale read."""
    _name = 'liwan.healthcare.settings'
    _description = 'LiwanOS healthcare settings'
    _liwan_scope = 'company'

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade')
    revision = fields.Integer(required=True, default=1)
    # What a new patient file number starts with.
    file_number_prefix = fields.Char(required=True, default=DEFAULTS['file_number_prefix'])
    identity_required = _selection('identity_required')
    record_visibility = _selection('record_visibility')
    break_glass = fields.Boolean(required=True, default=DEFAULTS['break_glass'])
    confidential_presence = _selection('confidential_presence')
    walk_in_encounters = fields.Boolean(required=True, default=DEFAULTS['walk_in_encounters'])
    finish_requires_signed_note = fields.Boolean(required=True, default=DEFAULTS['finish_requires_signed_note'])
    finish_requires_diagnosis = fields.Boolean(required=True, default=DEFAULTS['finish_requires_diagnosis'])
    unsigned_note_reminder_hours = fields.Integer(required=True, default=DEFAULTS['unsigned_note_reminder_hours'])
    visiting_note_policy = _selection('visiting_note_policy')
    expired_license_policy = _selection('expired_license_policy')
    prescription_valid_days = fields.Integer(required=True, default=DEFAULTS['prescription_valid_days'])
    # Counted from the last visit; nothing is destroyed automatically when it ends.
    clinical_retention_years = fields.Integer(required=True, default=DEFAULTS['clinical_retention_years'])

    _company_unique = models.Constraint('UNIQUE(company_id)', 'a company has one healthcare settings record')
    _revision_positive = models.Constraint('CHECK(revision > 0)', 'a saved revision must be positive')
    _reminder_range = _range_check('unsigned_note_reminder_hours')
    _prescription_range = _range_check('prescription_valid_days')
    _retention_range = _range_check('clinical_retention_years')
    _prefix_format = models.Constraint(
        "CHECK(file_number_prefix ~ '^%s$')" % FILE_NUMBER_PREFIX_PATTERN,
        'the file number prefix is 1 to %d of A-Z and 0-9' % FILE_NUMBER_PREFIX_MAX_LENGTH,
    )

    @api.model
    def _liwan_current(self):
        """The working company's row, or no row while it uses the defaults.

        Whoever holds no healthcare capability in that company is refused, so a row hidden from the caller never passes
        for the defaults.
        """
        service = self.env['liwan.access.service']
        if not any(service._liwan_has_capability(self.env.user, key) for key in PERMISSIONS):
            msg = 'forbidden'
            raise AccessError(msg)
        return self.search([('company_id', '=', self.env.company.id)], limit=1)

    @api.model
    def _liwan_effective(self):
        """Every setting that applies in the working company, by name. Never writes."""
        company = self._liwan_current() or DEFAULTS
        tenant = self.env['liwan.healthcare.tenant.settings']._liwan_current()
        return {name: (tenant if name in TENANT_SETTINGS else company)[name] for name in DEFAULTS}

    @api.model
    def _liwan_apply(self, values, revision):
        """Save the validated VALUES (some of ``DEFAULTS``) read at REVISION, 0 while the company never saved any.

        403 without the settings capability in the working company, or for a tenant setting outside the root company;
        409 ``conflict`` on a stale read. A refusal changes nothing.
        """
        self.env['liwan.access.service']._liwan_require_capability(SETTINGS_MANAGE)
        Tenant = self.env['liwan.healthcare.tenant.settings']
        tenant_values = {name: values[name] for name in TENANT_SETTINGS if name in values}
        if tenant_values:
            # Before the revision is compared: a stale read never hides a missing right.
            Tenant._liwan_require_root_manager(tenant_values)
        row = self._liwan_current()
        if revision != (row.revision if row else 0):
            raise self._liwan_stale()
        company_values = {name: value for name, value in values.items() if name not in tenant_values}
        try:
            with self.env.cr.savepoint():
                if row:
                    row.write({**company_values, 'revision': revision + 1})
                else:
                    self.create({**company_values, 'company_id': self.env.company.id})
                if tenant_values:
                    Tenant._liwan_current().write(tenant_values)
        except UniqueViolation as error:
            raise self._liwan_stale() from error

    @api.model
    def _liwan_stale(self):
        code = 'conflict'
        return LiwanAccessRule(code, 'healthcare settings changed; reload before saving', status=409)
