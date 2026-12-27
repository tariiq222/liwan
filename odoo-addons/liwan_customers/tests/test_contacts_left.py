# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A contact that leaves its customer: the announcement other addons extend, and the numbers of the former company."""
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_customers.tests.common import CUSTOMERS, CustomersCase

WRITER_GROUPS = 'base.group_user,liwan_customers.group_customers_party_writer'
TAX_NUMBER = '310000000000003'
OWN_TAX_NUMBER = '320000000000003'
REGISTRATION = '1010101010'


@tagged('post_install', '-at_install', 'liwan')
class TestContactsLeft(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.company.country_id = cls.env.ref('base.sa')
        cls.service = cls.env['liwan.customers.service']
        cls.old = cls.service._liwan_create({'name': 'Old customer', 'is_company': True})
        cls.new = cls.service._liwan_create({'name': 'New customer', 'is_company': True})
        cls.contact = cls.service._liwan_create({'name': 'Contact', 'parent_id': cls.old.id})
        cls.colleague = cls.service._liwan_create({'name': 'Colleague', 'parent_id': cls.old.id})

    def setUp(self):
        super().setUp()
        self.calls = calls = []
        self.envs = envs = []

        def contacts_left(model, former):
            calls.append(dict(former))
            envs.append((model.env.uid, model.env.su))

        self.patch(self.registry['res.partner'], '_liwan_contacts_left', contacts_left)

    def contact_under(self, parent, name='Below', **values):
        """A contact under a contact: the service makes none, an adopted one may exist."""
        return self.env['res.partner'].create({'name': name, 'parent_id': parent.id, 'liwan_party': True, **values})

    def test_a_new_parent_calls_it_once_with_the_former_customer(self):
        self.contact.write({'parent_id': self.new.id})
        self.assertEqual(self.contact.commercial_partner_id, self.new)
        self.assertEqual(self.calls, [{self.contact: self.old}])

    def test_no_parent_calls_it(self):
        self.contact.write({'parent_id': False})
        self.assertEqual(self.calls, [{self.contact: self.old}])

    def test_company_ticked_calls_it(self):
        self.contact.write({'is_company': True})
        self.assertEqual(self.contact.parent_id, self.old)
        self.assertEqual(self.calls, [{self.contact: self.old}])

    def test_the_parent_and_the_company_flag_together_call_it_once(self):
        self.contact.write({'parent_id': False, 'is_company': True, 'name': 'Independent'})
        self.assertEqual(self.calls, [{self.contact: self.old}])

    def test_a_write_on_several_contacts_calls_it_once_with_each_former_customer(self):
        other = self.service._liwan_create({'name': 'Other customer', 'is_company': True})
        third = self.service._liwan_create({'name': 'Third contact', 'parent_id': other.id})
        stays = self.service._liwan_create({'name': 'Already there', 'parent_id': self.new.id})
        (self.contact | third | stays).write({'parent_id': self.new.id})
        self.assertEqual(self.calls, [{self.contact: self.old, third: other}])

    def test_the_contacts_that_follow_a_leaver_are_in_it(self):
        below = self.contact_under(self.contact)
        archived = self.contact_under(below, 'Archived below', active=False)
        company = self.contact_under(self.contact, 'Company below', is_company=True)
        self.contact_under(company, 'Below the company')
        for values, customer in (
            ({'parent_id': self.new.id}, self.new), ({'parent_id': False}, self.contact),
        ):
            with self.subTest(values=values):
                former = self.contact.commercial_partner_id
                self.calls.clear()
                self.contact.write(values)
                self.assertEqual((below | archived).commercial_partner_id, customer)
                self.assertEqual(self.calls, [{self.contact: former, below: former, archived: former}])

    def test_a_follower_hidden_from_the_caller_is_in_it(self):
        writer = new_test_user(self.env, login='contacts_left_branch', groups=WRITER_GROUPS)
        other_branch = self.env['res.company'].create({'name': 'Contacts left branch', 'parent_id': self.env.company.id})
        hidden = self.contact_under(self.contact, 'Hidden below', company_id=other_branch.id)
        below = self.contact_under(hidden, 'Below the hidden one')
        self.env.invalidate_all()
        self.assertFalse(hidden.with_user(writer).has_access('read'))
        self.service.with_user(writer)._liwan_update(self.contact.with_user(writer), {'parent_id': self.new.id})
        self.assertEqual((hidden | below).commercial_partner_id, self.new)
        self.assertEqual(self.calls, [{self.contact: self.old, hidden: self.old, below: self.old}])
        self.assertEqual({(contact.env.uid, contact.env.su) for contact in self.calls[0]}, {(writer.id, False)})

    def test_it_runs_in_the_environment_of_the_caller(self):
        writer = new_test_user(self.env, login='contacts_left_writer', groups=WRITER_GROUPS)
        service = self.service.with_user(writer)
        service._liwan_update(self.contact.with_user(writer), {'parent_id': self.new.id})
        service._liwan_update(self.colleague.with_user(writer), {'is_company': True})
        self.assertEqual(self.calls, [{self.contact: self.old}, {self.colleague: self.old}])
        self.assertEqual(self.envs, [(writer.id, False)] * 2)
        self.contact.write({'parent_id': False})
        self.assertEqual(self.envs[2:], [(self.env.uid, True)])

    def test_the_contact_list_of_a_customer_reaches_it(self):
        self.old.write({'child_ids': [(3, self.contact.id)]})
        self.assertFalse(self.contact.parent_id)
        self.assertEqual(self.calls, [{self.contact: self.old}])

    def test_a_write_that_moves_nobody_never_calls_it(self):
        for values in (
            {'name': 'Renamed'}, {'email': 'renamed@example.test'}, {'street': 'Olaya'}, {'active': False}, {'active': True},
            {'parent_id': self.old.id}, {'is_company': False}, {'parent_id': self.old.id, 'name': 'Same parent'},
        ):
            with self.subTest(values=values):
                self.contact.write(values)
                self.assertEqual(self.calls, [])
        self.old.write({'name': 'Renamed customer', 'vat': TAX_NUMBER})
        self.new.write({'is_company': False})
        self.assertEqual(self.calls, [])

    def test_a_move_inside_one_customer_never_calls_it(self):
        self.contact.write({'parent_id': self.colleague.id})
        self.assertEqual(self.contact.commercial_partner_id, self.old)
        self.assertEqual(self.calls, [])

    def test_a_customer_that_becomes_a_contact_never_calls_it_nor_do_its_followers(self):
        person = self.service._liwan_create({'name': 'Person'})
        follower = self.contact_under(person)
        person.write({'parent_id': self.new.id})
        self.assertEqual((person | follower).commercial_partner_id, self.new)
        self.assertEqual(self.calls, [])

    def test_a_follower_written_with_its_customer_did_not_leave_it(self):
        division = self.contact_under(self.new, 'Division', is_company=True)
        follower = self.contact_under(division)
        (division | follower).write({'is_company': False})
        self.assertEqual((division | follower).commercial_partner_id, self.new)
        self.assertEqual(self.calls, [])

    def test_a_company_detached_from_its_parent_never_calls_it(self):
        division = self.contact_under(self.old, 'Division', is_company=True)
        division.write({'parent_id': False})
        self.assertEqual(self.calls, [])


@tagged('post_install', '-at_install', 'liwan')
class TestFormerCompanyNumbers(CustomersCase):
    """Owner decision: a contact that becomes a customer of its own does not keep its former company's numbers."""

    def setUp(self):
        super().setUp()
        self.sign_in('cu_a_staff')
        self.house = self.created({
            'name': 'House', 'is_company': True, 'tax_number': TAX_NUMBER, 'commercial_registration': REGISTRATION,
            'address': {'street': 'King Fahd Rd', 'city': 'Riyadh', 'country_id': self.env.ref('base.sa').id},
        })
        self.person = self.created({'name': 'Employee', 'parent_id': self.house['id']})
        self.partner = self.env['res.partner'].browse(self.person['id'])
        self.assertEqual((self.partner.vat, self.partner.company_registry), (TAX_NUMBER, REGISTRATION))

    def patched(self, payload):
        """PATCH the contact, which must pass; its wire shape. The former company keeps everything."""
        response = self.api('PATCH', f'{CUSTOMERS}/{self.person["id"]}', payload)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.api('GET', f'{CUSTOMERS}/{self.house["id"]}').json(), self.house)
        return response.json()

    def assert_numbers(self, body, tax_number, registration):
        self.assertEqual((body['tax_number'], body['commercial_registration']), (tax_number, registration))
        self.env.invalidate_all()
        self.assertEqual((self.partner.vat or None, self.partner.company_registry or None), (tax_number, registration))

    def test_a_detached_contact_loses_the_numbers_and_keeps_the_address(self):
        body = self.patched({'parent_id': None})
        self.assert_numbers(body, None, None)
        self.assertEqual((body['parent'], body['address']), (None, self.house['address']))
        self.assertEqual(set(body), set(self.person))

    def test_a_contact_made_a_company_loses_the_numbers_and_keeps_the_address(self):
        body = self.patched({'is_company': True})
        self.assert_numbers(body, None, None)
        self.assertEqual((body['parent']['id'], body['address']), (self.house['id'], self.house['address']))

    def test_a_detached_contact_made_a_company_loses_the_numbers(self):
        self.assert_numbers(self.patched({'parent_id': None, 'is_company': True}), None, None)

    def test_the_contacts_under_a_detached_contact_lose_the_numbers_too(self):
        below = self.env['res.partner'].create({'name': 'Below', 'parent_id': self.partner.id, 'liwan_party': True})
        self.assertEqual(below.vat, TAX_NUMBER)
        self.patched({'parent_id': None})
        self.env.invalidate_all()
        self.assertFalse(below.vat or below.company_registry)

    def test_nulls_in_the_same_request_clear_them(self):
        body = self.patched({'parent_id': None, 'tax_number': None, 'commercial_registration': None})
        self.assert_numbers(body, None, None)

    def test_a_number_given_in_the_same_request_wins(self):
        self.assert_numbers(self.patched({'parent_id': None, 'tax_number': OWN_TAX_NUMBER}), OWN_TAX_NUMBER, None)

    def test_both_numbers_given_in_the_same_request_win_even_when_unchanged(self):
        body = self.patched({'parent_id': None, 'tax_number': TAX_NUMBER, 'commercial_registration': REGISTRATION})
        self.assert_numbers(body, TAX_NUMBER, REGISTRATION)

    def test_the_cleared_tax_number_is_not_checked_against_a_new_country(self):
        if self.env['ir.module.module']._get('base_vat').state != 'installed':
            self.skipTest('base_vat is not installed')
        body = self.patched({'parent_id': None, 'address': {'country_id': self.env.ref('base.be').id}})
        self.assert_numbers(body, None, None)

    def test_an_edit_that_detaches_nobody_keeps_them(self):
        for payload in ({'name': 'Renamed'}, {'is_company': False}, {'parent_id': self.house['id']}):
            with self.subTest(payload=payload):
                self.assert_numbers(self.patched(payload), TAX_NUMBER, REGISTRATION)

    def test_a_contact_moved_to_another_company_takes_its_numbers(self):
        other = self.created({'name': 'Other house', 'is_company': True, 'tax_number': OWN_TAX_NUMBER})
        self.assert_numbers(self.patched({'parent_id': other['id']}), OWN_TAX_NUMBER, None)

    def test_a_company_under_a_parent_keeps_its_own_numbers_when_detached(self):
        division = self.env['res.partner'].create({
            'name': 'Division', 'is_company': True, 'parent_id': self.house['id'], 'liwan_party': True,
            'vat': OWN_TAX_NUMBER, 'company_registry': '2020202020',
        })
        response = self.api('PATCH', f'{CUSTOMERS}/{division.id}', {'parent_id': None})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            (response.json()['tax_number'], response.json()['commercial_registration']), (OWN_TAX_NUMBER, '2020202020'),
        )
