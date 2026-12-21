# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The documents of a commercial party on /api/v1/customers: external reference, legal name, tax and registration
numbers, address and logo, the uniqueness of the reference, and the migration that makes existing references unique."""
import base64
import importlib.util
from pathlib import Path

from odoo.tests import tagged

from odoo.addons.liwan_customers.tests.common import CUSTOMERS, CustomersCase

# A 1x1 PNG, and the same bytes named as a JPEG.
PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/iZk9HQAAAABJRU5ErkJggg=='
LOGO = {'name': 'logo.png', 'mimetype': 'image/png', 'data': PNG}
NOT_FOUND = 999999999
MIGRATION = Path(__file__).parent.parent / 'migrations' / '19.0.1.5.0' / 'pre-migrate.py'


def load_migration():
    spec = importlib.util.spec_from_file_location('liwan_customers_pre_migrate_19_0_1_5_0', MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@tagged('post_install', '-at_install', 'liwan')
class TestCustomersIdentity(CustomersCase):

    def patch_customer(self, customer_id, payload):
        return self.api('PATCH', f'{CUSTOMERS}/{customer_id}', payload)

    def assert_refused(self, response, field, code='invalid'):
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual((response.json()['code'], response.json()['field']), (code, field))

    def test_every_document_round_trips_and_null_clears_it(self):
        self.sign_in('cu_a_staff')
        saudi = self.env.ref('base.sa')
        customer = self.created({
            'name': 'Acme', 'is_company': True, 'external_ref': '  C-001 ', 'legal_name': 'Acme Trading LLC',
            'tax_number': '300000000000003', 'commercial_registration': '1010101010',
            'address': {'street': 'King Fahd Rd', 'street2': 'Floor 2', 'city': 'Riyadh', 'zip': '12211', 'country_id': saudi.id},
            'logo': LOGO,
        })
        self.assertEqual(
            {key: customer[key] for key in ('external_ref', 'legal_name', 'tax_number', 'commercial_registration', 'has_logo')},
            {'external_ref': 'C-001', 'legal_name': 'Acme Trading LLC', 'tax_number': '300000000000003',
             'commercial_registration': '1010101010', 'has_logo': True},
        )
        self.assertEqual(customer['address'], {
            'street': 'King Fahd Rd', 'street2': 'Floor 2', 'city': 'Riyadh', 'zip': '12211',
            'country': {'id': saudi.id, 'name': saudi.name},
        })
        self.assertEqual(self.api('GET', f'{CUSTOMERS}/{customer["id"]}').json(), customer)
        # An address key left out stays; null and an empty text clear.
        patched = self.patch_customer(customer['id'], {
            'external_ref': '', 'legal_name': None, 'tax_number': None, 'commercial_registration': '  ',
            'address': {'city': 'Jeddah', 'country_id': None}, 'logo': None,
        })
        self.assertEqual(patched.status_code, 200, patched.text)
        body = patched.json()
        self.assertEqual(
            (body['external_ref'], body['legal_name'], body['tax_number'], body['commercial_registration'], body['has_logo']),
            (None, None, None, None, False),
        )
        self.assertEqual(body['address'], {
            'street': 'King Fahd Rd', 'street2': 'Floor 2', 'city': 'Jeddah', 'zip': '12211', 'country': None,
        })

    def test_a_company_document_reaches_its_contacts_through_the_stock_sync(self):
        self.sign_in('cu_a_staff')
        company = self.created({'name': 'Synced house', 'is_company': True})
        contact = self.created({'name': 'Synced contact', 'parent_id': company['id']})
        patched = self.patch_customer(company['id'], {'tax_number': '300000000000003', 'address': {'city': 'Riyadh'}})
        self.assertEqual(patched.status_code, 200, patched.text)
        child = self.api('GET', f'{CUSTOMERS}/{contact["id"]}').json()
        self.assertEqual((child['tax_number'], child['address']['city']), ('300000000000003', 'Riyadh'))

    def test_the_identity_keys_are_refused_on_a_contact(self):
        self.sign_in('cu_a_staff')
        company = self.created({'name': 'House', 'is_company': True})
        contact = self.created({'name': 'Contact', 'parent_id': company['id']})
        for key, value in (('external_ref', 'R-1'), ('legal_name', 'L'), ('tax_number', '1'),
                           ('commercial_registration', '1'), ('address', {'city': 'Riyadh'}), ('logo', LOGO)):
            with self.subTest(key=key):
                self.assert_refused(self.patch_customer(contact['id'], {key: value}), key)
                self.assert_refused(self.create_customer({'name': 'New', 'parent_id': company['id'], key: value}), key)
        # A contact made a commercial party in the same write may carry them.
        freed = self.patch_customer(contact['id'], {'parent_id': None, 'external_ref': 'R-1'})
        self.assertEqual((freed.status_code, freed.json()['external_ref']), (200, 'R-1'))

    def test_texts_are_bounded_and_typed(self):
        self.sign_in('cu_a_staff')
        customer = self.created({'name': 'Bounded'})
        for key, limit in (('external_ref', 64), ('legal_name', 256), ('tax_number', 32), ('commercial_registration', 32)):
            with self.subTest(key=key):
                self.assert_refused(self.patch_customer(customer['id'], {key: 'x' * (limit + 1)}), key)
                self.assert_refused(self.patch_customer(customer['id'], {key: 5}), key)
        self.assert_refused(self.patch_customer(customer['id'], {'address': {'street': 'x' * 129}}), 'address.street')
        self.assert_refused(self.patch_customer(customer['id'], {'address': 'Riyadh'}), 'address')
        self.assert_refused(
            self.patch_customer(customer['id'], {'address': {'state': 'Riyadh'}}), 'address.state', code='unknown_field',
        )

    def test_an_invalid_country_is_refused(self):
        self.sign_in('cu_a_staff')
        customer = self.created({'name': 'Countryless'})
        for country_id in (NOT_FOUND, 0, -1, 'sa', True):
            with self.subTest(country_id=country_id):
                self.assert_refused(
                    self.patch_customer(customer['id'], {'address': {'country_id': country_id}}), 'address.country_id',
                )

    def test_a_bad_logo_is_refused(self):
        self.sign_in('cu_a_staff')
        customer = self.created({'name': 'Logo'})
        text = base64.b64encode(b'not an image at all').decode()
        for logo in (
            'logo.png', {'name': 'logo.png', 'data': PNG}, {**LOGO, 'mimetype': 'image/gif'},
            {**LOGO, 'mimetype': 'image/jpeg'}, {**LOGO, 'data': text}, {**LOGO, 'data': '***'}, {**LOGO, 'name': ''},
            {**LOGO, 'data': 'A' * (4 * ((5 * 1024 * 1024 + 2) // 3) + 4)},
        ):
            with self.subTest(logo=str(logo)[:60]):
                self.assert_refused(self.patch_customer(customer['id'], {'logo': logo}), 'logo')
        self.assertFalse(self.api('GET', f'{CUSTOMERS}/{customer["id"]}').json()['has_logo'])

    def test_an_external_reference_is_unique_in_a_company_and_against_shared_customers(self):
        self.sign_in('cu_a_staff')
        shared = self.created({'name': 'Shared', 'external_ref': 'C-1'})
        self.assert_refused(self.create_customer({'name': 'Twin', 'external_ref': 'C-1'}), 'external_ref')
        self.settings.sharing = 'branch'
        # A branch customer may not take a shared customer's reference, nor the other way around.
        self.assert_refused(self.create_customer({'name': 'Branch twin', 'external_ref': 'C-1'}), 'external_ref')
        branch_a = self.created({'name': 'Branch A', 'external_ref': 'A-1'})
        self.assert_refused(self.patch_customer(shared['id'], {'external_ref': 'A-1'}), 'external_ref')
        self.assert_refused(self.create_customer({'name': 'Branch A twin', 'external_ref': 'A-1'}), 'external_ref')
        # Another branch's customer does not collide, though the caller cannot see the first one.
        self.sign_in('cu_b_staff')
        branch_b = self.created({'name': 'Branch B', 'external_ref': 'A-1'})
        self.assertEqual(branch_b['external_ref'], 'A-1')
        self.assertNotEqual(branch_a['id'], branch_b['id'])

    def test_an_archived_holder_still_blocks_and_empty_references_never_collide(self):
        self.sign_in('cu_a_staff')
        holder = self.created({'name': 'Holder', 'external_ref': 'C-9'})
        self.assertEqual(self.api('POST', f'{CUSTOMERS}/{holder["id"]}/archive').status_code, 200)
        self.assert_refused(self.create_customer({'name': 'Late', 'external_ref': 'C-9'}), 'external_ref')
        first = self.created({'name': 'Empty one', 'external_ref': ''})
        second = self.created({'name': 'Empty two', 'external_ref': None})
        third = self.created({'name': 'Empty three'})
        self.assertEqual({first['external_ref'], second['external_ref'], third['external_ref']}, {None})

    def test_a_caller_without_customers_manage_cannot_write_documents(self):
        customer = self.env['liwan.customers.service']._liwan_create({'name': 'Gated'})
        for login in ('cu_exporter', 'cu_nobody'):
            with self.subTest(login=login):
                self.sign_in(login)
                response = self.patch_customer(customer.id, {'external_ref': 'X-1', 'logo': LOGO})
                self.assertEqual(response.status_code, 403, response.text)
        self.assertFalse(customer.ref)

    def test_the_migration_keeps_the_oldest_reference_and_renames_the_others(self):
        module = load_migration()
        partners = self.env['res.partner']
        make = partners.create
        older = make({'name': 'Older', 'liwan_party': True, 'company_id': self.branch_a.id})
        same_company = make({'name': 'Same company', 'liwan_party': True, 'company_id': self.branch_a.id})
        shared = make({'name': 'Shared', 'liwan_party': True})
        other_branch = make({'name': 'Other branch', 'liwan_party': True, 'company_id': self.branch_b.id})
        blank = make({'name': 'Blank', 'liwan_party': True})
        # Data from before the index: written below the ORM, as an older version could hold it.
        self.env.cr.execute('DROP INDEX IF EXISTS res_partner_liwan_party_ref_unique')
        self.env.cr.execute(
            'UPDATE res_partner SET ref = %s WHERE id IN %s',
            ('DUP', (older.id, same_company.id, shared.id, other_branch.id)),
        )
        self.env.cr.execute("UPDATE res_partner SET ref = '   ' WHERE id = %s", (blank.id,))
        module.clear_blank_party_refs(self.env.cr)
        renamed = module.dedupe_party_refs(self.env.cr)
        self.assertEqual(renamed, [same_company.id, shared.id, other_branch.id])
        self.env.invalidate_all()
        self.assertEqual(older.ref, 'DUP')
        self.assertEqual(same_company.ref, f'DUP-{same_company.id}')
        self.assertEqual(shared.ref, f'DUP-{shared.id}')
        self.assertFalse(blank.ref)
        self.assertEqual(module.dedupe_party_refs(self.env.cr), [])
