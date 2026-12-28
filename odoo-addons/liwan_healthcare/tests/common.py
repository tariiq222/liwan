# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.fields import Command
from odoo.tests import new_test_user

# The approved role matrix, written out here on purpose: a change of the addon's constants must change it too.
ROLES = {
    'healthcare_reception': {
        'healthcare.patients.read', 'healthcare.patients.manage', 'healthcare.encounters.manage',
    },
    'healthcare_practitioner': {
        'healthcare.patients.read', 'healthcare.encounters.manage', 'healthcare.records.read', 'healthcare.records.write',
        'healthcare.records.confidential', 'healthcare.records.break_glass',
    },
    'healthcare_prescriber': {
        'healthcare.patients.read', 'healthcare.encounters.manage', 'healthcare.records.read', 'healthcare.records.write',
        'healthcare.records.confidential', 'healthcare.records.break_glass', 'healthcare.prescriptions.sign',
    },
    'healthcare_nursing': {
        'healthcare.patients.read', 'healthcare.encounters.manage', 'healthcare.records.read', 'healthcare.records.write',
        'healthcare.records.break_glass',
    },
    'healthcare_records_officer': {
        'healthcare.patients.read', 'healthcare.records.read', 'healthcare.records.export',
        'healthcare.records.break_glass', 'healthcare.audit.read',
    },
    'healthcare_manager': {'healthcare.settings.manage', 'healthcare.audit.read', 'healthcare.patients.read'},
}

# The two branch-strictness switches: route to scope.
STRICTNESS_PATHS = {
    '/api/v1/healthcare/branch-strictness': 'healthcare',
    '/api/v1/healthcare/records/branch-strictness': 'healthcare_records',
}
# Each switch while the company has made no choice.
STRICTNESS_DEFAULTS = {'healthcare': False, 'healthcare_records': True}


class HealthcareBranchFixture:
    """A parent and a branch that inherits the prescriber and the application manager.

    ``clinician`` holds both roles in the parent and is a member of the branch; ``admin`` administers access only;
    ``manager`` holds the application manager in the parent and is no member of the branch, so opening a scope gives this
    account nothing.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.parent = cls.env.company
        cls.branch = cls.env['res.company'].create({'name': 'Healthcare branch', 'parent_id': cls.parent.id})
        inherited = cls.env.ref('liwan_healthcare.role_healthcare_prescriber') | cls.env.ref('liwan_healthcare.role_healthcare_manager')
        admin_role = cls.env.ref('liwan_core.role_system_admin')
        cls.clinician = cls._member('hc_strict_clinician', inherited)
        cls.admin = cls._member('hc_strict_admin', admin_role)
        cls.manager = cls._member(
            'hc_root_manager', cls.env.ref('liwan_healthcare.role_healthcare_manager'), companies=cls.parent)
        setup = cls._service(cls.admin)
        setup._liwan_update_branch_policy(setup._liwan_branch_policy()['version'], 'inherited', [
            {'id': cls.branch.id, 'inherit': True, 'role_ids': inherited.ids},
        ])
        cls.service = cls._service(cls.clinician)

    @classmethod
    def _member(cls, login, roles, companies=None, granted_in=None):
        """A user homed in the parent, member of both companies unless ``companies`` says less, holding ``roles`` in the
        parent or in ``granted_in``."""
        user = new_test_user(
            cls.env, login=login, password=f'{login}_pw', groups='base.group_user', company_id=cls.parent.id,
            company_ids=[Command.set((companies or cls.parent | cls.branch).ids)],
        )
        cls.env['liwan.access.assignment'].create([
            {'user_id': user.id, 'company_id': (granted_in or cls.parent).id, 'role_id': role.id} for role in roles
        ])
        return user

    @classmethod
    def _service(cls, user):
        return cls.env['liwan.access.service'].with_user(user).with_context(
            allowed_company_ids=[cls.parent.id, cls.branch.id],
        )
