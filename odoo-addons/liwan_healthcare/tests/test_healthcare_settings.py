# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest.mock import patch

from psycopg2 import IntegrityError

from odoo.exceptions import AccessError
from odoo.fields import Command
from odoo.tests import tagged
from odoo.tools import convert_file, mute_logger

from .common import ROLES, HealthcareBranchFixture
from odoo.addons.liwan_api.tests.common import LiwanApiCase, set_probe_feature
from odoo.addons.liwan_healthcare.controllers.settings import READ_CAPABILITIES
from odoo.addons.liwan_healthcare.models.access_service import PERMISSIONS

SETTINGS = '/api/v1/healthcare/settings'
MANAGER_ROLE = 'liwan_healthcare.role_healthcare_manager'
# The approved keys, defaults and options, written out here on purpose: they are the wire contract
# (packages/contracts/src/healthcare/settings.ts), so a change of the addon's constants must change both.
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
OPTIONS = {
    'patient_sharing': ['establishment', 'branch'],
    'identity_required': ['required', 'optional'],
    'record_visibility': ['care_team', 'specialty', 'company'],
    'confidential_presence': ['hidden', 'shown'],
    'visiting_note_policy': ['supervisor_signature', 'account_required'],
    'expired_license_policy': ['warn', 'blocked'],
    'unsigned_note_reminder_hours': {'min': 0, 'max': 720},
    'prescription_valid_days': {'min': 1, 'max': 365},
    'clinical_retention_years': {'min': 1, 'max': 50},
    'file_number_prefix': {'pattern': '[A-Z0-9]{1,10}', 'max_length': 10},
}
DEFAULT_BODY = {'values': DEFAULTS, 'defaults': DEFAULTS, 'options': OPTIONS, 'revision': 0}
# Another valid value of every setting.
CHANGED = {
    'patient_sharing': 'branch',
    'file_number_prefix': 'CLINIC2026',
    'identity_required': 'required',
    'record_visibility': 'specialty',
    'break_glass': False,
    'confidential_presence': 'shown',
    'walk_in_encounters': False,
    'finish_requires_signed_note': False,
    'finish_requires_diagnosis': True,
    'unsigned_note_reminder_hours': 0,
    'visiting_note_policy': 'account_required',
    'expired_license_policy': 'blocked',
    'prescription_valid_days': 365,
    'clinical_retention_years': 50,
}


