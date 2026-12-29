# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import AccessError

from odoo.addons.liwan_core.models.access_branch import BranchStrictCapabilities

PATIENTS_READ = 'healthcare.patients.read'
PATIENTS_MANAGE = 'healthcare.patients.manage'
ENCOUNTERS_MANAGE = 'healthcare.encounters.manage'
RECORDS_READ = 'healthcare.records.read'
RECORDS_WRITE = 'healthcare.records.write'
RECORDS_CONFIDENTIAL = 'healthcare.records.confidential'
RECORDS_BREAK_GLASS = 'healthcare.records.break_glass'
RECORDS_EXPORT = 'healthcare.records.export'
PRESCRIPTIONS_SIGN = 'healthcare.prescriptions.sign'
AUDIT_READ = 'healthcare.audit.read'
SETTINGS_MANAGE = 'healthcare.settings.manage'
# Every key under these prefixes reaches clinical content: a prescription is part of the clinical record.
CLINICAL_PREFIXES = ('healthcare.records.', 'healthcare.prescriptions.')

PERMISSIONS = frozenset({
    PATIENTS_READ, PATIENTS_MANAGE, ENCOUNTERS_MANAGE, RECORDS_READ, RECORDS_WRITE, RECORDS_CONFIDENTIAL,
    RECORDS_BREAK_GLASS, RECORDS_EXPORT, PRESCRIPTIONS_SIGN, AUDIT_READ, SETTINGS_MANAGE,
})
PERMISSION_DEPENDENCIES = {
    PATIENTS_MANAGE: {PATIENTS_READ},
    ENCOUNTERS_MANAGE: {PATIENTS_READ},
    RECORDS_READ: {PATIENTS_READ},
    RECORDS_WRITE: {RECORDS_READ},
    RECORDS_CONFIDENTIAL: {RECORDS_READ},
    RECORDS_BREAK_GLASS: {PATIENTS_READ},
    RECORDS_EXPORT: {RECORDS_READ},
    PRESCRIPTIONS_SIGN: {RECORDS_WRITE},
}
# Owner decision 2026-12-27. These six roles are the only built-in holders of a healthcare capability: the employee, the
# system administrator and vendor support hold none, and the application manager reads no clinical content.
PRACTITIONER_PERMISSIONS = frozenset({
    PATIENTS_READ, ENCOUNTERS_MANAGE, RECORDS_READ, RECORDS_WRITE, RECORDS_CONFIDENTIAL, RECORDS_BREAK_GLASS,
})
ROLE_PERMISSIONS = {
    'liwan_healthcare.role_healthcare_reception': frozenset({PATIENTS_READ, PATIENTS_MANAGE, ENCOUNTERS_MANAGE}),
    'liwan_healthcare.role_healthcare_practitioner': PRACTITIONER_PERMISSIONS,
    'liwan_healthcare.role_healthcare_prescriber': PRACTITIONER_PERMISSIONS | {PRESCRIPTIONS_SIGN},
    'liwan_healthcare.role_healthcare_nursing': PRACTITIONER_PERMISSIONS - {RECORDS_CONFIDENTIAL},
    'liwan_healthcare.role_healthcare_records_officer': frozenset({
        PATIENTS_READ, RECORDS_READ, RECORDS_EXPORT, RECORDS_BREAK_GLASS, AUDIT_READ,
    }),
    'liwan_healthcare.role_healthcare_manager': frozenset({SETTINGS_MANAGE, AUDIT_READ, PATIENTS_READ}),
}


class LiwanHealthcareAccessService(models.AbstractModel):
    _inherit = 'liwan.access.service'

    @api.model
    def _liwan_require_healthcare_reader(self):
        """403 ``forbidden`` unless the caller holds a healthcare capability in the working company: the ACL groups are the
        union of every company's grants, so they alone do not tell where a capability is held."""
        if not any(self._liwan_has_capability(self.env.user, key) for key in PERMISSIONS):
            msg = 'forbidden'
            raise AccessError(msg)

    @api.model
    def _liwan_branch_strict_definitions(self):
        # Clinical keys share the healthcare. prefix, so the general scope leaves them to the records scope, as HR leaves
        # payroll to its own: once the records scope is opened, the general switch alone still lets a branch inherit them,
        # and both switches close everything.
        return {**super()._liwan_branch_strict_definitions(),
                'healthcare': ('healthcare.', CLINICAL_PREFIXES), 'healthcare_records': (CLINICAL_PREFIXES, ())}

    @api.model
    def _liwan_branch_strict_default_scopes(self):
        # An inheritance rule or preset is written by an access administrator, who holds no healthcare key: clinical content
        # stays out of the branches until a holder of the settings capability opens it.
        return super()._liwan_branch_strict_default_scopes() | {'healthcare_records'}

    @api.model
    def _liwan_branch_strict_capabilities(self):
        # The application has one settings key: it reads and changes both switches.
        capabilities = BranchStrictCapabilities(SETTINGS_MANAGE, SETTINGS_MANAGE)
        return {**super()._liwan_branch_strict_capabilities(),
                'healthcare': capabilities, 'healthcare_records': capabilities}

    @api.model
    def _liwan_capability_definitions(self):
        return super()._liwan_capability_definitions() + tuple(
            {'key': key, 'owner': 'liwan_healthcare'} for key in sorted(PERMISSIONS)
        )

    @api.model
    def _liwan_permission_dependencies(self):
        dependencies = super()._liwan_permission_dependencies()
        for key, required in PERMISSION_DEPENDENCIES.items():
            dependencies[key] = dependencies.get(key, set()) | required
        return dependencies

    @api.model
    def _liwan_builtin_role_grants(self):
        grants = super()._liwan_builtin_role_grants()
        for role_xmlid, keys in ROLE_PERMISSIONS.items():
            grants[role_xmlid] = grants.get(role_xmlid, set()) | keys
        return grants
