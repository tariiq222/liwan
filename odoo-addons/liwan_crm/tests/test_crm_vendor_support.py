# Part of Odoo. See LICENSE file for full copyright and licensing details.
from base64 import b64encode
from datetime import datetime
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessDenied
from odoo.tests import new_test_user, tagged

from .common import LiwanCrmCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_crm.models.access_service import (
    MANAGER_PRODUCT_PERMISSIONS,
    PERMISSIONS,
)
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

URL = '/api/v1/crm/opportunities'
SETTINGS = '/api/v1/crm/settings'
SUPPORT_CODE = 'support_cannot_decide'
NOW = datetime(2026, 10, 28, 9, 0, 0)


class CrmSupportCase(LiwanCrmCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.set_support_access(True)
        cls.support = new_test_user(
            cls.env, login='crm_support_live', password='crm_support_live_pass_123', name='CRM Agent Support',
            groups='liwan_core.group_vendor_support', company_id=cls.company.id,
            company_ids=[Command.set(cls.company.ids)],
        )

    @classmethod
    def set_support_access(cls, enabled):
        cls.env['liwan.entitlement.service']._liwan_profile().with_context(
            **{OPERATOR_CONTEXT: True},
        ).write({'support_access_enabled': enabled})

    def call_as(self, user, method, path, body=None):
        return self.as_user(user).api(method, path, body)


@tagged('post_install', '-at_install', 'liwan')
class TestCrmVendorSupport(CrmSupportCase):
    """Vendor support administers CRM while the tenant keeps support access on, and is never one of its agents."""

    def test_the_role_holds_exactly_what_the_manager_holds(self):
        service = self.env['liwan.access.service']
        keys = set(PERMISSIONS | MANAGER_PRODUCT_PERMISSIONS)
        grants = service._liwan_builtin_role_grants()
        self.assertEqual(grants['liwan_crm.role_crm_manager'], keys)
        self.assertLessEqual(keys, service._liwan_capability_keys(self.support))
        owned = {key for key, item in service._liwan_capability_map().items() if item['owner'] == 'liwan_crm'}
        self.assertEqual(service._liwan_capability_keys(self.support) & owned, set(PERMISSIONS))
        self.assertNotIn('products.settings.manage', service._liwan_capability_keys(self.support))

    def test_the_group_implies_exactly_the_matching_capability_groups(self):
        keys = sorted(PERMISSIONS | MANAGER_PRODUCT_PERMISSIONS)
        implied = self.env.ref('liwan_core.group_vendor_support').implied_ids.get_external_id().values()
        self.assertEqual(
            {xmlid for xmlid in implied if xmlid.startswith(('liwan_crm.', 'liwan_products.'))},
            set(self.env['liwan.access.permission'].search([('key', 'in', keys)]).mapped('group_xmlid')),
        )
        self.assertFalse(self.support.has_group('sales_team.group_sale_manager'))

    def test_support_changes_the_settings_and_corrects_an_opportunity(self):
        saved = self.call_as(self.support, 'PATCH', SETTINGS, {'revision': 0, 'values': {'followup_attempts': 4}})
        self.assertEqual((saved.status_code, saved.json()['values']['followup_attempts']), (200, 4), saved.text)
        lead = self.make_lead(self.agent)
        corrected = self.api('PATCH', f'{URL}/{lead.id}', {'contact_name': 'Corrected'})
        self.assertEqual((corrected.status_code, corrected.json()['contact_name']), (200, 'Corrected'), corrected.text)
        self.assertEqual(lead.user_id, self.agent)

    def test_support_is_no_eligible_agent(self):
        distribution = self.env['liwan.crm.distribution']
        self.assertTrue(self.env['liwan.access.service']._liwan_has_capability(self.support, 'crm.leads.work', company=self.company))
        for pool in ([], [self.agent.id, self.support.id]):
            self.set_settings(distribution_user_ids=[Command.set(pool)])
            agents = distribution._liwan_eligible_agents(self.company)
            self.assertIn(self.agent, agents)
            self.assertNotIn(self.support, agents)
        self.set_settings(distribution_user_ids=[Command.clear()])
        offered = self.call_as(self.manager, 'GET', '/api/v1/crm/agents?q=CRM Agent').json()
        self.assertEqual({item['id'] for item in offered}, {self.agent.id, self.agent2.id})

    def test_naming_support_as_the_agent_is_refused(self):
        lead = self.make_lead(self.agent)
        for user in (self.manager, self.support):
            with self.subTest(user=user.login):
                created = self.call_as(user, 'POST', URL, {
                    'contact_name': 'Named', 'phone': '0501234567', 'user_id': self.support.id,
                })
                self.assertEqual((created.status_code, created.json()['field']), (422, 'user_id'), created.text)
                assigned = self.api('POST', f'{URL}/{lead.id}/assign', {'user_id': self.support.id})
                self.assertEqual((assigned.status_code, assigned.json()['field']), (422, 'user_id'), assigned.text)
        self.assertEqual(lead.user_id, self.agent)

    def test_support_named_by_text_is_refused_like_its_id(self):
        lead = self.make_lead(self.agent)
        self.set_settings(distribution_mode='on_import')
        intake = {'name': 'Site', 'source_id': self.env['utm.source'].search([], limit=1).id}
        batch = {
            'file_name': 'leads.csv', 'content_base64': b64encode(b'Name,Phone\nSara,0501234567').decode(),
            'mapping': {'name': 'Name', 'phone': 'Phone'}, 'source_id': intake['source_id'],
        }
        settings = self.call_as(self.manager, 'GET', SETTINGS).json()
        for named in (self.support.id, str(self.support.id), [str(self.support.id)]):
            pool = named if isinstance(named, list) else [named]
            for method, path, body, field in (
                ('POST', URL, {'contact_name': 'Named', 'phone': '0501234567', 'user_id': named}, 'user_id'),
                ('POST', f'{URL}/{lead.id}/assign', {'user_id': named}, 'user_id'),
                ('POST', '/api/v1/crm/intakes', {**intake, 'user_id': named}, 'user_id'),
                ('POST', '/api/v1/crm/imports/preview', {**batch, 'user_id': named}, 'user_id'),
                ('PATCH', SETTINGS, {
                    'revision': settings['revision'], 'values': {'distribution_user_ids': pool},
                }, 'distribution_user_ids'),
            ):
                with self.subTest(named=named, method=method, path=path):
                    refused = self.api(method, path, body)
                    self.assertEqual((refused.status_code, refused.json().get('field')), (422, field), refused.text)
        self.assertEqual(lead.user_id, self.agent)
        self.assertFalse(self.env['crm.lead.intake'].search([('user_id', '=', self.support.id)]))

    def test_what_support_creates_goes_to_the_distribution(self):
        self.set_settings(distribution_mode='round_robin', distribution_user_ids=[Command.set(self.agent.ids)])
        created = self.call_as(self.support, 'POST', URL, {'contact_name': 'Round robin', 'phone': '0501234567'})
        self.assertEqual((created.status_code, created.json()['user']['id']), (200, self.agent.id), created.text)
        lead = self.env['crm.lead'].browse(created.json()['id'])
        self.assertEqual(len(self.bell_rows(self.agent, lead, 'crm.assigned')), 1)
        for mode, phone in (('manual', '0501234568'), ('on_import', '0501234569')):
            self.set_settings(distribution_mode=mode)
            waiting = self.api('POST', URL, {'contact_name': mode, 'phone': phone})
            self.assertEqual((waiting.status_code, waiting.json()['user']), (200, None), waiting.text)

    def test_an_agent_still_owns_what_they_create(self):
        self.set_settings(distribution_mode='round_robin', distribution_user_ids=[Command.set(self.agent2.ids)])
        created = self.call_as(self.agent, 'POST', URL, {'contact_name': 'Own', 'phone': '0501234567'})
        self.assertEqual((created.status_code, created.json()['user']['id']), (200, self.agent.id), created.text)

    def test_the_needs_manager_bell_never_reaches_support(self):
        lead = self.make_lead(self.agent)
        lead._liwan_notify_managers()
        self.assertTrue(self.bell_rows(self.manager, lead, 'crm.needs_manager'))
        self.assertFalse(self.bell_rows(self.support, lead, 'crm.needs_manager'))

    def test_a_due_follow_up_left_with_support_goes_back_to_the_distribution(self):
        self.set_settings(distribution_mode='round_robin', distribution_user_ids=[Command.set(self.agent.ids)])
        lead = self.make_lead(self.support, liwan_next_call_at=NOW)
        self.env['liwan.crm.followup']._liwan_release_due_follow_ups(self.company, NOW)
        self.assertEqual(lead.user_id, self.agent)

    def test_a_follow_up_whose_release_failed_rings_no_support(self):
        left, own = self.make_lead(self.support, liwan_next_call_at=NOW), self.make_lead(self.agent, liwan_next_call_at=NOW)
        with (
            patch.object(type(left), '_liwan_release_agent', side_effect=ValueError('release failed')),
            self.assertLogs('odoo.addons.liwan_crm.models.followup', 'ERROR'),
        ):
            self.env['liwan.crm.followup']._liwan_cron_tick(NOW)
        self.assertEqual(left.user_id, self.support)
        self.assertFalse(self.bell_rows(self.support, left, 'crm.followup_due'))
        self.assertTrue(self.bell_rows(self.agent, own, 'crm.followup_due'))

    def test_a_call_logged_by_support_counts_no_attempt(self):
        body = {'outcome_id': self.env.ref('liwan_crm.outcome_no_answer').id, 'note': 'Tried the number'}
        for lead in (self.make_lead(self.agent, liwan_next_call_at=NOW), self.make_lead()):
            due = lead.liwan_next_call_at
            logged = self.call_as(self.support, 'POST', f'{URL}/{lead.id}/calls', body)
            self.assertEqual(logged.status_code, 200, logged.text)
            call = self.env['crm.phonecall'].search([('opportunity_id', '=', lead.id)])
            self.assertEqual((call.user_id, call.description), (self.support, 'Tried the number'))
            self.assertEqual((lead.liwan_attempt_count, lead.liwan_next_call_at), (0, due))
        lead = self.make_lead(self.agent)
        self.assertEqual(self.call_as(self.agent, 'POST', f'{URL}/{lead.id}/calls', body).status_code, 200)
        self.assertEqual(lead.liwan_attempt_count, 1)

    def test_support_is_refused_in_the_distribution_pool(self):
        for user in (self.manager, self.support):
            with self.subTest(user=user.login):
                refused = self.call_as(user, 'PATCH', SETTINGS, {
                    'revision': 0, 'values': {'distribution_user_ids': [self.agent.id, self.support.id]},
                })
                self.assertEqual(
                    (refused.status_code, refused.json()['field'], refused.json()['details']),
                    (422, 'distribution_user_ids', {'reason': 'crm_agent_not_eligible'}), refused.text,
                )
        self.assertFalse(self.env['liwan.crm.settings'].with_company(self.company)._liwan_current())

    def test_support_follows_no_opportunity(self):
        for user, phone, follows in ((self.support, '0501234567', False), (self.agent, '0501234568', True)):
            with self.subTest(user=user.login):
                created = self.call_as(user, 'POST', URL, {'contact_name': 'Followed', 'phone': phone})
                self.assertEqual(created.status_code, 200, created.text)
                lead = self.env['crm.lead'].browse(created.json()['id'])
                self.assertEqual(user.partner_id in lead.message_partner_ids, follows)

    def test_support_follows_no_customer_it_creates_and_no_opportunity_it_edits(self):
        lead = self.make_lead(self.agent, phone='+966501234567')
        self.as_user(self.support)
        for method, path, body in (
            ('PATCH', '', {'contact_name': 'Corrected', 'stage_id': self.env['crm.stage'].search([('is_won', '=', False)], limit=1).id}),
            ('POST', '/assign', {'user_id': self.agent2.id}),
            ('POST', '/calls', {'outcome_id': self.env.ref('liwan_crm.outcome_no_answer').id}),
            ('POST', '/customer', {'create_new': True}),
        ):
            with self.subTest(path=path or method):
                answered = self.api(method, f'{URL}/{lead.id}{path}', body)
                self.assertEqual(answered.status_code, 200, answered.text)
                self.assertNotIn(self.support.partner_id, lead.message_partner_ids)
        self.assertTrue(lead.partner_id)
        self.assertNotIn(self.support.partner_id, lead.partner_id.message_partner_ids)
        self.assertNotIn(self.support.partner_id, lead.phonecall_ids.message_partner_ids)
        own = self.make_lead(self.agent, phone='+966501234568')
        self.assertEqual(self.call_as(self.manager, 'POST', f'{URL}/{own.id}/customer', {'create_new': True}).status_code, 200)
        self.assertIn(self.manager.partner_id, own.partner_id.message_partner_ids)

    def test_without_support_access_the_login_is_refused(self):
        self.set_support_access(False)
        with self.assertRaises(AccessDenied):
            self.as_user(self.support)

    def test_every_approval_field_is_a_field(self):
        model = self.env['liwan.crm.settings']
        self.assertTrue(model._liwan_approval_fields)
        self.assertLessEqual(model._liwan_approval_fields, set(model._fields))


@tagged('post_install', '-at_install', 'liwan')
class TestSupportDecidesNoCrmPrice(CrmSupportCase):
    """Vendor support holds ``crm.discount.approve``, and the tenant alone sells outside its own price policy."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.package = cls.make_package(1000)

    def won(self, user, lead, final_price):
        return self.call_as(user, 'POST', f'{URL}/{lead.id}/won', {'package_id': self.package.id, 'final_price': final_price})

    def refuse(self, lead, final_price):
        refused = self.won(self.support, lead, final_price)
        self.assertEqual((refused.status_code, refused.json()['code']), (403, SUPPORT_CODE), refused.text)
        with self.assertRaises(LiwanAccessRule) as caught:
            lead.with_user(self.support).sudo()._liwan_mark_won(self.package, final_price, None, self.support)
        self.assertEqual((caught.exception.status, caught.exception.code), (403, SUPPORT_CODE))
        self.assertEqual((lead.won_status, lead.liwan_final_price, lead.partner_id.ids), ('pending', 0, []))

    def test_a_discount_above_the_maximum_is_the_customers(self):
        self.set_settings(discount_allowed=True, discount_max_percent=10)
        lead = self.make_lead(self.agent)
        self.refuse(lead, 850)
        sold = self.won(self.manager, lead, 850)
        self.assertEqual((sold.status_code, sold.json()['discount_percent']), (200, 15), sold.text)

    def test_a_price_above_the_list_is_the_customers_under_the_managers_policy(self):
        self.set_settings(price_above_list='managers')
        lead = self.make_lead(self.agent)
        self.refuse(lead, 1200)
        sold = self.won(self.manager, lead, 1200)
        self.assertEqual((sold.status_code, sold.json()['final_price']), (200, 1200), sold.text)

    def test_a_forbidden_price_answers_support_like_everyone(self):
        self.set_settings(price_above_list='forbid')
        lead = self.make_lead(self.agent)
        for user in (self.manager, self.support):
            refused = self.won(user, lead, 1200)
            self.assertEqual(
                (refused.status_code, refused.json()['details']), (422, {'reason': 'crm_price_above_list_forbid'}), refused.text,
            )

    def test_a_sale_inside_the_policy_is_open_to_support(self):
        self.set_settings(discount_allowed=True, discount_max_percent=10)
        sold = self.won(self.support, self.make_lead(self.agent), 900)
        self.assertEqual((sold.status_code, sold.json()['discount_percent']), (200, 10), sold.text)
