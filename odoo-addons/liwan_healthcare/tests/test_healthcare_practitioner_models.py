# Part of Odoo. See LICENSE file for full copyright and licensing details.
from psycopg2 import IntegrityError

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

from .common import HealthcareBranchFixture

MANAGER_ROLE = 'liwan_healthcare.role_healthcare_manager'
RECEPTION_ROLE = 'liwan_healthcare.role_healthcare_reception'
GRADE = 'liwan.healthcare.practitioner.grade'
SPECIALTY = 'liwan.healthcare.specialty'
PRACTITIONER = 'liwan.healthcare.practitioner'


@tagged('post_install', '-at_install', 'liwan')
class TestHealthcarePractitionerModels(HealthcareBranchFixture, TransactionCase):
    """The therapists, grades and specialties: their constraints, and who reads and writes them through the ORM."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # A role counts in the company it was granted in and nowhere else.
        setup = cls._service(cls.admin)
        setup._liwan_update_branch_policy(setup._liwan_branch_policy()['version'], 'isolated', [])
        cls.root_manager = cls._member('hc_pract_root_manager', cls.env.ref(MANAGER_ROLE))
        cls.branch_manager = cls._member('hc_pract_branch_manager', cls.env.ref(MANAGER_ROLE), granted_in=cls.branch)
        cls.reception = cls._member('hc_pract_reception', cls.env.ref(RECEPTION_ROLE))
        cls.account = new_test_user(
            cls.env, login='hc_pract_account', name='Dr. Account', company_id=cls.parent.id,
            company_ids=[(6, 0, (cls.parent | cls.branch).ids)],
        )

    def _as(self, model, user, *companies):
        """MODEL in an environment of USER whose working company is the first of COMPANIES."""
        return self.env[model].with_user(user).with_context(allowed_company_ids=[company.id for company in companies])

    def _practitioner(self, company=None, **values):
        return self.env[PRACTITIONER].create({'company_id': (company or self.parent).id, 'kind': 'therapist', **values})

    def _specialty(self, company=None):
        return self.env[SPECIALTY].create({'company_id': (company or self.parent).id, 'name': 'Psychology'})

    def _assert_database_refuses(self, write):
        with mute_logger('odoo.sql_db'), self.assertRaises(IntegrityError), self.cr.savepoint():
            write()

    def test_a_practitioner_is_named_by_its_account_or_its_own_name(self):
        for values in (
            {'user_id': self.account.id, 'name': 'Visitor'}, {}, {'name': ''}, {'name': '  '},
        ):
            with self.subTest(values=values):
                self._assert_database_refuses(lambda values=values: self._practitioner(**values))
        by_account = self._practitioner(user_id=self.account.id)
        by_name = self._practitioner(name='Visitor')
        self.assertEqual((by_account.display_name, by_name.display_name), ('Dr. Account', 'Visitor'))
        self._assert_database_refuses(lambda: by_name.write({'user_id': self.reception.id}))
        by_name.write({'user_id': self.reception.id, 'name': False})
        self.assertEqual(by_name.display_name, self.reception.name)

    def test_one_practitioner_per_account_in_a_company(self):
        first = self._practitioner(user_id=self.account.id)
        self._assert_database_refuses(lambda: self._practitioner(user_id=self.account.id))
        # An archived practitioner still holds the account.
        first.active = False
        self._assert_database_refuses(lambda: self._practitioner(user_id=self.account.id))
        self.assertTrue(self._practitioner(self.branch, user_id=self.account.id))
        self.assertEqual(len(self._practitioner(name='Same name') | self._practitioner(name='Same name')), 2)

    def test_a_supervisor_is_another_practitioner_of_the_same_company(self):
        senior, junior = self._practitioner(name='Senior'), self._practitioner(name='Junior')
        elsewhere = self._practitioner(self.branch, name='Elsewhere')
        junior.supervisor_id = senior
        for practitioner, supervisor in ((senior, senior), (senior, elsewhere), (senior, junior)):
            with self.subTest(supervisor=supervisor.name), self.assertRaises(ValidationError) as caught:
                practitioner.supervisor_id = supervisor
            self.assertEqual((caught.exception.code, caught.exception.field), ('invalid', 'supervisor_id'))
            practitioner.invalidate_recordset()
        with self.assertRaises(ValidationError):
            self._practitioner(name='New', supervisor_id=elsewhere.id)

    def test_a_specialty_belongs_to_the_company_of_the_practitioner(self):
        specialty = self._specialty()
        self.assertEqual(self._practitioner(name='Own', specialty_id=specialty.id).specialty_id, specialty)
        with self.assertRaises(ValidationError) as caught:
            self._practitioner(name='Foreign', specialty_id=self._specialty(self.branch).id)
        self.assertEqual((caught.exception.code, caught.exception.field), ('invalid', 'specialty_id'))

    def _user(self, login, company=None, groups='base.group_user'):
        company = company or self.parent
        return new_test_user(self.env, login=login, groups=groups, company_id=company.id, company_ids=[(6, 0, company.ids)])

    def _assert_account_refused(self, write):
        with self.assertRaises(ValidationError) as caught, self.cr.savepoint():
            write()
        self.assertEqual((caught.exception.code, caught.exception.field), ('invalid', 'user_id'))

    def test_an_account_is_one_of_the_people_of_the_company_of_the_practitioner(self):
        outsider = self._user('hc_pract_outsider', self.branch)
        inactive = self._user('hc_pract_inactive')
        inactive.active = False
        portal = self._user('hc_pract_portal', groups='base.group_portal')
        support = self._user('hc_pract_support', groups='liwan_core.group_vendor_support')
        visitor = self._practitioner(name='Visitor')
        for user in (outsider, inactive, portal, support):
            with self.subTest(user=user.login):
                self._assert_account_refused(lambda user=user: self._practitioner(user_id=user.id))
                self._assert_account_refused(lambda user=user: visitor.write({'user_id': user.id, 'name': False}))
        self.assertEqual(self._practitioner(self.branch, user_id=outsider.id).user_id, outsider)

    def test_a_practitioner_returns_from_the_archive_with_a_valid_account(self):
        deactivated, departed = self._user('hc_pract_deactivated'), self._user('hc_pract_departed')
        gone = [self._practitioner(user_id=user.id) for user in (deactivated, departed)]
        deactivated.active = False
        departed.write({'company_ids': [(6, 0, self.branch.ids)], 'company_id': self.branch.id})
        for practitioner in gone:
            with self.subTest(user=practitioner.user_id.login):
                # Archiving and the other fields do not look at an account that is gone.
                practitioner.write({'active': False, 'license_number': 'L-1'})
                self._assert_account_refused(lambda practitioner=practitioner: practitioner.write({'active': True}))
                self._assert_account_refused(practitioner.action_unarchive)
                self.assertFalse(practitioner.active)
                practitioner.write({'user_id': False, 'name': 'Visitor'})
                practitioner.active = True
        valid = self._practitioner(user_id=self.account.id, active=False)
        valid.active = True
        self.assertTrue(valid.active)

    def test_only_a_settings_manager_of_the_working_company_writes(self):
        rows = {
            company: {
                SPECIALTY: self._specialty(company),
                PRACTITIONER: self._practitioner(company, name='Therapist'),
            } for company in (self.parent, self.branch)
        }
        new = {SPECIALTY: {'name': 'New'}, PRACTITIONER: {'name': 'New', 'kind': 'nurse'}}
        for user, companies in (
            (self.reception, (self.parent, self.branch)),
            (self.root_manager, (self.branch, self.parent)),
            (self.branch_manager, (self.parent, self.branch)),
        ):
            for model, values in new.items():
                with self.subTest(user=user.login, model=model):
                    seen = self._as(model, user, *companies)
                    with self.assertRaises(AccessError):
                        seen.create(values)
                    with self.assertRaises(AccessError):
                        seen.browse(rows[companies[0]][model].id).write({'name': 'Changed'})
        for user, company, other in (
            (self.root_manager, self.parent, self.branch), (self.branch_manager, self.branch, self.parent),
        ):
            for model, values in new.items():
                with self.subTest(user=user.login, model=model, company=company.name):
                    seen = self._as(model, user, company, other)
                    created = seen.create(values)
                    self.assertEqual(created.company_id, company)
                    created.write({'name': 'Changed', 'active': False})
                    self.assertEqual((created.name, created.active), ('Changed', False))
                    # Neither a row of the other company nor a move into it.
                    with self.assertRaises(AccessError):
                        seen.create({**values, 'company_id': other.id})
                    with self.assertRaises(AccessError):
                        created.write({'company_id': other.id})
                    with self.assertRaises(AccessError):
                        seen.browse(rows[other][model].id).write({'name': 'Changed'})

    def test_a_grade_is_written_from_the_root_company_only(self):
        grade = self.env[GRADE].create({'name': 'Consultant'})
        for user, companies in (
            (self.branch_manager, (self.branch, self.parent)),
            (self.branch_manager, (self.parent, self.branch)),
            (self.root_manager, (self.branch, self.parent)),
            (self.reception, (self.parent, self.branch)),
        ):
            with self.subTest(user=user.login, company=companies[0].name):
                seen = self._as(GRADE, user, *companies)
                for write in (
                    lambda: seen.create({'name': 'New'}),
                    lambda: seen.browse(grade.id).write({'name': 'Changed'}),
                    lambda: seen.browse(grade.id).update_field_translations('name', {'en_US': 'Changed'}),
                ):
                    with self.assertRaises(AccessError):
                        write()
        with self.assertRaises(AccessError) as caught:
            self._as(GRADE, self.branch_manager, self.branch).create({'name': 'New'})
        refusal = caught.exception
        self.assertEqual((refusal.status, refusal.code, refusal.field), (403, 'forbidden', 'name'))
        self.assertEqual(self.env[GRADE].search([]).mapped('name'), ['Consultant'])
        seen = self._as(GRADE, self.root_manager, self.parent, self.branch)
        created = seen.create({'name': 'Specialist', 'sequence': 1})
        seen.browse(grade.id).write({'active': False})
        seen.browse(grade.id).update_field_translations('name', {'en_US': 'Senior'})
        self.assertEqual((grade.name, grade.active), ('Senior', False))
        self.assertEqual(self._as(GRADE, self.reception, self.parent).search([]).ids, created.ids)

    def test_another_company_practitioner_is_hidden(self):
        """Every holder of a healthcare capability reads its own company's rows, the account's name included."""
        own = self._practitioner(user_id=self.account.id, specialty_id=self._specialty().id)
        self._practitioner(self.branch, name='Elsewhere', specialty_id=self._specialty(self.branch).id)
        for user in (self.reception, self.root_manager):
            with self.subTest(user.login):
                seen = self._as(PRACTITIONER, user, self.parent, self.branch).search([])
                self.assertEqual(seen.ids, own.ids)
                self.assertEqual((seen.display_name, seen.specialty_id.name), ('Dr. Account', 'Psychology'))
                self.assertEqual(self._as(SPECIALTY, user, self.parent, self.branch).search([]).ids, own.specialty_id.ids)
        employee = self._member('hc_pract_employee', self.env.ref('liwan_core.role_employee'))
        for user in (employee, self.admin):
            for model in (GRADE, SPECIALTY, PRACTITIONER):
                with self.subTest(user=user.login, model=model), self.assertRaises(AccessError):
                    self._as(model, user, self.parent).search([])

    def test_no_row_can_be_deleted(self):
        rows = (self.env[GRADE].create({'name': 'Consultant'}), self._specialty(), self._practitioner(name='Therapist'))
        for user in (self.root_manager, self.reception):
            for row in rows:
                with self.subTest(user=user.login, model=row._name), self.assertRaises(AccessError):
                    self._as(row._name, user, self.parent).browse(row.id).unlink()
