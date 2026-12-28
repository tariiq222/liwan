# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A lead is linked to a customer by staff and at the latest when it is won, and a lead edit never writes a customer."""
from unittest.mock import patch

from odoo.tests import tagged

from .common import LiwanCrmCase
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

URL = '/api/v1/crm/opportunities'
PHONE = '+966501234567'


@tagged('post_install', '-at_install', 'liwan')
class TestCrmCustomerLink(LiwanCrmCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.package = cls.make_package(1000)
        cls.service = cls.env['liwan.customers.service']

    def customer(self, name='Known', phone=PHONE, **values):
        return self.service._liwan_create({'name': name, 'phone': phone, **values})

    def lead(self, **vals):
        return self.make_lead(self.agent, contact_name='Lead person', phone=PHONE, **vals)

    def link(self, user, lead, **body):
        return self.as_user(user).api('POST', f'{URL}/{lead.id}/customer', json=body)

    def won(self, user, lead, **body):
        return self.as_user(user).api('POST', f'{URL}/{lead.id}/won', json={
            'package_id': self.package.id, 'final_price': 1000, **body,
        })

    # Linking by staff

    def test_a_lead_is_linked_to_a_new_customer_made_from_its_data(self):
        lead = self.lead(email_from='lead@example.test')
        response = self.link(self.agent, lead)
        self.assertEqual(response.status_code, 200, response.text)
        customer = self.env['res.partner'].browse(response.json()['customer']['id'])
        self.assertEqual((lead.partner_id, customer.name, customer.phone_sanitized), (customer, 'Lead person', PHONE))
        self.assertEqual(customer.email, 'lead@example.test')
        self.assertTrue(customer.liwan_party)

    def test_a_customer_with_the_phone_answers_conflict_with_the_candidates_and_links_nothing(self):
        known = self.customer()
        lead = self.lead()
        response = self.link(self.agent, lead)
        self.assertEqual((response.status_code, response.json()['code']), (409, 'conflict'))
        self.assertEqual(response.json()['details']['candidates'], [{'id': known.id, 'name': 'Known', 'phone_last4': '4567'}])
        self.assertFalse(lead.partner_id)
        self.assertEqual(self.link(self.agent, lead, customer_id=known.id).json()['customer'], {'id': known.id, 'name': 'Known'})
        self.assertEqual(lead.partner_id, known)

    def test_a_new_customer_can_be_asked_for_next_to_an_existing_one(self):
        known = self.customer()
        lead = self.lead()
        self.assertEqual(self.link(self.agent, lead, create_new=True).status_code, 200)
        self.assertNotEqual(lead.partner_id, known)

    def test_a_linked_lead_keeps_its_customer(self):
        known = self.customer()
        other = self.customer('Other', '+966500000999')
        lead = self.lead()
        self.assertEqual(self.link(self.agent, lead, customer_id=known.id).status_code, 200)
        self.assertEqual(self.link(self.agent, lead, customer_id=known.id).status_code, 200)
        for body in ({'customer_id': other.id}, {'create_new': True}):
            response = self.link(self.agent, lead, **body)
            self.assertEqual((response.status_code, response.json()['code']), (409, 'already_linked'), body)
        self.assertEqual(lead.partner_id, known)

    def test_the_body_is_validated(self):
        lead = self.lead()
        for body in ({'customer_id': 'x'}, {'customer_id': 0}, {'create_new': 'yes'}, {'extra': 1},
                     {'customer_id': 1, 'create_new': True}):
            self.assertEqual(self.link(self.agent, lead, **body).status_code, 422, body)
        self.assertEqual(self.link(self.agent, lead, customer_id=999999999).status_code, 404)
        self.assertFalse(lead.partner_id)

    def test_a_caller_without_the_work_capability_is_refused(self):
        lead = self.lead()
        reader = self.custom_user('crm_link_reader', ['crm.leads.read'])
        for user in (reader, self.outsider):
            self.assertEqual(self.link(user, lead).status_code, 403, user.login)
        self.assertFalse(lead.partner_id)

    def test_another_agents_lead_and_another_companys_lead_are_refused(self):
        self.set_visibility('own')
        other_agents = self.make_lead(self.agent2, contact_name='Theirs', phone='+966500000555')
        self.assertEqual(self.link(self.agent, other_agents).status_code, 404)
        foreign = self.make_lead(None, company=self.other_company, contact_name='Foreign', phone='+966500000556')
        self.assertEqual(self.link(self.manager, foreign).status_code, 404)
        self.assertFalse(other_agents.partner_id | foreign.partner_id)

    def test_a_customer_of_another_company_is_not_found(self):
        self.env['liwan.customers.settings']._liwan_current().sharing = 'branch'
        foreign = self.service.with_company(self.other_company)._liwan_create({'name': 'Foreign', 'phone': '+966500000777'})
        lead = self.lead()
        self.assertEqual(self.link(self.agent, lead, customer_id=foreign.id).status_code, 404)

    def test_a_closed_lead_is_not_linked(self):
        lead = self.lead()
        self.assertEqual(self.won(self.agent, lead).status_code, 200)
        other = self.make_lead(self.agent, contact_name='Closed', phone='+966500000888')
        other.action_set_lost()
        for closed in (lead, other):
            response = self.link(self.agent, closed)
            self.assertEqual((response.status_code, response.json()['code']), (409, 'conflict'), closed.won_status)

    # Winning

    def test_a_won_lead_is_linked_at_the_latest_when_it_is_won(self):
        lead = self.lead()
        response = self.won(self.agent, lead)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(lead.partner_id.phone_sanitized, PHONE)
        self.assertEqual(response.json()['customer'], {'id': lead.partner_id.id, 'name': 'Lead person'})

    def test_winning_with_a_customer_that_has_the_phone_needs_a_choice_and_changes_nothing_until_made(self):
        known = self.customer()
        lead = self.lead()
        refused = self.won(self.agent, lead)
        self.assertEqual((refused.status_code, refused.json()['code']), (409, 'conflict'))
        self.assertEqual((lead.won_status, bool(lead.partner_id)), ('pending', False))
        self.assertEqual(self.won(self.agent, lead, customer_id=known.id).status_code, 200)
        self.assertEqual((lead.won_status, lead.partner_id), ('won', known))

    def test_winning_a_lead_that_is_already_linked_keeps_its_customer(self):
        known = self.customer()
        lead = self.lead(partner_id=known.id)
        self.assertEqual(self.won(self.agent, lead).status_code, 200)
        self.assertEqual(lead.partner_id, known)

    def test_a_won_call_outcome_links_too(self):
        lead = self.lead()
        outcome = self.env.ref('liwan_crm.outcome_sold')
        response = self.as_user(self.agent).api('POST', f'{URL}/{lead.id}/calls', json={
            'outcome_id': outcome.id, 'package_id': self.package.id, 'final_price': 1000, 'create_new': True,
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(lead.partner_id)

    # A lead edit never writes a customer

    def test_editing_a_linked_leads_phone_and_email_leaves_the_customer_unchanged(self):
        known = self.customer(email='known@example.test')
        lead = self.lead(email_from='lead@example.test')
        self.link(self.agent, lead, customer_id=known.id)
        response = self.as_user(self.agent).api('PATCH', f'{URL}/{lead.id}', json={
            'phone': '0507777777', 'email': 'changed@example.test',
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['phone'], '+966507777777')
        known.invalidate_recordset()
        self.assertEqual((known.phone_sanitized, known.email), (PHONE, 'known@example.test'))
        self.assertEqual(lead.phone, '+966507777777')

    def test_a_direct_write_of_a_leads_phone_and_email_leaves_its_customer_unchanged(self):
        known = self.customer(email='known@example.test')
        lead = self.lead(partner_id=known.id)
        lead.write({'phone': '+966507777778', 'email_from': 'other@example.test'})
        lead.flush_recordset()
        known.invalidate_recordset()
        self.assertEqual((known.phone_sanitized, known.email), (PHONE, 'known@example.test'))

    # Who sees the customer

    def test_the_customer_name_reaches_only_a_caller_who_may_pick_a_customer(self):
        self.set_visibility('all')
        known = self.customer()
        lead = self.lead(partner_id=known.id)
        reader = self.custom_user('crm_ref_reader', ['crm.leads.read'])
        picker = self.custom_user('crm_ref_picker', ['crm.leads.read', 'customers.read'])
        expected = {reader: None, picker: {'id': known.id, 'name': 'Known'}, self.agent: {'id': known.id, 'name': 'Known'}}
        for user, customer in expected.items():
            self.as_user(user)
            one = self.api('GET', f'{URL}/{lead.id}').json()
            listed = next(item for item in self.api('GET', URL).json()['items'] if item['id'] == lead.id)
            self.assertEqual((one['customer'], listed['customer']), (customer, customer), user.login)

    def test_a_linked_customer_company_name_requires_customer_visibility(self):
        self.set_visibility('all')
        known = self.customer('Customer organization', is_company=True)
        lead = self.lead(partner_id=known.id)
        self.assertEqual(lead.partner_name, 'Customer organization')
        reader = self.custom_user('crm_company_reader', ['crm.leads.read'])
        for user, expected in ((reader, ''), (self.agent, 'Customer organization')):
            self.as_user(user)
            detail = self.api('GET', f'{URL}/{lead.id}')
            self.assertEqual(detail.status_code, 200, detail.text)
            listed = next(item for item in self.api('GET', URL).json()['items'] if item['id'] == lead.id)
            self.assertEqual((detail.json()['company_name'], listed['company_name']), (expected, expected))
        self.hide(known)
        self.as_agent()
        for response in (self.api('GET', f'{URL}/{lead.id}'), self.api('GET', URL)):
            self.assertEqual(response.status_code, 200, response.text)
            self.assertNotIn('Customer organization', response.text)
        detail = self.api('GET', f'{URL}/{lead.id}').json()
        self.assertEqual(detail['company_name'], '')
        self.assertIsNone(detail['customer'])

    def test_a_list_resolves_the_customers_of_its_page_once(self):
        self.set_visibility('all')
        for index in range(3):
            phone = f'+96650000010{index}'
            self.make_lead(self.agent, contact_name=f'Person {index}', phone=phone, partner_id=self.customer(f'Known {index}', phone).id)
        self.as_user(self.agent)
        self.api('GET', URL)
        searches = []
        original = type(self.env['res.partner']).search

        def counting(records, domain, *args, **kwargs):
            searches.append(domain)
            return original(records, domain, *args, **kwargs)

        with patch.object(type(self.env['res.partner']), 'search', counting):
            items = self.api('GET', URL).json()['items']
        self.assertEqual(sum(1 for item in items if item['customer']), 3)
        self.assertEqual(len([d for d in searches if any(leaf[0] == 'liwan_party' for leaf in d if isinstance(leaf, tuple))]), 1)

    # The call body

    def test_a_customer_choice_without_a_sale_is_refused_on_a_call(self):
        lead = self.lead()
        outcome = self.env.ref('liwan_crm.outcome_sold')
        for body in ({'customer_id': 1}, {'create_new': True}):
            response = self.as_user(self.agent).api('POST', f'{URL}/{lead.id}/calls', json={'outcome_id': outcome.id, **body})
            self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'), body)

    # A link to a customer the caller cannot see

    def hidden_customer(self):
        """A customer of another branch that a lead of this one is linked to: shared when linked, moved afterwards."""
        return self.service._liwan_create({'name': 'Hidden Name', 'phone': '+966500000777'})

    def hide(self, customer):
        self.env['liwan.customers.settings']._liwan_current().sharing = 'branch'
        customer.company_id = self.other_company

    def test_a_lead_linked_to_a_hidden_customer_is_never_relinked_and_reveals_nothing(self):
        hidden = self.hidden_customer()
        lead = self.lead(partner_id=hidden.id)
        self.hide(hidden)
        other = self.customer('Other', '+966500000999')
        for body in ({}, {'create_new': True}, {'customer_id': other.id}):
            response = self.link(self.agent, lead, **body)
            self.assertEqual((response.status_code, response.json()['code']), (409, 'already_linked'), body)
            self.assertNotIn('Hidden Name', response.text)
            self.assertNotIn(str(hidden.id), response.text.replace(str(lead.id), ''))
        self.assertEqual(lead.partner_id, hidden)
        self.assertIsNone(self.as_user(self.agent).api('GET', f'{URL}/{lead.id}').json()['customer'])

    def test_winning_a_lead_linked_to_a_hidden_customer_keeps_the_link_and_names_nothing(self):
        hidden = self.hidden_customer()
        lead = self.lead(partner_id=hidden.id)
        self.hide(hidden)
        response = self.won(self.agent, lead)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNone(response.json()['customer'])
        self.assertNotIn('Hidden Name', response.text)
        self.assertEqual((lead.won_status, lead.partner_id), ('won', hidden))

    def test_winning_a_lead_linked_to_a_hidden_customer_with_a_choice_is_refused_before_any_write(self):
        hidden = self.hidden_customer()
        lead = self.lead(partner_id=hidden.id)
        self.hide(hidden)
        other = self.customer('Other', '+966500000999')
        for body in ({'create_new': True}, {'customer_id': other.id}):
            response = self.won(self.agent, lead, **body)
            self.assertEqual((response.status_code, response.json()['code']), (409, 'already_linked'), body)
            self.assertNotIn('Hidden Name', response.text)
            self.assertEqual((lead.won_status, lead.partner_id, lead.liwan_package_id.id), ('pending', hidden, False))

    def test_a_caller_who_may_not_pick_is_forbidden_whether_or_not_the_lead_links_a_hidden_customer(self):
        # The routes need a pick capability before the model is reached, so this is checked on the model.
        hidden = self.hidden_customer()
        linked = self.lead(partner_id=hidden.id)
        self.hide(hidden)
        unlinked = self.make_lead(self.agent, contact_name='Unlinked', phone='+966500000888')
        reader = self.custom_user('crm_pick_denied', ['crm.leads.read'])
        for lead in (linked, unlinked):
            with self.assertRaises(LiwanAccessRule) as caught:
                lead.with_user(reader)._liwan_link_customer()
            self.assertEqual((caught.exception.status, caught.exception.code), (403, 'forbidden'))

    def test_a_lead_linked_to_an_archived_customer_is_replaced(self):
        old = self.customer('Old', '+966500000444')
        lead = self.lead(partner_id=old.id)
        old.active = False
        other = self.customer('Other', '+966500000999')
        self.assertEqual(self.link(self.agent, lead, customer_id=other.id).status_code, 200)
        self.assertEqual(lead.partner_id, other)

    # What stock Odoo does with the lead's own data once it has a customer (pinned, not decided)

    def test_linking_a_lead_sets_its_contact_data_from_the_customer_and_a_customer_edit_follows(self):
        known = self.customer('Known Co', '+966500000321', email='known@example.test')
        lead = self.lead(email_from='lead@example.test')
        self.assertEqual((lead.contact_name, lead.email_from, lead.phone), ('Lead person', 'lead@example.test', PHONE))
        self.assertEqual(self.link(self.agent, lead, customer_id=known.id).status_code, 200)
        lead.invalidate_recordset()
        self.assertEqual(
            (lead.contact_name, lead.email_from, lead.phone), ('Known Co', 'known@example.test', '+966500000321'),
        )
        self.service._liwan_update(known, {'name': 'Renamed Co', 'phone': '+966500000322', 'email': 'new@example.test'})
        lead.invalidate_recordset()
        # The email and the phone follow the customer; the contact name keeps the value copied at the link.
        self.assertEqual(
            (lead.contact_name, lead.email_from, lead.phone), ('Known Co', 'new@example.test', '+966500000322'),
        )


@tagged('post_install', '-at_install', 'liwan')
class TestCrmCustomerLinkCompany(LiwanCrmCase):
    """Stock voids the company of a lead nobody holds when it is linked to a shared customer: a link here never does."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.service = cls.env['liwan.customers.service']
        cls.package = cls.make_package(1000)
        cls.branch = cls.env['res.company'].create({'name': 'CRM branch', 'parent_id': cls.company.id})
        cls.offer(cls.package, cls.branch)
        cls.branch_manager = cls._user('crm_branch_manager', 'CRM Branch Manager', 'liwan_crm.role_crm_manager')
        cls.branch_manager.write({'company_ids': [(4, cls.branch.id)], 'company_id': cls.branch.id})
        cls.env['liwan.access.service']._liwan_replace_assignments(cls.branch_manager, [{
            'role_id': cls.env.ref('liwan_crm.role_crm_manager').id, 'company_id': cls.branch.id,
        }])
        cls.phones = (f'+9665010{number:05d}' for number in range(1, 100000))
        cls.no_team = cls.env['crm.team']
        cls.shared_team = cls.env['crm.team'].create({'name': 'Team of every company', 'company_id': False})

    def set_sharing(self, mode):
        self.env['liwan.customers.settings']._liwan_current().sharing = mode

    def customer(self, company):
        return self.service.with_company(company)._liwan_create({'name': 'Known', 'phone': next(self.phones)})

    def pool_lead(self, company, team):
        return self.make_lead(None, company=company, contact_name='Pool', phone=next(self.phones), team_id=team.id)

    def assertKeepsCompany(self, response, lead, company, customer=None):
        self.assertEqual(response.status_code, 200, response.text)
        self.env.invalidate_all()
        self.assertEqual(lead.company_id, company)
        self.assertTrue(lead.partner_id)
        if customer:
            self.assertEqual(lead.partner_id, customer)
        self.assertEqual(self.api('GET', f'{URL}/{lead.id}').status_code, 200)

    def check_every_pool_lead(self, action, body):
        """``action`` with a named customer, a new one and one made from the lead, on every kind of lead nobody holds."""
        for user, company in ((self.manager, self.company), (self.branch_manager, self.branch)):
            self.as_user(user)
            for sharing in ('establishment', 'branch'):
                self.set_sharing(sharing)
                for team in (self.no_team, self.shared_team):
                    known = self.customer(company)
                    for choice, customer in (({'customer_id': known.id}, known), ({'create_new': True}, None), ({}, None)):
                        with self.subTest(company=company.name, sharing=sharing, team=team.name, choice=[*choice]):
                            lead = self.pool_lead(company, team)
                            response = self.api('POST', f'{URL}/{lead.id}/{action}', json={**body, **choice})
                            self.assertKeepsCompany(response, lead, company, customer)

    def test_linking_a_lead_nobody_holds_keeps_its_company(self):
        self.check_every_pool_lead('customer', {})

    def test_winning_a_lead_nobody_holds_keeps_its_company(self):
        self.check_every_pool_lead('won', {'package_id': self.package.id, 'final_price': 1000})

    def test_a_won_call_on_a_lead_nobody_holds_keeps_its_company(self):
        lead = self.pool_lead(self.company, self.no_team)
        response = self.as_user(self.manager).api('POST', f'{URL}/{lead.id}/calls', json={
            'outcome_id': self.env.ref('liwan_crm.outcome_sold').id, 'package_id': self.package.id, 'final_price': 1000,
        })
        self.assertKeepsCompany(response, lead, self.company)
        self.assertEqual(self.env['crm.phonecall'].search([('opportunity_id', '=', lead.id)]).company_id, self.company)

    def test_a_customer_the_caller_may_not_see_stays_refused(self):
        self.set_sharing('branch')
        for user, company, hidden_in in (
            (self.manager, self.company, self.branch), (self.branch_manager, self.branch, self.company),
            (self.branch_manager, self.branch, self.other_company),
        ):
            hidden = self.customer(hidden_in)
            lead = self.pool_lead(company, self.no_team)
            self.as_user(user)
            for action, body in (('customer', {}), ('won', {'package_id': self.package.id, 'final_price': 1000})):
                response = self.api('POST', f'{URL}/{lead.id}/{action}', json={**body, 'customer_id': hidden.id})
                self.assertEqual((response.status_code, response.json()['code']), (404, 'not_found'), response.text)
            self.env.invalidate_all()
            self.assertEqual((lead.company_id, lead.won_status, bool(lead.partner_id)), (company, 'pending', False))

    def test_a_branch_customer_is_refused_on_a_root_lead_and_moves_nothing(self):
        # A manager of the root and of its branch sees the branch's customers while working in the root.
        self.set_sharing('branch')
        self.company.liwan_branch_access_mode = 'delegated'
        self.env['res.lang']._activate_lang('ar_001')
        both = self._user('crm_both_manager', 'CRM Manager Of Both', 'liwan_crm.role_crm_manager')
        both.write({'company_ids': [(4, self.branch.id)], 'lang': 'ar_001'})
        self.env['liwan.access.assignment'].create({
            'user_id': both.id, 'role_id': self.env.ref('liwan_crm.role_crm_manager').id, 'company_id': self.branch.id,
        })
        of_branch = self.customer(self.branch)
        self.as_user(both)
        for action, body in (('customer', {}), ('won', {'package_id': self.package.id, 'final_price': 1000})):
            with self.subTest(action=action):
                lead = self.pool_lead(self.company, self.no_team)
                response = self.api('POST', f'{URL}/{lead.id}/{action}', json={**body, 'customer_id': of_branch.id})
                self.env.invalidate_all()
                self.assertEqual((lead.company_id, lead.won_status, bool(lead.partner_id)), (self.company, 'pending', False))
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.json(), {
                    'code': 'invalid', 'field': 'customer_id', 'message': 'العميل تابع لفرع آخر ولا يمكن ربطه بهذه الفرصة.',
                })

    def test_a_lead_takes_a_customer_that_is_shared_its_own_or_of_a_company_above(self):
        shared = self.customer(self.company)
        self.set_sharing('branch')
        of_root, of_branch, of_other = (self.customer(company) for company in (self.company, self.branch, self.other_company))
        root_lead, branch_lead = (self.pool_lead(company, self.no_team) for company in (self.company, self.branch))
        for lead, customers in ((root_lead, shared | of_root), (branch_lead, shared | of_root | of_branch)):
            for customer in customers:
                lead._liwan_check_customer_company(customer)
        for lead, customers in ((root_lead, of_branch | of_other), (branch_lead, of_other)):
            for customer in customers:
                with self.assertRaises(ApiError) as caught:
                    lead._liwan_check_customer_company(customer)
                self.assertEqual((caught.exception.status, caught.exception.field), (422, 'customer_id'))
