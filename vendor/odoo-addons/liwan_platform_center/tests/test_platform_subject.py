# Part of Odoo. See LICENSE file for full copyright and licensing details.
import importlib.util
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

from psycopg2 import IntegrityError

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

SUBJECT_FIELD = 'liwan_platform_actor_subject'


@tagged('post_install', '-at_install', 'liwan')
class TestPlatformSubject(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.users = cls.env['res.users'].with_context(no_reset_password=True)

    def make_user(self, login, **values):
        return self.users.create({'name': login, 'login': login, **values})

    def assert_uuid(self, subject):
        self.assertEqual(str(UUID(subject)), subject)
        self.assertEqual(UUID(subject).version, 4)

    def test_accounts_get_unique_uuid_subjects_including_a_batch(self):
        self.assertIn(SUBJECT_FIELD, self.users._fields, 'vendor accounts need a permanent subject')
        users = self.users.create([
            {'name': 'Subject first', 'login': 'subject_first'},
            {'name': 'Subject second', 'login': 'subject_second'},
        ])
        subjects = users.mapped(SUBJECT_FIELD)
        self.assertEqual(len(set(subjects)), 2)
        for subject in subjects:
            self.assert_uuid(subject)

    def test_subject_survives_profile_changes_archive_and_cache_reload(self):
        user = self.make_user('subject_stable')
        subject = user[SUBJECT_FIELD]
        user.write({'name': 'Renamed person', 'login': 'subject_renamed', 'email': 'renamed@example.invalid'})
        user.active = False
        user.active = True
        self.env.flush_all()
        user.invalidate_recordset([SUBJECT_FIELD])
        self.assertEqual(user[SUBJECT_FIELD], subject)

    def test_explicit_subjects_are_refused_on_create_and_write_even_for_root(self):
        user = self.make_user('subject_immutable')
        subject = user[SUBJECT_FIELD]
        for value in (str(uuid4()), subject, False):
            with self.subTest(value=value):
                with self.assertRaises(ValidationError):
                    self.make_user('subject_injected', **{SUBJECT_FIELD: value})
                with self.assertRaises(ValidationError):
                    user.write({SUBJECT_FIELD: value})
        self.assertEqual(user[SUBJECT_FIELD], subject)

    def test_context_defaults_cannot_select_an_account_subject(self):
        injected = str(uuid4())
        users = self.users.with_context(**{f'default_{SUBJECT_FIELD}': injected})
        defaults = users.default_get([SUBJECT_FIELD])
        self.assert_uuid(defaults[SUBJECT_FIELD])
        self.assertNotEqual(defaults[SUBJECT_FIELD], injected)
        first = users.create({'name': 'Context first', 'login': 'subject_context_first'})
        second = users.create({'name': 'Context second', 'login': 'subject_context_second'})
        self.assertNotEqual(first[SUBJECT_FIELD], injected)
        self.assertNotEqual(second[SUBJECT_FIELD], injected)
        self.assertNotEqual(first[SUBJECT_FIELD], second[SUBJECT_FIELD])

    def test_database_uniqueness_refuses_even_a_random_generator_collision(self):
        collision = UUID('d5f5cb82-7647-4427-90f6-913401656b4b')
        with patch('odoo.addons.liwan_platform_center.models.res_users.uuid4', return_value=collision):
            self.make_user('subject_collision_first')
            with mute_logger('odoo.sql_db'), self.assertRaises(IntegrityError), self.env.cr.savepoint():
                self.make_user('subject_collision_second')

    def test_copy_and_recreated_account_never_adopt_original_subject(self):
        user = self.make_user('subject_original')
        original = user[SUBJECT_FIELD]
        copied = user.copy({'login': 'subject_copy'})
        self.assert_uuid(copied[SUBJECT_FIELD])
        self.assertNotEqual(copied[SUBJECT_FIELD], original)
        with self.assertRaises(ValidationError):
            user.copy({'login': 'subject_copy_injected', SUBJECT_FIELD: original})
        user.unlink()
        recreated = self.make_user('subject_original')
        self.assertNotEqual(recreated[SUBJECT_FIELD], original)

    def test_protected_account_service_also_generates_and_protects_subjects(self):
        user = self.users._liwan_access_create({'name': 'Protected person', 'login': 'subject_protected'})
        self.assert_uuid(user[SUBJECT_FIELD])
        with self.assertRaises(ValidationError):
            self.users._liwan_access_create({
                'name': 'Injected person', 'login': 'subject_protected_injected', SUBJECT_FIELD: str(uuid4()),
            })
        with self.assertRaises(ValidationError):
            user._liwan_access_write({SUBJECT_FIELD: str(uuid4())}, 'access.users.grant')

    def test_only_own_subject_is_readable_to_a_regular_user(self):
        first = new_test_user(
            self.env, login='subject_reader', groups='base.group_user,base.group_allow_export',
        )
        second = self.make_user('subject_hidden')
        self.assertEqual(first.with_user(first)[SUBJECT_FIELD], first[SUBJECT_FIELD])
        self.assertEqual(first.with_user(first).export_data([SUBJECT_FIELD])['datas'], [[first[SUBJECT_FIELD]]])
        with self.assertRaises(AccessError):
            second.with_user(first).read([SUBJECT_FIELD])
        with self.assertRaises(AccessError):
            second.with_user(first).export_data([SUBJECT_FIELD])
        # Stock res.users.fields_get deliberately describes SELF_READABLE_FIELDS even on an empty recordset.
        # Metadata exposure permits the own-account form; it does not grant another account's value.
        metadata = self.users.with_user(first).fields_get([SUBJECT_FIELD])[SUBJECT_FIELD]
        self.assertTrue(metadata['readonly'])
        self.assertFalse(metadata['searchable'])
        with self.assertRaises(ValidationError):
            first.with_user(first).write({SUBJECT_FIELD: str(uuid4())})
        with self.assertRaises(AccessError):
            self.users.with_user(first)._liwan_initialize_platform_subjects()

    def test_non_system_access_administrator_can_still_create_an_invitee(self):
        company = self.env.company
        administrator = new_test_user(
            self.env, login='subject_access_admin',
            groups='liwan_core.group_employee', company_id=company.id, company_ids=[company.id],
        )
        partner = self.env['res.partner'].create({
            'name': 'New invitee', 'email': 'subject_invitee@example.invalid', 'company_id': company.id,
        })
        service = self.env['liwan.access.service'].with_context(allowed_company_ids=[company.id])
        actor_service = service.with_user(administrator)
        self.assertFalse(actor_service._liwan_has_capability(administrator, 'access.users.grant'))
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            actor_service._liwan_create_invitee('New invitee', 'subject_invitee@example.invalid', partner.id)
        self.assertFalse(self.users.search([('login', '=', 'subject_invitee@example.invalid')]))
        # Use the canonical company-scoped built-in role assignment, not a legacy capability group alone.
        service._liwan_replace_assignments(administrator, [{
            'role_id': self.env.ref('liwan_core.role_system_admin').id, 'company_id': company.id,
        }])
        self.assertFalse(administrator.has_group('base.group_system'))
        self.assertTrue(actor_service._liwan_has_capability(administrator, 'access.users.grant'))
        actor_service._liwan_require_capability('access.users.grant')
        provisioner_subject = administrator[SUBJECT_FIELD]
        with self.assertRaises(ValidationError):
            self.users.with_user(administrator)._liwan_access_create({
                'name': 'Impersonated invitee', 'login': 'subject_impersonated@example.invalid',
                SUBJECT_FIELD: provisioner_subject,
            })
        self.assertFalse(self.users.search([('login', '=', 'subject_impersonated@example.invalid')]))
        user = actor_service._liwan_create_invitee(
            'New invitee', 'subject_invitee@example.invalid', partner.id,
        )
        self.assertEqual(user.partner_id.id, partner.id)
        subject = user.with_env(self.env)[SUBJECT_FIELD]
        self.assert_uuid(subject)
        self.assertNotEqual(subject, provisioner_subject)
        with self.assertRaises(ValidationError):
            user._liwan_access_write({SUBJECT_FIELD: provisioner_subject}, 'access.users.grant')
        self.assertEqual(user.with_env(self.env)[SUBJECT_FIELD], subject)

    def test_migration_preserves_restored_subjects_and_covers_inactive_users(self):
        self.make_user('subject_archived', active=False)
        users = self.users.with_context(active_test=False).search([])
        before = {user.id: user[SUBJECT_FIELD] for user in users}
        migration_path = Path(__file__).parents[1] / 'migrations/19.0.1.3.0/post-platform-subject.py'
        spec = importlib.util.spec_from_file_location('platform_subject_migration', migration_path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        migration.migrate(self.env.cr, '19.0.1.2.0')
        migration.migrate(self.env.cr, '19.0.1.2.0')
        migration.migrate(None, None)
        users.invalidate_recordset([SUBJECT_FIELD])
        self.assertEqual({user.id: user[SUBJECT_FIELD] for user in users}, before)
        self.assertEqual(len(set(before.values())), len(before))
        for subject in before.values():
            self.assert_uuid(subject)
