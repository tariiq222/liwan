# Part of Odoo. See LICENSE file for full copyright and licensing details.
import importlib.util
from pathlib import Path

from odoo import Command
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

ROOT_VAT = '300000000000003'
NEW_VAT = '310000000000003'
MIGRATION = Path(__file__).parents[1] / 'migrations' / '19.0.1.26.0' / 'post-branch-identity.py'
BEFORE = '19.0.1.25.0'


def load_migration():
    spec = importlib.util.spec_from_file_location('post_branch_identity', MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class BranchIdentityCase(TransactionCase):
    """A Saudi establishment: a root with a VAT number, an active branch and an archived one."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.saudi = cls.env.ref('base.sa')
        cls.emirates = cls.env.ref('base.ae')
        cls.root = cls.env['res.company'].create({'name': 'Identity root', 'country_id': cls.saudi.id, 'vat': ROOT_VAT})
        cls.active, cls.archived = cls.env['res.company'].create([
            {'name': f'Identity {name} branch', 'parent_id': cls.root.id} for name in ('active', 'archived')
        ])
        cls.env.flush_all()
        cls.archived.active = False
        cls.env.flush_all()

    def assert_identity(self, companies, vat=ROOT_VAT, country=None):
        """Each company and its partner hold ``vat`` and ``country`` in the database, not only in the cache."""
        self.env.flush_all()
        self.env.invalidate_all()
        for company in companies:
            for record in (company, company.partner_id):
                with self.subTest(record=record.display_name, model=record._name):
                    self.assertEqual((record.vat, record.country_id), (vat, country or self.saudi))

    def assert_refused(self, code, write):
        with self.assertRaises(LiwanAccessRule) as raised, self.cr.savepoint():
            write()
        self.assertEqual((raised.exception.code, raised.exception.status), (code, 403))
        self.env.invalidate_all()


@tagged('post_install', '-at_install', 'liwan')
class TestBranchIdentity(BranchIdentityCase):
    """A branch's VAT number and country are its root's, on the company and on its partner."""

    def member(self, login, company, role):
        user = new_test_user(
            self.env, login=login, groups='liwan_core.group_employee',
            company_id=company.id, company_ids=[Command.set(company.ids)],
        )
        self.env['liwan.access.service']._liwan_replace_assignments(user, [
            {'role_id': self.env.ref(f'liwan_core.{role}').id, 'company_id': company.id},
        ])
        return user

    def test_a_branch_of_a_name_and_a_parent_carries_the_identity_of_its_root(self):
        self.assert_identity(self.active)
        nested = self.env['res.company'].create({'name': 'Identity nested branch', 'parent_id': self.active.id})
        self.assert_identity(nested)

    def test_a_branch_of_a_context_default_parent_carries_it_too(self):
        branch = self.env['res.company'].with_context(default_parent_id=self.root.id).create({'name': 'Identity default parent'})
        self.assertEqual((branch.parent_id, branch.currency_id), (self.root, self.root.currency_id))
        self.assert_identity(branch)

    def test_a_branch_of_an_existing_contact_fills_the_contact(self):
        contact = self.env['res.partner'].create({'name': 'Identity contact', 'is_company': True})
        branch = self.env['res.company'].create({'name': contact.name, 'parent_id': self.root.id, 'partner_id': contact.id})
        self.assertEqual(branch.partner_id, contact)
        self.assert_identity(branch)

    def test_a_branch_of_a_contact_with_another_number_is_refused_and_the_contact_kept(self):
        contact = self.env['res.partner'].create({
            'name': 'Identity other party', 'is_company': True, 'vat': NEW_VAT, 'country_id': self.saudi.id,
        })
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.env['res.company'].create({'name': contact.name, 'parent_id': self.root.id, 'partner_id': contact.id})
        self.env.invalidate_all()
        self.assertEqual(contact.vat, NEW_VAT)

    def test_a_branch_created_with_another_number_or_country_is_refused(self):
        for values in ({'vat': NEW_VAT}, {'country_id': self.emirates.id}):
            with self.subTest(values=values), self.assertRaises(ValidationError), self.cr.savepoint():
                self.env['res.company'].create({'name': f'Identity refused {values}', 'parent_id': self.root.id, **values})

    def test_a_branch_only_session_reads_its_identity_without_the_root(self):
        user = self.member('identity_reader', self.active, 'role_employee')
        branch = self.active.with_user(user).with_company(self.active)
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            branch.root_id.liwan_vat_registered  # noqa: B018 - the precondition: the root row is unreadable here
        self.assertEqual((branch.vat, branch.country_id), (ROOT_VAT, self.saudi))

    def test_a_branch_administrator_saves_the_profile_but_not_the_number(self):
        admin = self.member('identity_branch_admin', self.active, 'role_system_admin')
        branch = self.active.with_user(admin).with_company(self.active)
        for value in (NEW_VAT, False):
            self.assert_refused('vat_is_set_on_the_root', lambda value=value: branch._liwan_write_company_profile({'vat': value}))
        # The number it carries changes nothing, so a form that resends it is not refused.
        branch._liwan_write_company_profile({'city': 'Jeddah', 'vat': ROOT_VAT})
        self.assertEqual(self.active.city, 'Jeddah')
        self.assert_identity(self.root | self.active)

    def test_no_writer_gives_a_branch_another_number_or_country(self):
        for label, record in (
            ('company', self.active), ('partner', self.active.partner_id), ('archived partner', self.archived.partner_id),
        ):
            with self.subTest(record=label):
                self.assert_refused('vat_is_set_on_the_root', lambda record=record: record.write({'vat': NEW_VAT}))
                self.assert_refused('vat_is_set_on_the_root', lambda record=record: record.write({'vat': False}))
                self.assert_refused('country_is_set_on_the_root', lambda record=record: record.write({'country_id': False}))
                record.write({'vat': ROOT_VAT, 'country_id': self.saudi.id})
        self.assert_identity(self.root | self.active | self.archived)

    def test_a_branch_never_moves_to_a_contact_of_another_identity(self):
        contact = self.env['res.partner'].create({'name': 'Identity elsewhere', 'is_company': True, 'country_id': self.saudi.id})
        self.assert_refused('vat_is_set_on_the_root', lambda: self.active.write({'partner_id': contact.id}))

    def test_a_write_on_the_root_company_reaches_its_branches(self):
        nested = self.env['res.company'].create({'name': 'Identity nested branch', 'parent_id': self.active.id})
        self.root.write({'vat': NEW_VAT})
        self.assert_identity(self.root | self.active | nested, vat=NEW_VAT)
        self.root.write({'vat': False, 'country_id': self.emirates.id})
        self.assert_identity(self.root | self.active | nested, vat=False, country=self.emirates)

    def test_a_write_on_the_root_partner_reaches_its_branches(self):
        other = self.env['res.company'].create({'name': 'Identity other root', 'country_id': self.saudi.id})
        self.root.partner_id.write({'vat': NEW_VAT})
        self.assert_identity(self.root | self.active, vat=NEW_VAT)
        self.assert_identity(other, vat=False)
        self.root.partner_id.write({'vat': False, 'country_id': self.emirates.id})
        self.assert_identity(self.root | self.active, vat=False, country=self.emirates)

    def test_a_country_that_reaches_the_root_from_its_contact_reaches_its_branches(self):
        self.root.write({'vat': False})
        contact = self.env['res.partner'].create({'name': 'Identity person', 'parent_id': self.root.partner_id.id, 'type': 'contact'})
        contact.write({'country_id': self.emirates.id})
        self.assert_identity(self.root | self.active, vat=False, country=self.emirates)

    def test_a_root_moved_to_another_contact_takes_its_branches_along(self):
        contact = self.env['res.partner'].create({
            'name': 'Identity new contact', 'is_company': True, 'vat': NEW_VAT, 'country_id': self.saudi.id,
        })
        self.root.write({'partner_id': contact.id})
        self.assert_identity(self.root | self.active, vat=NEW_VAT)

    def test_a_root_administrator_outside_the_branches_saves_the_number(self):
        admin = self.member('identity_root_admin', self.root, 'role_system_admin')
        root = self.root.with_user(admin).with_company(self.root)
        root._liwan_write_company_profile({'vat': NEW_VAT, 'liwan_vat_registered': True})
        self.assert_identity(self.root | self.active, vat=NEW_VAT)

    def test_a_restored_branch_takes_the_identity_its_root_has_now(self):
        self.root.write({'vat': False, 'country_id': self.emirates.id})
        self.env.flush_all()
        self.archived.active = True
        self.assert_identity(self.root | self.archived, vat=False, country=self.emirates)
        self.assertTrue(self.archived.active)

    def test_canary_base_skips_archived_branches_on_a_delegated_write(self):
        """Stock copies a delegated field to the active branches only, shown on ``currency_id``, which base owns.

        When this fails, base reaches archived branches: delete the copy a restored branch takes in ``write``, let
        ``_liwan_copy_root_identity`` reach archived branches as well, and drop the entry in docs/odoo-update-assessment.md.
        """
        before = self.root.currency_id
        other = self.env['res.currency'].search([('id', '!=', before.id)], limit=1)
        self.root.write({'currency_id': other.id})
        self.assertEqual((self.active.currency_id, self.archived.currency_id), (other, before))


@tagged('post_install', '-at_install', 'liwan')
class TestBranchIdentityMigration(BranchIdentityCase):
    """19.0.1.26.0: an empty branch takes its root's identity, and one that holds another stops the upgrade by name."""

    def store(self, company, vat, country):
        """The shape before 19.0.1.26.0, when a branch row held a number and country of its own."""
        self.env.flush_all()
        self.env.cr.execute(
            'UPDATE res_partner SET vat = %s, country_id = %s WHERE id = %s', [vat, country and country.id, company.partner_id.id],
        )
        self.env.invalidate_all()

    def test_every_branch_takes_the_identity_of_its_root_the_archived_one_too(self):
        self.store(self.active, None, None)
        self.store(self.archived, None, self.saudi)
        for _run in range(2):  # A rerun changes nothing.
            load_migration().migrate(self.env.cr, BEFORE)
            self.assert_identity(self.root | self.active | self.archived)
        self.assertFalse(self.archived.active)

    def test_a_branch_with_another_number_or_country_stops_the_upgrade_by_name(self):
        for branch, vat, country in (
            (self.active, NEW_VAT, self.saudi), (self.archived, NEW_VAT, None), (self.active, None, self.emirates),
        ):
            with self.subTest(branch=branch.name, vat=vat, country=country):
                self.store(self.active, None, None)
                self.store(self.archived, None, None)
                self.store(branch, vat, country)
                with self.assertRaises(ValidationError) as raised:
                    load_migration().migrate(self.env.cr, BEFORE)
                self.assertIn(branch.name, str(raised.exception))
                self.assertIn(self.root.name, str(raised.exception))
                other = (self.active | self.archived) - branch
                self.assertNotIn(other.name, str(raised.exception))

    def test_a_fresh_install_has_nothing_to_migrate(self):
        self.assertIsNone(load_migration().migrate(self.env.cr, False))
