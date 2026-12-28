# Part of Odoo. See LICENSE file for full copyright and licensing details.
import importlib.util
from pathlib import Path

from odoo import Command
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_core.testing import skip_unless_vat_checked

ROOT_VAT = '300000000000003'
NEW_VAT = '310000000000003'
UNVERIFIABLE_VAT = '12345'
MIGRATIONS = Path(__file__).parents[1] / 'migrations' / '19.0.1.26.0'
BEFORE = '19.0.1.25.0'


def load_migration(stage='end'):
    spec = importlib.util.spec_from_file_location(f'{stage}_branch_identity', MIGRATIONS / f'{stage}-branch-identity.py')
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

    def company_editors(self):
        """Users of the root who hold ``settings.company.manage`` without the VAT right, and the ACL of a contact manager."""
        groups = 'liwan_core.group_employee,base.group_partner_manager'
        home = {'company_id': self.root.id, 'company_ids': [Command.set(self.root.ids)]}
        support = new_test_user(self.env, login='identity_support', groups=f'{groups},liwan_core.group_vendor_support', **home)
        manager = new_test_user(self.env, login='identity_manager', groups=groups, **home)
        # A built-in role keeps the company given to it; a custom one is bound to the company of the creating session.
        role = self.env['liwan.access.role'].create({
            'key': 'identity_manager', 'name_ar': 'مدير الملف', 'type': 'built_in', 'company_id': self.root.id,
            'permission_ids': [Command.set(self.env['liwan.access.permission'].search([
                ('key', 'in', ['settings.company.read', 'settings.company.manage']),
            ]).ids)],
        })
        self.env['liwan.access.service']._liwan_replace_assignments(manager, [{'role_id': role.id, 'company_id': self.root.id}])
        return support, manager

    def test_a_company_editor_without_the_vat_right_never_changes_the_number(self):
        for user in self.company_editors():
            root = self.root.with_user(user).with_company(self.root)
            for value in (NEW_VAT, False):
                with self.subTest(user=user.login, value=value), \
                        self.assertRaisesRegex(AccessError, 'forbidden'), self.cr.savepoint():
                    root._liwan_write_company_profile({'city': 'Refused', 'vat': value})
            root._liwan_write_company_profile({'city': user.login, 'vat': ROOT_VAT})
            self.assertEqual(self.root.city, user.login)
        self.assert_identity(self.root | self.active)

    def test_a_custom_role_without_the_vat_right_reaches_the_identity_by_no_direct_write(self):
        contact = self.env['res.partner'].create({'name': 'Identity person', 'parent_id': self.root.partner_id.id, 'type': 'contact'})
        _support, manager = self.company_editors()
        root = self.root.with_user(manager).with_company(self.root)
        for values in ({'vat': NEW_VAT}, {'country_id': self.emirates.id}):
            for record in (root, root.partner_id, contact.with_env(root.env)):
                with self.subTest(record=record.display_name, model=record._name, values=values), \
                        self.assertRaises(AccessError), self.cr.savepoint():
                    record.write(values)
            # Stock carries the number and the address of a new contact up to its parent.
            with self.subTest(values=values), self.assertRaises(AccessError), self.cr.savepoint():
                root.partner_id.create({'name': 'Identity new person', 'parent_id': root.partner_id.id, 'type': 'contact', **values})
        self.assert_identity(self.root | self.active)

    def test_the_same_number_is_the_one_stock_would_store(self):
        skip_unless_vat_checked(self)
        self.root.write({'vat': False, 'country_id': self.env.ref('base.be').id})
        self.root.vat = 'BE0477472701'
        _support, manager = self.company_editors()
        root = self.root.with_user(manager).with_company(self.root)
        branch = self.active.with_user(self.member('identity_branch_admin', self.active, 'role_system_admin')).with_company(self.active)
        for company in (root, branch):
            for value in ('BE0477472701', 'BE 0477.472.701', 'be0477472701'):
                with self.subTest(company=company.name, value=value):
                    company._liwan_write_company_profile({'vat': value})
                    self.assert_identity(self.root | self.active, vat='BE0477472701', country=self.env.ref('base.be'))
            # The country prefix is a part of the stored number.
            with self.subTest(company=company.name, value='no prefix'), self.assertRaises(AccessError), self.cr.savepoint():
                company._liwan_write_company_profile({'vat': '0477472701'})

    def test_a_present_number_the_check_refuses_is_resent_but_never_registered(self):
        skip_unless_vat_checked(self)
        self.env.flush_all()
        self.env.cr.execute('UPDATE res_partner SET vat = %s WHERE id IN %s', [
            UNVERIFIABLE_VAT, tuple((self.root | self.active).partner_id.ids),
        ])
        self.env.invalidate_all()
        admin = self.member('identity_branch_admin', self.active, 'role_system_admin')
        _support, manager = self.company_editors()
        for company, user in ((self.root, manager), (self.active, admin)):
            company.with_user(user).with_company(company)._liwan_write_company_profile(
                {'city': user.login, 'vat': UNVERIFIABLE_VAT},
            )
            self.assertEqual(company.city, user.login)
        root_admin = self.member('identity_root_admin', self.root, 'role_system_admin')
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.root.with_user(root_admin).with_company(self.root)._liwan_write_company_profile(
                {'vat': UNVERIFIABLE_VAT, 'liwan_vat_registered': True},
            )
        self.assert_identity(self.root | self.active, vat=UNVERIFIABLE_VAT)

    def test_no_number_and_an_empty_one_are_the_same(self):
        self.root.write({'vat': False})
        _support, manager = self.company_editors()
        root = self.root.with_user(manager).with_company(self.root)
        for value in ('', False):
            root._liwan_write_company_profile({'vat': value})
        with self.assertRaisesRegex(AccessError, 'forbidden'), self.cr.savepoint():
            root._liwan_write_company_profile({'vat': ROOT_VAT})
        self.assert_identity(self.root | self.active, vat=False)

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

    def test_a_direct_write_on_the_root_partner_by_a_user_outside_the_branches_reaches_them(self):
        user = new_test_user(
            self.env, login='identity_contacts', groups='base.group_user,base.group_partner_manager',
            company_id=self.root.id, company_ids=[Command.set(self.root.ids)],
        )
        self.root.partner_id.with_user(user).with_company(self.root).write({'vat': NEW_VAT})
        self.assert_identity(self.root | self.active, vat=NEW_VAT)

    def test_a_root_administrator_who_belongs_to_the_branches_saves_the_number_too(self):
        admin = self.member('identity_both_admin', self.root, 'role_system_admin')
        admin.company_ids = self.root | self.active
        # As the API pins it: the session holds the branches, whose partners the profile save is not marked to write itself.
        root = self.root.with_user(admin).with_context(allowed_company_ids=(self.root | self.active).ids)
        root._liwan_write_company_profile({'vat': NEW_VAT})
        self.assert_identity(self.root | self.active, vat=NEW_VAT)

    def test_the_partner_of_a_company_takes_no_parent_contact(self):
        # Stock would copy the parent's address, country included, past every override of ``write``.
        parent = self.env['res.partner'].create({'name': 'Identity holding', 'is_company': True, 'country_id': self.emirates.id})
        for company in (self.root, self.active, self.archived):
            with self.subTest(company=company.name), self.assertRaises(ValidationError), self.cr.savepoint():
                company.partner_id.write({'parent_id': parent.id})
        contact = self.env['res.partner'].create({'name': 'Identity child contact', 'parent_id': parent.id})
        for values in ({}, {'parent_id': self.root.id}):
            with self.subTest(values=values), self.assertRaises(ValidationError), self.cr.savepoint():
                self.env['res.company'].create({'name': f'Identity child {values}', 'partner_id': contact.id, **values})
        self.assert_identity(self.root | self.active)

    def test_the_partner_of_a_company_is_never_merged_into_another_contact(self):
        contact = self.env['res.partner'].create({'name': 'Identity duplicate', 'is_company': True})
        merge = self.env['base.partner.merge.automatic.wizard']._merge
        for company in (self.root, self.active, self.archived):
            partner = company.partner_id
            with self.subTest(company=company.name), self.assertRaises(ValidationError), self.cr.savepoint():
                merge((partner | contact).ids, contact)
            self.assertEqual(company.partner_id, partner)
        # The other way round the company keeps its partner, but stock would hand it the parent of the merged contact.
        holding = self.env['res.partner'].create({'name': 'Identity holding', 'is_company': True, 'country_id': self.emirates.id})
        child = self.env['res.partner'].create({'name': 'Identity child', 'parent_id': holding.id})
        with self.assertRaises(ValidationError), self.cr.savepoint():
            merge((self.root.partner_id | child).ids, self.root.partner_id)
        self.assertTrue(child.exists())
        merge((self.root.partner_id | contact).ids, self.root.partner_id)
        self.assertFalse(contact.exists())
        self.assert_identity(self.root | self.active)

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
            for stage in ('pre', 'end'):
                load_migration(stage).migrate(self.env.cr, BEFORE)
            self.assert_identity(self.root | self.active | self.archived)
        self.assertFalse(self.archived.active)

    def company_writes(self):
        """The fields of every company write from here on, by company."""
        written = []
        Company = type(self.env['res.company'])
        original = Company.write

        def write(companies, vals):
            written.append((companies.ids, set(vals)))
            return original(companies, vals)

        self.patch(Company, 'write', write)
        return written

    def test_the_migration_writes_the_country_on_the_company_for_the_hooks_of_the_addons(self):
        self.store(self.active, None, None)
        written = self.company_writes()
        load_migration().migrate(self.env.cr, BEFORE)
        self.assertEqual([entry for entry in written if 'country_id' in entry[1]], [(self.active.ids, {'country_id'})])
        self.assert_identity(self.active)

    def test_a_branch_archived_before_the_root_changed_another_delegated_field_upgrades(self):
        """Stock compares every delegated field with the root's: the write of the country brings the others along."""
        before = self.root.currency_id
        other = self.env['res.currency'].with_context(active_test=False).search([('id', '!=', before.id)], limit=1)
        other.active = True  # A database of ``base`` alone has one active currency.
        self.root.write({'currency_id': other.id})
        for country, currency in ((self.saudi, before), (None, other)):
            with self.subTest(country=country):
                self.store(self.archived, None, country)
                self.assertEqual(self.archived.currency_id, before)
                for stage in ('pre', 'end'):
                    load_migration(stage).migrate(self.env.cr, BEFORE)
                self.assert_identity(self.root | self.active | self.archived)
                self.assertEqual(self.archived.currency_id, currency)

    def test_a_root_number_the_check_refuses_reaches_the_branches(self):
        """The number is the root's own, saved before ``base_vat`` was installed or its rule changed."""
        skip_unless_vat_checked(self)
        self.store(self.root, UNVERIFIABLE_VAT, self.saudi)
        self.store(self.active, None, None)
        self.store(self.archived, None, self.saudi)
        for stage in ('pre', 'end'):
            load_migration(stage).migrate(self.env.cr, BEFORE)
        self.assert_identity(self.root | self.active | self.archived, vat=UNVERIFIABLE_VAT)

    def test_a_branch_with_another_number_or_country_stops_the_upgrade_by_name(self):
        for branch, vat, country in (
            (self.active, NEW_VAT, self.saudi), (self.archived, NEW_VAT, None), (self.active, None, self.emirates),
        ):
            with self.subTest(branch=branch.name, vat=vat, country=country):
                self.store(self.active, None, None)
                self.store(self.archived, None, None)
                self.store(branch, vat, country)
                with self.assertRaises(ValidationError) as raised:
                    load_migration('pre').migrate(self.env.cr, BEFORE)
                self.assertIn(branch.name, str(raised.exception))
                self.assertIn(self.root.name, str(raised.exception))
                other = (self.active | self.archived) - branch
                self.assertNotIn(other.name, str(raised.exception))

    def test_a_fresh_install_has_nothing_to_migrate(self):
        self.store(self.active, NEW_VAT, self.emirates)
        for stage in ('pre', 'end'):
            self.assertIsNone(load_migration(stage).migrate(self.env.cr, False))
        self.assertEqual(self.active.vat, NEW_VAT)