@tagged('post_install', '-at_install', 'liwan')
class TestHealthcareSettings(HealthcareBranchFixture, LiwanApiCase):
    """The settings of one company over HTTP, and the one setting every branch of the tenant shares."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        manager_role = cls.env.ref(MANAGER_ROLE)
        cls.manager = cls._member('hc_settings_manager', manager_role)
        cls.branch_manager = cls._member('hc_settings_branch', manager_role, granted_in=cls.branch)
        cls.Settings = cls.env['liwan.healthcare.settings']
        cls.tenant_settings = cls.env.ref('liwan_healthcare.tenant_settings')

    def setUp(self):
        super().setUp()
        set_probe_feature(self, key='healthcare.enabled')

    def _sign_in(self, user, company=None):
        """Open a session of USER that works in COMPANY, the parent by default."""
        user.company_id = company or self.parent
        self.authenticate(user.login, f'{user.login}_pw')

    def _patch(self, values, revision=0):
        return self.api('PATCH', SETTINGS, json={'revision': revision, 'values': values})

    def _saved(self, values, revision=0):
        response = self._patch(values, revision)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def _assert_refused(self, response, status, code, field=None):
        body = response.json()
        self.assertEqual((response.status_code, body.get('code'), body.get('field')), (status, code, field), response.text)
        self.assertNotIn('values', body)

    def _assert_nothing_stored(self):
        self.assertFalse(self.Settings.search([]))
        self.assertEqual(self.tenant_settings.patient_sharing, 'establishment')

    def _as(self, record, user, *companies):
        """RECORD in an environment of USER whose working company is the first of COMPANIES."""
        return record.with_user(user).with_context(allowed_company_ids=[company.id for company in companies])

    def _row(self, company):
        return self.Settings.search([('company_id', '=', company.id)])

    def test_a_company_that_never_saved_reads_the_documented_defaults(self):
        for user, company in ((self.manager, self.parent), (self.branch_manager, self.branch)):
            with self.subTest(company=company.name):
                self._sign_in(user, company)
                response = self.api('GET', SETTINGS)
                self.assertEqual((response.status_code, response.json()), (200, DEFAULT_BODY))
        self._assert_nothing_stored()

    def test_the_first_save_creates_the_row_as_the_caller(self):
        self._sign_in(self.manager)
        saved = self._saved({'prescription_valid_days': 60})
        self.assertEqual(saved, {**DEFAULT_BODY, 'values': {**DEFAULTS, 'prescription_valid_days': 60}, 'revision': 1})
        self.assertEqual(self.api('GET', SETTINGS).json(), saved)
        row = self.Settings.search([])
        self.assertEqual((row.company_id, row.create_uid, row.revision), (self.parent, self.manager, 1))

    def test_every_setting_is_saved_and_a_partial_save_keeps_the_rest(self):
        self.assertEqual(set(CHANGED), set(DEFAULTS))
        self._sign_in(self.manager)
        self.assertEqual(self._saved(CHANGED), {**DEFAULT_BODY, 'values': CHANGED, 'revision': 1})
        values = {**CHANGED, 'break_glass': True, 'patient_sharing': 'establishment'}
        saved = self._saved({'break_glass': True, 'patient_sharing': 'establishment'}, revision=1)
        self.assertEqual(saved, {**DEFAULT_BODY, 'values': values, 'revision': 2})
        self.assertEqual(self.api('GET', SETTINGS).json(), saved)
        self.assertEqual(len(self.Settings.search([])), 1)

    def test_a_reminder_of_zero_hours_is_stored_as_off(self):
        self._sign_in(self.manager)
        self.assertEqual(self._saved({'unsigned_note_reminder_hours': 0})['values'], {**DEFAULTS, 'unsigned_note_reminder_hours': 0})
        self.assertEqual(self._row(self.parent).unsigned_note_reminder_hours, 0)
        self.assertEqual(self.api('GET', SETTINGS).json()['values']['unsigned_note_reminder_hours'], 0)

    def test_a_save_based_on_a_stale_read_is_a_conflict(self):
        self._sign_in(self.manager)
        self._assert_refused(self._patch({'patient_sharing': 'branch', 'break_glass': False}, revision=1), 409, 'conflict')
        self._assert_nothing_stored()
        saved = self._saved({'prescription_valid_days': 60})
        self._assert_refused(self._patch({'patient_sharing': 'branch', 'break_glass': False}), 409, 'conflict')
        self.assertEqual(self.api('GET', SETTINGS).json(), saved)

    def test_two_first_saves_at_once_leave_one_row_and_a_conflict(self):
        """The other save commits between the read of the row and its creation, so the unique constraint answers."""
        self._sign_in(self.manager)
        saved = self._saved({'prescription_valid_days': 60})
        with patch.object(type(self.Settings), '_liwan_current', lambda model: model.browse()), mute_logger('odoo.sql_db'):
            response = self._patch({'patient_sharing': 'branch', 'prescription_valid_days': 90})
        self._assert_refused(response, 409, 'conflict')
        self.assertEqual(self.api('GET', SETTINGS).json(), saved)
        self.assertEqual(self.tenant_settings.patient_sharing, 'establishment')
        self.assertEqual(len(self.Settings.search([])), 1)

    def test_an_invalid_value_is_a_422_naming_the_field_and_stores_nothing(self):
        self._sign_in(self.manager)
        invalid = [
            ('clinical_retention_years', 0), ('clinical_retention_years', 51), ('clinical_retention_years', 10.5),
            ('clinical_retention_years', '10'), ('clinical_retention_years', True), ('clinical_retention_years', None),
            ('unsigned_note_reminder_hours', -1), ('unsigned_note_reminder_hours', 721),
            ('prescription_valid_days', -1), ('prescription_valid_days', 0), ('prescription_valid_days', 366),
            ('file_number_prefix', ''), ('file_number_prefix', 'p'), ('file_number_prefix', 'P-1'),
            ('file_number_prefix', 'P\n'), ('file_number_prefix', 'ABCDEFGHIJK'), ('file_number_prefix', 1),
            ('file_number_prefix', None), ('record_visibility', 'clinic'), ('unknown', 1), ('company_id', self.parent.id),
            ('revision', 1),
        ]
        invalid += [(name, value) for name in OPTIONS if isinstance(OPTIONS[name], list) for value in ('other', None, True, [])]
        invalid += [(name, value) for name in DEFAULTS if DEFAULTS[name] in (True, False) for value in ('yes', 1, 0, None)]
        for name, value in invalid:
            with self.subTest(name=name, value=value):
                # A valid setting beside the invalid one is not saved either.
                self._assert_refused(self._patch({'identity_required': 'required', name: value}), 422, 'invalid', name)
        self._assert_nothing_stored()

    def test_an_invalid_envelope_is_a_422(self):
        self._sign_in(self.manager)
        values = {'break_glass': False}
        for payload, field in (
            ({}, 'revision'), ({'values': values}, 'revision'), ({'revision': 0}, 'values'),
            ({'revision': 0, 'values': {}}, 'values'), ({'revision': 0, 'values': [values]}, 'values'),
            ({'revision': -1, 'values': values}, 'revision'), ({'revision': '0', 'values': values}, 'revision'),
            ({'revision': False, 'values': values}, 'revision'),
            ({'revision': 0, 'values': values, 'break_glass': False}, 'break_glass'),
        ):
            with self.subTest(payload=payload):
                self._assert_refused(self.api('PATCH', SETTINGS, json=payload), 422, 'invalid', field)
        self._assert_nothing_stored()

    def test_the_database_refuses_what_the_parser_refuses(self):
        for name, value in (
            ('clinical_retention_years', 0), ('clinical_retention_years', 51), ('unsigned_note_reminder_hours', -1),
            ('unsigned_note_reminder_hours', 721), ('prescription_valid_days', 0), ('prescription_valid_days', 366),
            ('file_number_prefix', 'p'), ('file_number_prefix', 'ABCDEFGHIJK'),
        ):
            with (
                self.subTest(name=name, value=value), mute_logger('odoo.sql_db'),
                self.assertRaises(IntegrityError), self.cr.savepoint(),
            ):
                self.Settings.create({'company_id': self.parent.id, name: value})

    def test_a_holder_of_any_capability_reads_and_only_the_settings_manager_writes(self):
        self.assertEqual(set(READ_CAPABILITIES), PERMISSIONS)
        readers = [self._member(f'{key}_settings', self.env.ref(f'liwan_healthcare.role_{key}'))
                   for key in ROLES if key != 'healthcare_manager']
        self.assertEqual(len(readers), 5)
        # The one capability besides the settings that does not bring patients.read: its holder reads through its own ACL row.
        audit = self.env['liwan.access.permission'].search([('key', '=', 'healthcare.audit.read')])
        readers.append(self._member('hc_settings_audit', self.env['liwan.access.role'].create({
            'key': 'hc_audit_only', 'name_ar': 'مدقق سجل الاطلاع', 'name_en': 'Access log auditor', 'type': 'custom',
            'company_id': self.parent.id, 'permission_ids': [Command.set(audit.ids)],
        })))
        for user in readers:
            with self.subTest(user.login):
                self._sign_in(user)
                response = self.api('GET', SETTINGS)
                self.assertEqual((response.status_code, response.json()), (200, DEFAULT_BODY))
                for revision in (0, 7):
                    self._assert_refused(self._patch({'break_glass': False}, revision), 403, 'forbidden')
        self._assert_nothing_stored()

    def test_nobody_without_a_healthcare_capability_reads_or_writes(self):
        # Even the application manager's role gives vendor support nothing here.
        support = self._member('hc_settings_support', self.env.ref(MANAGER_ROLE))
        support.group_ids += self.env.ref('liwan_core.group_vendor_support')
        for user in (self.admin, support, self._member('hc_settings_employee', self.env.ref('liwan_core.role_employee'))):
            with self.subTest(user.login):
                self._sign_in(user)
                self._assert_refused(self.api('GET', SETTINGS), 403, 'forbidden')
                self._assert_refused(self._patch({'break_glass': False}), 403, 'forbidden')
        self._assert_nothing_stored()

    def test_a_closed_feature_refuses_the_application_manager(self):
        set_probe_feature(self, key='healthcare.enabled', enabled=False)
        self._sign_in(self.manager)
        for response in (self.api('GET', SETTINGS), self._patch({'break_glass': False})):
            self.assertEqual((response.status_code, response.json()['code']), (403, 'feature_not_included'))
        self._assert_nothing_stored()

    def test_each_company_keeps_its_own_row(self):
        self._sign_in(self.manager)
        parent = self._saved({'record_visibility': 'company', 'clinical_retention_years': 20})
        self._sign_in(self.branch_manager, self.branch)
        self.assertEqual(self.api('GET', SETTINGS).json(), DEFAULT_BODY)
        branch = self._saved({'clinical_retention_years': 5})
        self.assertEqual(branch['values'], {**DEFAULTS, 'clinical_retention_years': 5})
        self.assertEqual(self._row(self.branch).clinical_retention_years, 5)
        self._sign_in(self.manager)
        self.assertEqual(self.api('GET', SETTINGS).json(), parent)

    def test_the_record_rule_keeps_another_company_out(self):
        as_branch = self._as(self.Settings, self.branch_manager, self.branch)
        with self.assertRaises(AccessError):
            as_branch.create({'company_id': self.parent.id})
        self._assert_nothing_stored()
        self._sign_in(self.manager)
        self._saved({'clinical_retention_years': 20})
        row = self._row(self.parent)
        self.assertFalse(as_branch.search([]))
        with self.assertRaises(AccessError):
            as_branch.browse(row.id).write({'clinical_retention_years': 1})
        self.assertEqual(row.clinical_retention_years, 20)

    def test_a_branch_only_manager_reaches_nothing_of_the_parent(self):
        """The session works in the parent, where the account holds no healthcare role: neither the saved values nor the
        defaults are answered."""
        self._sign_in(self.manager)
        saved = self._saved({'patient_sharing': 'branch', 'clinical_retention_years': 20})
        self._sign_in(self.branch_manager)
        self._assert_refused(self.api('GET', SETTINGS), 403, 'forbidden')
        for revision in (1, 7):
            self._assert_refused(self._patch({'clinical_retention_years': 1}, revision), 403, 'forbidden')
        self._assert_refused(self._patch({'patient_sharing': 'establishment'}, revision=1), 403, 'forbidden')
        self._sign_in(self.manager)
        self.assertEqual(self.api('GET', SETTINGS).json(), saved)

    def test_patient_sharing_is_written_from_the_root_company_and_read_everywhere(self):
        both = self._member('hc_settings_both', self.env.ref(MANAGER_ROLE))
        self.env['liwan.access.assignment'].create({
            'user_id': both.id, 'company_id': self.branch.id, 'role_id': self.env.ref(MANAGER_ROLE).id,
        })
        for user in (self.branch_manager, both):
            with self.subTest(user.login):
                self._sign_in(user, self.branch)
                refused = self._patch({'clinical_retention_years': 5, 'patient_sharing': 'branch'})
                self._assert_refused(refused, 403, 'forbidden', 'patient_sharing')
                # The branch has no row, so revision 7 is stale: the missing right is answered, not the conflict.
                self._assert_refused(self._patch({'patient_sharing': 'branch'}, revision=7), 403, 'forbidden', 'patient_sharing')
                self._assert_nothing_stored()
        self._sign_in(both)
        self.assertEqual(self._saved({'patient_sharing': 'branch'})['values'], {**DEFAULTS, 'patient_sharing': 'branch'})
        self.assertEqual(self.tenant_settings.patient_sharing, 'branch')
        self._sign_in(self.branch_manager, self.branch)
        self.assertEqual(self.api('GET', SETTINGS).json(), {
            **DEFAULT_BODY, 'values': {**DEFAULTS, 'patient_sharing': 'branch'},
        })

    def test_the_tenant_record_refuses_a_write_from_outside_the_root_company_on_any_path(self):
        for companies, field in (((self.branch,), 'patient_sharing'), ((self.parent, self.branch), None)):
            with self.subTest(company=companies[0].name):
                record = self._as(self.tenant_settings, self.branch_manager, *companies)
                with self.assertRaises(AccessError) as caught:
                    record.write({'patient_sharing': 'branch'})
                self.assertEqual(getattr(caught.exception, 'code', 'forbidden'), 'forbidden')
                self.assertEqual(getattr(caught.exception, 'field', None), field)
                self.assertEqual(self.tenant_settings.patient_sharing, 'establishment')
        self._as(self.tenant_settings, self.manager, self.parent, self.branch).write({'patient_sharing': 'branch'})
        self.assertEqual(self.tenant_settings.patient_sharing, 'branch')

    def test_loading_the_data_file_creates_the_tenant_record_once_and_keeps_its_value(self):
        def load(mode):
            convert_file(self.env, 'liwan_healthcare', 'data/healthcare_settings.xml', {}, mode)
            return self.env['liwan.healthcare.tenant.settings'].search([])

        self.tenant_settings.patient_sharing = 'branch'
        self.assertEqual(load('update'), self.tenant_settings)
        self.assertEqual(self.tenant_settings.patient_sharing, 'branch')
        self.tenant_settings.unlink()
        self.assertEqual(load('init').patient_sharing, 'establishment')

    def test_the_acl_of_both_models(self):
        company_row = self.Settings.create({'company_id': self.parent.id})
        employee = self._member('hc_acl_employee', self.env.ref('liwan_core.role_employee'))
        expected = [(user, {self.parent}, set(), set()) for user in (self.admin, employee)]
        expected += [
            (self._member(f'{key}_acl', self.env.ref(f'liwan_healthcare.role_{key}')), {self.parent}, {'read'}, {'read'})
            for key in ROLES if key != 'healthcare_manager'
        ]
        self.assertEqual(len(expected), 7)
        # The tenant record's own guard, not its ACL, refuses the write of a branch-only manager.
        expected += [
            (self.manager, {self.parent}, {'read', 'write', 'create'}, {'read', 'write'}),
            (self.branch_manager, {self.parent, self.branch}, set(), {'read', 'write'}),
        ]
        for user, companies, company_operations, tenant_operations in expected:
            for company in companies:
                for record, operations in ((company_row, company_operations), (self.tenant_settings, tenant_operations)):
                    with self.subTest(user=user.login, company=company.name, model=record._name):
                        seen = self._as(record, user, company)
                        allowed = {name for name in ('read', 'write', 'create', 'unlink') if seen.has_access(name)}
                        self.assertEqual(allowed, operations)
