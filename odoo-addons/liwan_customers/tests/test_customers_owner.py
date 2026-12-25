# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The employee responsible for a customer: who sets it, how the list filters on it and the history of its changes."""
from odoo.exceptions import AccessError
from odoo.tests import tagged

from odoo.addons.liwan_customers.models.privacy_hooks import ERASED_NAME
from odoo.addons.liwan_customers.tests.common import (
    CUSTOMERS,
    EXPORT,
    NOT_FOUND,
    CustomersCase,
)


def person(user):
    return {'id': user.id, 'name': user.name, 'user_id': user.id}


@tagged('post_install', '-at_install', 'liwan')
class TestCustomersOwner(CustomersCase):

    def patch_customer(self, customer_id, payload):
        return self.api('PATCH', f'{CUSTOMERS}/{customer_id}', payload)

    def set_owner(self, customer_id, user):
        """PATCH the owner (nobody when ``user`` is None) and return the customer on the wire."""
        response = self.patch_customer(customer_id, {'owner_id': user and user.id})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def history(self, customer_id, query=''):
        response = self.api('GET', f'{CUSTOMERS}/{customer_id}/history{query}')
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def owned_ids(self, owner):
        response = self.api('GET', f'{CUSTOMERS}?owner_id={owner}')
        self.assertEqual(response.status_code, 200, response.text)
        return {item['id'] for item in response.json()['items']}

    # ---- the owner ----

    def test_a_manager_sets_and_clears_the_owner(self):
        self.sign_in('cu_a_staff')
        customer = self.created({'name': 'Owned', 'owner_id': self.member.id})
        self.assertEqual(customer['owner'], person(self.member))
        self.assertEqual(self.set_owner(customer['id'], self.a_admin)['owner'], person(self.a_admin))
        listed = self.api('GET', f'{CUSTOMERS}?q=Owned').json()['items']
        self.assertEqual([item['owner'] for item in listed], [person(self.a_admin)])
        self.assertIsNone(self.set_owner(customer['id'], None)['owner'])
        self.assertIsNone(self.api('GET', f'{CUSTOMERS}/{customer["id"]}').json()['owner'])

    def test_a_reader_without_manage_cannot_change_the_owner(self):
        customer = self.env['liwan.customers.service']._liwan_create({'name': 'Read only'})
        self.sign_in('cu_exporter')
        response = self.patch_customer(customer.id, {'owner_id': self.member.id})
        self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'))
        self.assertFalse(customer.user_id)

    def test_only_an_active_employee_of_the_working_company_can_be_the_owner(self):
        self.sign_in('cu_a_staff')
        customer = self.created({'name': 'Strict owner'})
        refused = {
            'unknown': NOT_FOUND, 'archived': self.gone.id, 'portal': self.portal.id, 'vendor support': self.support.id,
            'another branch': self.b_admin.id, 'zero': 0, 'boolean': True, 'text': 'me',
        }
        for reason, owner_id in refused.items():
            with self.subTest(reason=reason):
                for response in (
                    self.patch_customer(customer['id'], {'owner_id': owner_id}),
                    self.create_customer({'name': 'Refused', 'owner_id': owner_id}),
                ):
                    self.assertEqual(response.status_code, 422, response.text)
                    self.assertEqual((response.json()['code'], response.json()['field']), ('invalid', 'owner_id'))
        self.assertEqual(self.listed_ids(), [customer['id']])
        self.assertIsNone(self.api('GET', f'{CUSTOMERS}/{customer["id"]}').json()['owner'])

    def test_only_the_service_writes_the_owner(self):
        customer = self.env['liwan.customers.service']._liwan_create({'name': 'Guarded owner'})
        with self.assertRaisesRegex(AccessError, 'use_liwan_customers_service'):
            customer.with_user(self.a_staff).with_company(self.branch_a).write({'user_id': self.member.id})

    def test_an_owner_of_another_branch_is_named_to_every_reader_of_a_shared_customer(self):
        self.sign_in('cu_b_staff')
        customer = self.created({'name': 'Shared owner', 'owner_id': self.b_admin.id})
        # An access administrator reads only the users homed in the working company.
        for login in ('cu_a_staff', 'mb_a_admin'):
            with self.subTest(login=login):
                self.sign_in(login)
                self.assertEqual(self.api('GET', f'{CUSTOMERS}/{customer["id"]}').json()['owner'], person(self.b_admin))
                self.assertIn(customer['id'], self.listed_ids('Shared owner'))

    def test_a_contact_starts_with_the_owner_of_its_company_unless_the_request_names_one(self):
        self.sign_in('cu_a_staff')
        house = self.created({'name': 'House', 'is_company': True, 'owner_id': self.member.id})
        contact = self.created({'name': 'Contact', 'parent_id': house['id']})
        self.assertEqual(contact['owner'], person(self.member))
        self.assertIsNone(self.created({'name': 'Free contact', 'parent_id': house['id'], 'owner_id': None})['owner'])

    def test_a_new_owner_gets_no_mail_with_a_link_into_odoo(self):
        self.sign_in('cu_a_staff')
        customer = self.created({'name': 'Quiet', 'owner_id': self.member.id})
        self.set_owner(customer['id'], self.a_admin)
        self.assertFalse(self.env['mail.message'].search_count([
            ('model', '=', 'res.partner'), ('res_id', '=', customer['id']), ('message_type', '=', 'user_notification'),
        ]))

    # ---- the list filter ----

    def test_the_list_and_the_export_filter_by_owner(self):
        self.sign_in('cu_a_staff')
        mine = self.created({'name': 'Mine', 'owner_id': self.member.id})['id']
        other = self.created({'name': 'Other', 'owner_id': self.a_admin.id})['id']
        nobody = self.created({'name': 'Nobody'})['id']
        self.assertEqual(self.owned_ids(self.member.id), {mine})
        self.assertEqual(self.owned_ids(self.a_admin.id), {other})
        self.assertEqual(self.owned_ids('none'), {nobody})
        for raw in ('me', '0', ''):
            with self.subTest(raw=raw):
                response = self.api('GET', f'{CUSTOMERS}?owner_id={raw}')
                self.assertEqual((response.status_code, response.json()['field']), (422, 'owner_id'))
        self.sign_in('cu_exporter')
        exported = self.api('GET', f'{EXPORT}?owner_id=none').content.decode('utf-8-sig').splitlines()
        self.assertEqual([line.split(',')[0] for line in exported], ['name', 'Nobody'])

    # ---- the history ----

    def test_the_history_lists_the_owner_changes_newest_first_with_their_author(self):
        self.sign_in('cu_a_staff')
        customer_id = self.created({'name': 'Tracked'})['id']
        self.set_owner(customer_id, self.member)
        self.patch_customer(customer_id, {'name': 'Tracked renamed', 'email': 'tracked@example.test'})
        self.sign_in('mb_a_admin')
        self.set_owner(customer_id, self.a_admin)
        self.set_owner(customer_id, None)
        self.sign_in('cu_exporter')
        page = self.history(customer_id)
        self.assertEqual(page['total'], 3)
        self.assertEqual([set(item) for item in page['items']], [{'id', 'author', 'at', 'changes'}] * 3)
        admin, staff = ({'id': user.partner_id.id, 'name': user.name} for user in (self.a_admin, self.a_staff))
        self.assertEqual([item['author'] for item in page['items']], [admin, admin, staff])
        changes = [change for item in page['items'] for change in item['changes']]
        self.assertEqual({change['field'] for change in changes}, {'user_id'})
        self.assertEqual([(change['old_id'], change['new_id']) for change in changes], [
            (self.a_admin.id, None), (self.member.id, self.a_admin.id), (None, self.member.id),
        ])
        self.assertEqual([(change['old'], change['new']) for change in changes], [
            (self.a_admin.name, ''), (self.member.name, self.a_admin.name), ('', self.member.name),
        ])
        second = self.history(customer_id, '?limit=1&offset=1')
        self.assertEqual((second['items'], second['total']), ([page['items'][1]], 3))

    def test_the_history_of_a_customer_the_caller_cannot_see_is_a_404(self):
        self.settings.sharing = 'branch'
        self.sign_in('cu_b_staff')
        customer = self.created({'name': 'Of branch B', 'owner_id': self.b_admin.id})
        self.sign_in('cu_a_staff')
        for customer_id in (customer['id'], self.member.partner_id.id, NOT_FOUND):
            with self.subTest(customer_id=customer_id):
                response = self.api('GET', f'{CUSTOMERS}/{customer_id}/history')
                self.assertEqual((response.status_code, response.json()['code']), (404, 'not_found'))

    # ---- the privacy erase ----

    def test_an_erase_keeps_the_owner_and_its_history_and_the_history_names_no_erased_data(self):
        self.sign_in('cu_a_staff')
        customer_id = self.created({'name': 'Layla Erased', 'email': 'layla@example.test'})['id']
        self.set_owner(customer_id, self.member)
        # Tracked by stock and left in the chatter by the erase: the history must not serve them.
        self.patch_customer(customer_id, {'name': 'Layla Renamed', 'email': 'layla.new@example.test'})
        self.sign_in('wc_root_admin')
        before = self.history(customer_id)
        self.assertEqual(before['total'], 1)
        preview = self.api('POST', f'{CUSTOMERS}/{customer_id}/privacy/erase-preview').json()
        erased = self.api('POST', f'{CUSTOMERS}/{customer_id}/privacy/erase', {
            'token': preview['token'], 'confirmation': 'Layla Renamed', 'reason': 'Customer request',
        })
        self.assertEqual(erased.status_code, 200, erased.text)
        customer = self.api('GET', f'{CUSTOMERS}/{customer_id}').json()
        self.assertEqual((customer['name'], customer['owner']), (ERASED_NAME % customer_id, person(self.member)))
        after = self.api('GET', f'{CUSTOMERS}/{customer_id}/history')
        self.assertEqual(after.json(), before)
        self.assertNotIn('layla', after.text.lower())
