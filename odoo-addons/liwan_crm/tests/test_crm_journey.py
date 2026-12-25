# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The journey of an opportunity as the API reads it: the customer filter, the stage and agent history, the won date."""
from odoo.tests import tagged

from .common import LiwanCrmCase
from odoo.addons.liwan_api.serializers.common import iso

URL = '/api/v1/crm/opportunities'


@tagged('post_install', '-at_install', 'liwan')
class TestCrmJourney(LiwanCrmCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.service = cls.env['liwan.customers.service']
        cls.stages = cls.env['crm.stage'].search([('is_won', '=', False)], limit=2)

    def _store_tracking(self):
        """Tracked changes become messages before the commit, which a test never reaches."""
        self.env.flush_all()
        self.env.cr.precommit.run()

    def _write(self, lead, values, actor):
        lead.with_user(actor).sudo().with_context(mail_auto_subscribe_no_notify=True).write(values)
        self._store_tracking()

    def _listed(self, user, query):
        response = self.as_user(user).api('GET', f'{URL}?{query}')
        self.assertEqual(response.status_code, 200, response.text)
        return [item['id'] for item in response.json()['items']]

    def _won_at(self, lead):
        response = self.as_manager().api('GET', f'{URL}/{lead.id}')
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['won_at']

    def _link(self, lead, **body):
        response = self.as_manager().api('POST', f'{URL}/{lead.id}/customer', json=body)
        self.assertEqual(response.status_code, 200, response.text)
        return self.env['res.partner'].browse(response.json()['customer']['id'])

    def test_a_customer_made_from_a_lead_takes_its_agent_as_owner(self):
        lead = self.make_lead(self.agent, contact_name='New person', phone='+966501234567')
        self.assertEqual(self._link(lead).user_id, self.agent)
        unassigned = self.make_lead(None, contact_name='Nobody', phone='+966500000111')
        self.assertFalse(self._link(unassigned).user_id)

    def test_an_existing_customer_keeps_its_owner(self):
        customer = self.service._liwan_create({'name': 'Known', 'phone': '+966501234567', 'owner_id': self.agent2.id})
        lead = self.make_lead(self.agent, contact_name='Returning', phone='+966501234567')
        self.assertEqual(self._link(lead, customer_id=customer.id).user_id, self.agent2)

    def test_an_agent_who_cannot_own_a_customer_does_not_block_the_link(self):
        lead = self.make_lead(self.agent2, contact_name='Left behind', phone='+966500000222')
        self.agent2.active = False
        self.assertFalse(self._link(lead).user_id)

    def test_the_list_filters_by_the_linked_customer(self):
        customer = self.service._liwan_create({'name': 'Known', 'phone': '+966501234567'})
        linked = self.make_lead(self.agent, contact_name='Linked', partner_id=customer.id)
        self.make_lead(self.agent, contact_name='Unlinked')
        self.assertEqual(self._listed(self.manager, f'customer_id={customer.id}'), [linked.id])
        self.assertEqual(self._listed(self.manager, 'customer_id=999999999'), [])
        response = self.as_manager().api('GET', f'{URL}?customer_id=x')
        self.assertEqual((response.status_code, response.json()['field']), (422, 'customer_id'))

    def test_the_filter_reveals_no_link_the_rows_hide(self):
        hidden = self.service._liwan_create({'name': 'Hidden', 'phone': '+966500000777'})
        self.make_lead(self.agent, contact_name='Linked elsewhere', partner_id=hidden.id)
        customer = self.service._liwan_create({'name': 'Known', 'phone': '+966501234567'})
        # Another branch's customer: shared when the lead was linked, moved afterwards.
        self.env['liwan.customers.settings']._liwan_current().sharing = 'branch'
        hidden.company_id = self.other_company
        self.assertEqual(self._listed(self.manager, f'customer_id={hidden.id}'), [])

        lead = self.make_lead(self.agent, contact_name='Linked', partner_id=customer.id)
        reader = self.custom_user('crm_journey_reader', ['crm.leads.read'])
        self.set_visibility('all')
        self.assertIn(lead.id, self._listed(reader, 'status=all'))
        self.assertEqual(self._listed(reader, f'customer_id={customer.id}'), [])

    def test_the_history_lists_stage_and_agent_changes_newest_first(self):
        first, second = self.stages
        lead = self.make_lead(self.agent, contact_name='Journey', stage_id=first.id)
        self._store_tracking()
        self._write(lead, {'stage_id': second.id}, self.agent)
        self._write(lead, {'user_id': self.agent2.id}, self.manager)
        response = self.as_manager().api('GET', f'{URL}/{lead.id}/history')
        self.assertEqual(response.status_code, 200, response.text)
        page = response.json()
        self.assertEqual(page['total'], 2)
        self.assertEqual(
            [item['author']['id'] for item in page['items']],
            [self.manager.partner_id.id, self.agent.partner_id.id],
        )
        self.assertTrue(all(item['at'] for item in page['items']))
        self.assertEqual(
            [[(change['field'], change['old_id'], change['new_id']) for change in item['changes']] for item in page['items']],
            [[('user_id', self.agent.id, self.agent2.id)], [('stage_id', first.id, second.id)]],
        )
        rest = self.as_manager().api('GET', f'{URL}/{lead.id}/history?limit=1&offset=1').json()
        self.assertEqual((rest['total'], rest['items']), (2, page['items'][1:]))

    def test_the_history_is_refused_like_the_opportunity(self):
        self.set_visibility('own')
        theirs = self.make_lead(self.agent2, contact_name='Theirs')
        foreign = self.make_lead(None, company=self.other_company, contact_name='Foreign')
        for user, lead, status in (
            (self.outsider, theirs, 403), (self.agent, theirs, 404), (self.manager, foreign, 404),
        ):
            for path in (f'{URL}/{lead.id}', f'{URL}/{lead.id}/history'):
                self.assertEqual(self.as_user(user).api('GET', path).status_code, status, (user.login, path))

    def test_won_at_is_served_only_while_the_opportunity_is_won(self):
        lead = self.make_lead(self.agent, contact_name='Winner')
        self.assertIsNone(self._won_at(lead))
        lead.action_set_won()
        self.assertEqual(self._won_at(lead), iso(lead.date_closed))
        self.assertTrue(lead.date_closed)
        lead.write({'stage_id': self.stages[0].id})
        self.assertIsNone(self._won_at(lead))
        lead.action_set_lost()
        self.assertTrue(lead.date_closed)
        self.assertIsNone(self._won_at(lead))
