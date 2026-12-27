# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A customer that owns financial documents never becomes a contact of a company. The owners of the documents are tested in
their own addons; here ``_liwan_owns_documents`` answers yes for the customers of ``self.owners``."""
from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_customers.tests.common import CUSTOMERS, CustomersCase

CODE = 'customer_has_documents'
MESSAGE = (
    'This customer has financial documents of its own, so it cannot become a contact of a company. Create a new contact under '
    'the company instead.'
)
ARABIC = (
    'لهذا العميل مستندات مالية باسمه، لذلك لا يمكن جعله جهة اتصال تابعة لشركة. '
    'أنشئ جهة اتصال جديدة تحت الشركة بدلًا من ذلك.'
)


class DocumentOwners:
    """``self.owners`` own documents, and ``self.asked`` records whom the extension point was asked about."""

    def setUp(self):
        super().setUp()
        self.owners = self.env['res.partner']
        self.asked = asked = []

        def owns_documents(partners):
            asked.append(partners.ids)
            return bool(set(partners.ids) & set(self.owners.ids))

        self.patch(self.registry['res.partner'], '_liwan_owns_documents', owns_documents)


@tagged('post_install', '-at_install', 'liwan')
class TestCompanyJoin(DocumentOwners, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.service = cls.env['liwan.customers.service']
        cls.house = cls.service._liwan_create({'name': 'House', 'is_company': True})
        cls.other = cls.service._liwan_create({'name': 'Other house', 'is_company': True})
        cls.person = cls.service._liwan_create({'name': 'Person'})
        cls.contact = cls.service._liwan_create({'name': 'Contact', 'parent_id': cls.house.id})
        cls.division = cls.env['res.partner'].create({
            'name': 'Division', 'is_company': True, 'parent_id': cls.house.id, 'liwan_party': True,
        })

    def assert_refused(self, write):
        with self.assertRaises(LiwanAccessRule) as caught:
            write()
        refusal = caught.exception
        self.assertEqual((refusal.code, refusal.status, refusal.message, refusal.details), (CODE, 422, MESSAGE, None))

    def test_every_write_that_makes_a_contact_of_an_owner_is_refused(self):
        self.owners = self.person | self.other | self.division
        cases = {
            'a first parent': lambda: self.person.write({'parent_id': self.house.id}),
            'an assignment': lambda: setattr(self.person, 'parent_id', self.house),
            'the contacts of the company': lambda: self.house.write({'child_ids': [(4, self.person.id)]}),
            'the contacts of a new company': lambda: self.env['res.partner'].create({
                'name': 'New house', 'is_company': True, 'child_ids': [(4, self.person.id)],
            }),
            'a contact of a contact': lambda: self.person.write({'parent_id': self.contact.id}),
            'a company that becomes a contact': lambda: self.other.write({'is_company': False, 'parent_id': self.house.id}),
            'company unticked under a parent': lambda: self.division.write({'is_company': False}),
            'the company type under a parent': lambda: self.division.write({'company_type': 'person'}),
            'one of several': lambda: (self.contact | self.person).write({'parent_id': self.other.id}),
            'the service': lambda: self.service._liwan_update(self.person, {'parent_id': self.house.id}),
        }
        for name, write in cases.items():
            with self.subTest(name=name), self.env.cr.savepoint() as savepoint:
                self.assert_refused(write)
                savepoint.rollback()
                self.env.invalidate_all()
                self.assertFalse(self.person.parent_id)
                self.assertEqual(self.division.commercial_partner_id, self.division)

    def test_an_import_does_not_attach_an_owner(self):
        self.owners = self.person
        loaded = self.env['res.partner'].load(['.id', 'parent_id/.id'], [[str(self.person.id), str(self.house.id)]])
        self.assertFalse(loaded['ids'])
        self.assertIn(MESSAGE, loaded['messages'][0]['message'])
        self.assertFalse(self.person.parent_id)

    def test_a_customer_without_documents_joins(self):
        self.person.write({'parent_id': self.house.id})
        self.division.write({'is_company': False})
        self.assertEqual((self.person | self.division).commercial_partner_id, self.house)
        self.assertEqual(self.asked, [self.person.ids, self.division.ids])

    def test_other_writes_of_an_owner_never_ask(self):
        self.owners = self.person | self.contact | self.division | self.other
        for partner, values in (
            (self.contact, {'parent_id': self.other.id}), (self.contact, {'parent_id': False}),
            (self.contact, {'is_company': True}), (self.person, {'name': 'Renamed'}), (self.person, {'active': False}),
            (self.person, {'parent_id': False}), (self.person, {'is_company': True}), (self.other, {'is_company': False}),
            (self.other, {'parent_id': self.house.id}), (self.division, {'parent_id': self.other.id}),
            (self.division, {'parent_id': False}),
        ):
            with self.subTest(partner=partner.name, values=values), self.env.cr.savepoint() as savepoint:
                partner.write(values)
                savepoint.rollback()
                self.env.invalidate_all()
        self.assertEqual(self.asked, [])

    def test_the_message_is_arabic_for_an_arabic_reader(self):
        self.env['res.lang']._activate_lang('ar_001')
        self.owners = self.person
        with self.assertRaises(LiwanAccessRule) as caught:
            self.person.with_context(lang='ar_001').write({'parent_id': self.house.id})
        self.assertEqual(caught.exception.message, ARABIC)


@tagged('post_install', '-at_install', 'liwan')
class TestCompanyJoinRoute(DocumentOwners, CustomersCase):

    def setUp(self):
        super().setUp()
        self.sign_in('cu_a_staff')
        self.house = self.created({'name': 'House', 'is_company': True})

    def test_the_route_refuses_and_writes_nothing(self):
        # Refused before the customer is asked to clear its address, which would not help.
        person = self.created({'name': 'Person', 'address': {'city': 'Riyadh'}})
        self.owners = self.env['res.partner'].browse(person['id'])
        response = self.api('PATCH', f'{CUSTOMERS}/{person["id"]}', {'name': 'Renamed', 'parent_id': self.house['id']})
        self.assertEqual((response.status_code, response.json()), (422, {'code': CODE, 'message': MESSAGE}))
        self.assertEqual(self.api('GET', f'{CUSTOMERS}/{person["id"]}').json(), person)

    def test_a_customer_without_documents_is_attached(self):
        person = self.created({'name': 'Person'})
        response = self.api('PATCH', f'{CUSTOMERS}/{person["id"]}', {'parent_id': self.house['id']})
        self.assertEqual((response.status_code, response.json()['parent']['id']), (200, self.house['id']), response.text)
