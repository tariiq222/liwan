# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The documents of a commercial party on /api/v1/customers: external reference, legal name, tax and registration
numbers, address and logo, the uniqueness of the reference, and the migration that makes existing references unique."""
import base64
import importlib.util
import struct
import zlib
from pathlib import Path

from odoo.tests import tagged

from odoo.addons.liwan_customers.tests.common import (
    CUSTOMERS,
    NOT_FOUND,
    CustomersCase,
)

# A 1x1 PNG, and the same bytes named as a JPEG.
PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/iZk9HQAAAABJRU5ErkJggg=='
LOGO = {'name': 'logo.png', 'mimetype': 'image/png', 'data': PNG}


def png_chunk(kind, data):
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xFFFFFFFF)


# The header of a PNG naming more pixels (8000 x 8000) than Odoo resizes; its data is never decoded.
HUGE_PNG = base64.b64encode(
    b'\x89PNG\r\n\x1a\n' + png_chunk(b'IHDR', struct.pack('>IIBBBBB', 8000, 8000, 8, 2, 0, 0, 0))
    + png_chunk(b'IDAT', zlib.compress(b'\0' * 10)) + png_chunk(b'IEND', b''),
).decode()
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
            {**LOGO, 'data': 'A' * (4 * ((5 * 1024 * 1024 + 2) // 3) + 4)}, {**LOGO, 'name': 'lo\x00go.png'},
            {**LOGO, 'data': HUGE_PNG},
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
        # The other branch collides only with the shared party, which was renamed before it: it keeps its reference.
        self.assertEqual(renamed, [same_company.id, shared.id])
        self.env.invalidate_all()
        self.assertEqual(older.ref, 'DUP')
        self.assertEqual(same_company.ref, f'DUP-{same_company.id}')
        self.assertEqual(shared.ref, f'DUP-{shared.id}')
        self.assertEqual(other_branch.ref, 'DUP')
        self.assertFalse(blank.ref)
        self.assertEqual(module.dedupe_party_refs(self.env.cr), [])

    def test_a_party_given_a_parent_must_clear_its_company_identity_in_the_same_write(self):
        self.sign_in('cu_a_staff')
        house = self.created({'name': 'Parent house', 'is_company': True})
        for key, value in (('external_ref', 'P-1'), ('legal_name', 'Former LLC'), ('logo', LOGO)):
            with self.subTest(key=key):
                party = self.created({'name': f'Former {key}', key: value})
                refused = self.patch_customer(party['id'], {'parent_id': house['id']})
                self.assert_refused(refused, 'parent_id')
                self.assertIsNone(self.api('GET', f'{CUSTOMERS}/{party["id"]}').json()['parent'])
                moved = self.patch_customer(party['id'], {'parent_id': house['id'], key: None})
                self.assertEqual(moved.status_code, 200, moved.text)
                self.assertEqual(moved.json()['parent']['id'], house['id'])

    def test_a_nul_character_is_refused_in_every_text(self):
        self.sign_in('cu_a_staff')
        customer = self.created({'name': 'Nul'})
        for key in ('external_ref', 'legal_name', 'tax_number', 'commercial_registration'):
            with self.subTest(key=key):
                self.assert_refused(self.patch_customer(customer['id'], {key: 'A\x00B'}), key)
        for key in ('street', 'street2', 'city', 'zip'):
            with self.subTest(key=key):
                self.assert_refused(self.patch_customer(customer['id'], {'address': {key: 'A\x00B'}}), f'address.{key}')

    def test_a_tax_number_the_stock_vat_check_refuses_names_its_field(self):
        if self.env['ir.module.module']._get('base_vat').state != 'installed':
            self.skipTest('base_vat is not installed')
        self.sign_in('cu_a_staff')
        belgium = self.env.ref('base.be').id
        customer = self.created({'name': 'Belgian', 'is_company': True, 'address': {'country_id': belgium}})
        self.assert_refused(self.patch_customer(customer['id'], {'tax_number': 'BE0000000000'}), 'tax_number')
        accepted = self.patch_customer(customer['id'], {'tax_number': 'BE0477472701'})
        self.assertEqual(accepted.status_code, 200, accepted.text)

    def test_the_migration_never_renames_onto_a_taken_reference(self):
        module = load_migration()
        make = self.env['res.partner'].create
        first = make({'name': 'First', 'liwan_party': True})
        second = make({'name': 'Second', 'liwan_party': True})
        taken = make({'name': 'Taken', 'liwan_party': True, 'company_id': self.branch_a.id})
        self.env.cr.execute('DROP INDEX IF EXISTS res_partner_liwan_party_ref_unique')
        self.env.cr.execute('UPDATE res_partner SET ref = %s WHERE id IN %s', ('X', (first.id, second.id)))
        self.env.cr.execute('UPDATE res_partner SET ref = %s WHERE id = %s', (f'X-{second.id}', taken.id))
        self.assertEqual(module.dedupe_party_refs(self.env.cr), [second.id])
        self.env.invalidate_all()
        self.assertEqual((first.ref, second.ref, taken.ref), ('X', f'X-{second.id}-2', f'X-{second.id}'))

    def test_a_party_given_a_parent_must_clear_its_tax_number_and_address(self):
        self.sign_in('cu_a_staff')
        bare = self.created({'name': 'Bare parent', 'is_company': True})
        saudi = self.env.ref('base.sa').id
        own = self.created({
            'name': 'Own parent', 'is_company': True, 'tax_number': '310000000000003',
            'address': {'city': 'Dammam', 'country_id': saudi},
        })
        for parent in (bare, own):
            with self.subTest(parent=parent['name']):
                party = self.created({'name': f'Joins {parent["name"]}', 'tax_number': '320000000000003', 'address': {'city': 'Riyadh'}})
                self.assert_refused(self.patch_customer(party['id'], {'parent_id': parent['id']}), 'parent_id')
                self.assertEqual(self.api('GET', f'{CUSTOMERS}/{parent["id"]}').json(), parent)
                moved = self.patch_customer(party['id'], {
                    'parent_id': parent['id'], 'tax_number': None, 'address': {'city': None},
                })
                self.assertEqual(moved.status_code, 200, moved.text)
                after = self.api('GET', f'{CUSTOMERS}/{parent["id"]}').json()
                self.assertEqual(
                    (after['tax_number'], after['address']), (parent['tax_number'], parent['address']),
                )
                # The contact now reads its parent's company identity.
                self.assertEqual(moved.json()['tax_number'], parent['tax_number'])

    def test_a_contact_moved_to_a_bare_company_leaves_its_old_copies_behind(self):
        self.sign_in('cu_a_staff')
        saudi = self.env.ref('base.sa')
        state = self.env['res.country.state'].create({'name': 'Moved state', 'code': 'MV', 'country_id': saudi.id})
        old = self.created({
            'name': 'Old house', 'is_company': True, 'tax_number': '310000000000003', 'commercial_registration': '77',
            'address': {'street': 'Old St', 'city': 'Dammam', 'zip': '32000', 'country_id': saudi.id},
        })
        self.env['res.partner'].browse(old['id']).write({'state_id': state.id})
        bare = self.created({'name': 'Bare house', 'is_company': True})
        contact = self.created({'name': 'Mover', 'parent_id': old['id']})
        self.assertEqual(self.api('GET', f'{CUSTOMERS}/{contact["id"]}').json()['tax_number'], old['tax_number'])
        moved = self.patch_customer(contact['id'], {'parent_id': bare['id']})
        self.assertEqual(moved.status_code, 200, moved.text)
        self.assertEqual(moved.json()['parent']['id'], bare['id'])
        self.env.invalidate_all()
        for partner in self.env['res.partner'].browse((bare['id'], contact['id'])):
            self.assertFalse(
                partner.vat or partner.company_registry or partner.street or partner.city or partner.zip
                or partner.state_id or partner.country_id,
                partner.name,
            )
        self.assertEqual(self.api('GET', f'{CUSTOMERS}/{old["id"]}').json()['tax_number'], old['tax_number'])
        self.assertEqual(self.api('GET', f'{CUSTOMERS}/{old["id"]}').json()['address'], old['address'])
        self.assertEqual(self.env['res.partner'].browse(old['id']).state_id, state)

    def test_a_moved_delivery_address_keeps_its_own_address_and_loses_the_copied_numbers(self):
        self.sign_in('cu_a_staff')
        saudi = self.env.ref('base.sa')
        old = self.created({
            'name': 'Old shipper', 'is_company': True, 'tax_number': '310000000000003', 'commercial_registration': '88',
            'address': {'street': 'Old St', 'city': 'Dammam', 'country_id': saudi.id},
        })
        bare = self.created({'name': 'Bare shipper', 'is_company': True})
        site = self.env['res.partner'].create({
            'name': 'Depot', 'parent_id': old['id'], 'type': 'delivery', 'liwan_party': True,
            'street': 'Depot Rd', 'city': 'Jubail', 'country_id': saudi.id,
        })
        self.assertEqual((site.vat, site.company_registry), ('310000000000003', '88'))
        moved = self.patch_customer(site.id, {'parent_id': bare['id']})
        self.assertEqual(moved.status_code, 200, moved.text)
        self.env.invalidate_all()
        self.assertEqual((site.street, site.city, site.country_id), ('Depot Rd', 'Jubail', saudi))
        self.assertFalse(site.vat or site.company_registry)
        bare_record = self.env['res.partner'].browse(bare['id'])
        self.assertFalse(bare_record.street or bare_record.vat or bare_record.company_registry)

    def test_a_document_key_is_refused_on_a_contact_that_keeps_its_parent_null_included(self):
        self.sign_in('cu_a_staff')
        saudi = self.env.ref('base.sa').id
        house = self.created({
            'name': 'Kept house', 'is_company': True, 'tax_number': '310000000000003',
            'address': {'city': 'Dammam', 'country_id': saudi},
        })
        contact = self.created({'name': 'Stayer', 'parent_id': house['id']})
        for key, value in (
            ('address', {'city': None}), ('address', {'country_id': None}), ('tax_number', None), ('external_ref', None),
            ('legal_name', None), ('commercial_registration', None), ('logo', None),
        ):
            with self.subTest(key=key, value=value):
                self.assert_refused(self.patch_customer(contact['id'], {key: value}), key)
                self.assert_refused(
                    self.patch_customer(contact['id'], {'parent_id': house['id'], key: value}), key,
                )
        self.assertEqual(self.api('GET', f'{CUSTOMERS}/{house["id"]}').json(), house)

    def test_the_state_follows_its_country(self):
        self.sign_in('cu_a_staff')
        saudi, egypt = self.env.ref('base.sa'), self.env.ref('base.eg')
        state = self.env['res.country.state'].create({'name': 'Sticky state', 'code': 'ST', 'country_id': saudi.id})
        party = self.created({'name': 'Stateful', 'address': {'city': 'Riyadh', 'country_id': saudi.id}})
        partner = self.env['res.partner'].browse(party['id'])
        partner.write({'state_id': state.id})
        same = self.patch_customer(party['id'], {'address': {'city': 'Jeddah', 'country_id': saudi.id}})
        self.assertEqual(same.status_code, 200, same.text)
        self.env.invalidate_all()
        self.assertEqual(partner.state_id, state)
        changed = self.patch_customer(party['id'], {'address': {'country_id': egypt.id}})
        self.assertEqual(changed.status_code, 200, changed.text)
        self.env.invalidate_all()
        self.assertFalse(partner.state_id)
        partner.write({'country_id': saudi.id, 'state_id': state.id})
        emptied = self.patch_customer(party['id'], {'address': {'street': None, 'city': None, 'country_id': None}})
        self.assertEqual(emptied.status_code, 200, emptied.text)
        self.env.invalidate_all()
        self.assertFalse(partner.state_id)

    def test_a_party_with_a_state_must_clear_it_before_it_becomes_a_contact(self):
        self.sign_in('cu_a_staff')
        saudi = self.env.ref('base.sa')
        state = self.env['res.country.state'].create({'name': 'Joining state', 'code': 'JS', 'country_id': saudi.id})
        house = self.created({'name': 'Joined house', 'is_company': True})
        party = self.created({'name': 'Stateful joiner', 'address': {'country_id': saudi.id}})
        self.env['res.partner'].browse(party['id']).write({'state_id': state.id})
        self.assert_refused(self.patch_customer(party['id'], {'parent_id': house['id']}), 'parent_id')
        moved = self.patch_customer(party['id'], {'parent_id': house['id'], 'address': {'country_id': None}})
        self.assertEqual(moved.status_code, 200, moved.text)
        self.env.invalidate_all()
        self.assertFalse(self.env['res.partner'].browse((party['id'], house['id'])).state_id)
