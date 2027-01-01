# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Explicit, secret-only sales requests; normal intakes keep their policies."""
import base64
import os
from datetime import timedelta
from unittest.mock import MagicMock, patch
from uuid import uuid4

from psycopg2.errors import CheckViolation

from odoo import SUPERUSER_ID, api, fields
from odoo.exceptions import AccessError, ConcurrencyError
from odoo.sql_db import db_connect
from odoo.tests import tagged

from . import test_crm_lead_intake as intake_tests
from .common import LiwanCrmCase
from odoo.addons.liwan_core.models import secret_box


@tagged('post_install', '-at_install', 'liwan')
class TestCrmSalesRequest(LiwanCrmCase):
    make_intake = intake_tests.TestCrmLeadIntake.make_intake
    make_key = intake_tests.TestCrmLeadIntake.make_key
    make_site = intake_tests.TestCrmLeadIntake.make_site
    call = intake_tests.TestCrmLeadIntake.call

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.source = cls.env.ref('liwan_crm.source_website')
        cls.set_settings(distribution_mode='manual')
        secret = base64.urlsafe_b64encode(os.urandom(32)).decode()
        key_patch = patch.dict(os.environ, {secret_box.KEYS_ENV: f'k1:{secret}', secret_box.KEY_ID_ENV: 'k1'})
        key_patch.start()
        cls.addClassCleanup(key_patch.stop)

    def setUp(self):
        super().setUp()
        self.env.registry.clear_cache('routing')
        self.startPatcher(patch.object(type(self.env['ir.cron']), '_commit_progress', MagicMock(return_value=float('inf'))))
        self.server = self.make_intake(name='Sales')
        self.key, self.secret = self.make_key(self.server)
        self.identity = {'name': 'Visitor', 'company': 'Registered company', 'email': 'visitor@example.com', 'phone': '+966501234567'}
        self.quote = {'id': str(uuid4()), 'company': 'Requested company', 'activity': 'Retail', 'contact': 'registered'}

    def enable(self):
        self.server.write({'allow_sales_requests': True})

    def submit(self, quote=None):
        return self.call(self.secret, {**self.identity, 'sales_request': quote or self.quote})

    def requests(self):
        return self.env['liwan.crm.sales.request'].search([('company_id', '=', self.company.id)])

    def test_quote_is_refused_without_explicit_server_intake_opt_in(self):
        response = self.submit()
        self.assertEqual(response.status_code, 404, response.text)

    def test_only_server_intakes_can_enable_sales_requests(self):
        with self.assertRaises(CheckViolation), self.env.cr.savepoint():
            self.make_intake(mode='web_form', allow_sales_requests=True)

    def test_registration_remains_normal_and_quote_marks_same_open_lead_hot(self):
        self.enable()
        response = self.call(self.secret, self.identity)
        self.assertEqual(response.status_code, 202, response.text)
        lead = self.env['crm.lead'].browse(response.json()['lead_id'])
        self.assertFalse(lead.liwan_sales_hot)
        response = self.submit()
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.json(), {'status': 'received', 'lead_id': lead.id})
        self.assertEqual(lead.priority, '3')
        self.assertTrue(lead.liwan_sales_hot)
        self.assertLessEqual(lead.liwan_next_call_at, fields.Datetime.now())
        self.assertEqual(lead.phone, self.identity['phone'])
        self.assertEqual(lead.partner_name, self.identity['company'])
        self.assertEqual(lead.source_id, self.source)
        self.assertEqual(self.requests().request_company, self.quote['company'])

    def test_quote_keeps_approved_identity_and_explicit_alternate_contact_separate(self):
        self.enable()
        lead = self.make_lead(self.agent, phone=self.identity['phone'], email_from=self.identity['email'], contact_name='Approved name')
        response = self.submit({**self.quote, 'contact': 'alternate', 'contact_name': 'Other Person', 'contact_mobile': '+966551234567'})
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(lead.contact_name, 'Approved name')
        self.assertEqual(lead.phone, self.identity['phone'])
        row = self.requests()
        self.assertEqual((row.registration_name, row.contact_name, row.contact_mobile), ('Visitor', 'Other Person', '+966551234567'))
        detail = self.as_agent().url_open(f'/api/v1/crm/opportunities/{lead.id}').json()
        self.assertTrue(detail['sales_hot'])
        self.assertEqual(detail['sales_requests'][0]['contact_mobile'], '+966551234567')

    def test_invalid_or_unconsented_alternate_fields_are_refused(self):
        self.enable()
        for changes in ({'contact': 'alternate'}, {'contact_mobile': '+966551234567'}, {'contact': 'alternate', 'contact_name': 'Other', 'contact_mobile': 'bad'}, {'activity': ''}, {'extra': True}):
            response = self.submit({**self.quote, **changes})
            self.assertEqual(response.status_code, 422, response.text)
        self.assertFalse(self.requests())

    def test_retries_do_not_duplicate_request_schedule_or_alert(self):
        self.enable()
        lead = self.make_lead(self.agent, phone=self.identity['phone'], email_from=self.identity['email'])
        due = fields.Datetime.now() - timedelta(hours=3)
        lead.liwan_next_call_at = due
        for _ in range(2):
            response = self.submit()
            self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(len(self.requests()), 1)
        self.assertEqual(lead.liwan_next_call_at, due)
        self.env['crm.lead']._liwan_cron_distribute()
        self.env['crm.lead']._liwan_cron_distribute()
        self.assertEqual(len(self.bell_rows(self.agent, lead, 'crm.sales_request')), 1)
        self.env['liwan.crm.followup']._liwan_ring_due_follow_ups(self.company, fields.Datetime.now())
        self.assertFalse(self.bell_rows(self.agent, lead, 'crm.followup_due'))

    def test_uuid_replay_with_changed_identity_is_refused_without_relinking(self):
        self.enable()
        self.assertEqual(self.submit().status_code, 202)
        self.identity['phone'] = '+966551234567'
        response = self.submit()
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(len(self.requests()), 1)

    def test_conflicting_registration_or_quote_goes_to_review_without_touching_leads(self):
        self.enable()
        email_lead = self.make_lead(self.agent, email_from=self.identity['email'], phone='+966551234567')
        phone_lead = self.make_lead(self.agent2, email_from='other@example.com', phone=self.identity['phone'])
        for body in (self.identity, {**self.identity, 'sales_request': self.quote}):
            response = self.call(self.secret, body)
            self.assertEqual(response.status_code, 202, response.text)
            self.assertEqual(response.json(), {'status': 'review'})
        self.assertEqual(len(self.requests()), 2)
        self.assertFalse(self.requests().mapped('lead_id'))
        self.assertFalse((email_lead | phone_lead).filtered('liwan_sales_hot'))
        self.assertEqual(email_lead.phone, '+966551234567')
        self.assertFalse(self.requests().with_user(self.agent).search([]))
        self.assertEqual(len(self.requests().with_user(self.manager).search([])), 2)

    def test_same_lead_matching_email_and_phone_is_not_a_conflict(self):
        self.enable()
        lead = self.make_lead(self.agent, phone=self.identity['phone'], email_from=self.identity['email'])
        self.assertEqual(self.submit().json()['lead_id'], lead.id)
        self.assertEqual(self.requests().state, 'linked')

    def test_closed_opportunity_stays_closed_and_returning_visitor_gets_normal_new_opportunity(self):
        self.enable()
        closed = self.make_lead(self.agent, phone=self.identity['phone'], email_from=self.identity['email'], active=False, probability=0)
        response = self.submit()
        self.assertEqual(response.status_code, 202, response.text)
        self.assertNotEqual(response.json()['lead_id'], closed.id)
        self.assertFalse(closed.active)

    def test_followup_clears_hot_keeps_history_and_replay_does_not_reheat(self):
        self.enable()
        response = self.submit()
        lead = self.env['crm.lead'].browse(response.json()['lead_id'])
        outcome = self.env['liwan.crm.call.outcome'].search([('effect', '=', 'follow_up')], limit=1)
        self.env['liwan.crm.followup']._liwan_record_call(lead, outcome)
        self.assertFalse(lead.liwan_sales_hot)
        self.assertEqual(lead.priority, '0')
        self.assertEqual(self.submit().json()['lead_id'], lead.id)
        self.assertFalse(lead.liwan_sales_hot)
        self.assertEqual(len(self.requests()), 1)
        self.quote['id'] = str(uuid4())
        self.assertEqual(self.submit().status_code, 202)
        self.assertTrue(lead.liwan_sales_hot)
        lead.action_set_lost()
        self.assertFalse(lead.liwan_sales_hot)

    def test_company_isolation_and_machine_cannot_edit_sales_history(self):
        self.enable()
        foreign = self.make_lead(company=self.other_company, phone=self.identity['phone'], email_from=self.identity['email'])
        response = self.submit()
        self.assertEqual(response.status_code, 202, response.text)
        self.assertNotEqual(response.json()['lead_id'], foreign.id)
        self.assertFalse(foreign.liwan_sales_hot)
        with self.assertRaises(AccessError):
            self.requests().with_user(self.env.ref('liwan_integrations_sa.user_integration_key')).write({'registration_name': 'Spoof'})

    def test_review_queue_is_company_scoped_manager_only_and_acknowledges_without_linking(self):
        self.enable()
        self.make_lead(self.agent, email_from=self.identity['email'], phone='+966551234567')
        self.make_lead(self.agent2, email_from='other@example.com', phone=self.identity['phone'])
        self.assertEqual(self.submit().json(), {'status': 'review'})
        row = self.requests()
        self.assertEqual(self.as_agent().url_open('/api/v1/crm/sales-requests').status_code, 403)
        response = self.as_manager().url_open('/api/v1/crm/sales-requests')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['total'], 1)
        self.assertEqual(response.json()['items'][0]['registration_phone'], self.identity['phone'])
        self.assertEqual(self.as_agent().url_open(f'/api/v1/crm/sales-requests/{row.id}/review', json={}, method='POST').status_code, 403)
        response = self.as_manager().url_open(f'/api/v1/crm/sales-requests/{row.id}/review', json={}, method='POST')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(row.state, 'reviewed')
        self.assertFalse(row.lead_id)

    def test_hot_first_order_respects_filters_and_list_omits_contact_history(self):
        self.enable()
        hot = self.env['crm.lead'].browse(self.submit().json()['lead_id'])
        normal = self.make_lead(self.agent, phone='+966551234567')
        response = self.as_manager().url_open('/api/v1/crm/opportunities')
        items = response.json()['items']
        self.assertEqual(items[0]['id'], hot.id)
        self.assertEqual(items[0]['sales_requests'], [])
        response = self.url_open('/api/v1/crm/opportunities', params={'user_id': self.agent.id})
        self.assertIn(normal.id, [row['id'] for row in response.json()['items']])
        self.assertNotIn(hot.id, [row['id'] for row in response.json()['items']])

    def test_sales_snapshot_participates_in_customer_privacy_export_and_erase(self):
        self.enable()
        customer = self.env['res.partner'].create({'name': 'Customer', 'phone': self.identity['phone'], 'email': self.identity['email'], 'liwan_party': True})
        lead = self.make_lead(self.agent, partner_id=customer.id, phone=self.identity['phone'], email_from=self.identity['email'])
        self.assertEqual(self.submit().status_code, 202)
        service = self.env['liwan.customers.privacy.hooks']
        exported = {row['key']: row for row in service._liwan_subject_export(customer)}
        self.assertEqual(len(exported['crm_sales_requests']['rows']), 1)
        self.assertEqual(service._liwan_subject_erase(customer)['crm_sales_requests'], 1)
        self.assertFalse(lead.liwan_sales_request_ids)

    def test_pending_alerts_without_recipients_do_not_starve_later_requests(self):
        rows = self.env['liwan.crm.sales.request']
        rows.create([{'company_id': self.other_company.id, 'request_id': str(uuid4()), 'kind': 'registration',
                      'registration_name': 'Unassigned'} for _ in range(100)])
        self.enable()
        lead = self.make_lead(self.agent, phone=self.identity['phone'], email_from=self.identity['email'])
        self.assertEqual(self.submit().status_code, 202)
        rows._liwan_deliver_pending()
        rows._liwan_deliver_pending()
        self.assertEqual(len(self.bell_rows(self.agent, lead, 'crm.sales_request')), 1)

    def test_new_hot_lead_gets_one_sales_alert_and_keeps_due_time_after_assignment(self):
        self.enable()
        self.server.user_id = self.agent
        lead = self.env['crm.lead'].browse(self.submit().json()['lead_id'])
        due = lead.liwan_next_call_at
        self.env['crm.lead']._liwan_cron_distribute()
        self.assertEqual(lead.user_id, self.agent)
        self.assertEqual(lead.liwan_next_call_at, due)
        self.assertEqual(len(self.bell_rows(self.agent, lead, 'crm.sales_request')), 1)
        self.assertFalse(self.bell_rows(self.agent, lead, 'crm.assigned'))

    def test_alternate_subject_export_and_erasure_do_not_reveal_or_delete_registration(self):
        self.enable()
        original = self.env['res.partner'].create({'name': 'Original', 'phone': self.identity['phone'], 'email': self.identity['email'], 'liwan_party': True})
        alternate = self.env['res.partner'].create({'name': 'Alternate', 'phone': '+447911123456', 'liwan_party': True})
        self.make_lead(self.agent, partner_id=original.id, phone=self.identity['phone'], email_from=self.identity['email'])
        self.assertEqual(self.submit({**self.quote, 'contact': 'alternate', 'contact_name': 'Alternate Person', 'contact_mobile': '+447911123456'}).status_code, 202)
        service = self.env['liwan.customers.privacy.hooks']
        export = next(row for row in service._liwan_subject_export(alternate) if row['key'] == 'crm_sales_requests')
        values = dict(zip(export['header'], export['rows'][0], strict=True))
        self.assertEqual(values['contact_mobile'], '+447911123456')
        self.assertEqual(values['contact_name'], 'Alternate Person')
        self.assertFalse(values['registration_name'])
        self.assertFalse(values['registration_email'])
        self.assertFalse(values['request_company'])
        original_export = next(row for row in service._liwan_subject_export(original) if row['key'] == 'crm_sales_requests')
        own_values = dict(zip(original_export['header'], original_export['rows'][0], strict=True))
        self.assertFalse(own_values['contact_mobile'])
        self.assertEqual(service._liwan_subject_erase(alternate)['crm_sales_requests'], 1)
        row = self.requests()
        self.assertTrue(row)
        self.assertFalse(row.contact_mobile)
        self.assertFalse(row.contact_name)
        self.assertEqual(row.registration_email, self.identity['email'])
        self.assertEqual(row.request_company, self.quote['company'])

    def test_disabled_intake_and_publishable_key_cannot_receive_hot_requests(self):
        self.enable()
        self.server.active = False
        self.assertEqual(self.submit().status_code, 404)
        _site, value = self.make_site(forms={'default': self.make_intake(mode='web_form')})
        response = self.call(value, {**self.identity, 'sales_request': self.quote}, origin='https://forms.example.com')
        self.assertEqual(response.status_code, 404, response.text)
        self.assertFalse(self.requests())

    def test_only_settings_manager_can_enable_and_read_back_intake_opt_in(self):
        path = f'/api/v1/crm/intakes/{self.server.id}'
        self.assertFalse(self.server.allow_sales_requests)
        response = self.as_agent().url_open(path, json={'revision': 1, 'allow_sales_requests': True}, method='PATCH')
        self.assertEqual(response.status_code, 403)
        response = self.as_manager().url_open(path, json={'revision': 1, 'allow_sales_requests': True}, method='PATCH')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()['allow_sales_requests'])

    def test_request_committed_outside_snapshot_replays_without_duplicate(self):
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'))

        def separate_cursor(readonly=False):
            return db_connect(self.registry.db_name).cursor()

        self.startPatcher(patch.object(self.registry, 'cursor', separate_cursor))
        context = {'allowed_company_ids': self.company.ids, 'mail_create_nolog': True}
        identity = {**self.identity, 'email': f'{uuid4().hex}@example.com',
                    'phone': f'+9665{uuid4().int % 100000000:08d}', 'message': '', 'page_url': '', 'sales_request': self.quote}
        with self.registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, context)
            intake = env['crm.lead.intake'].create({'name': 'Sales race', 'mode': 'server', 'source_id': self.source.id,
                                                   'allow_sales_requests': True, 'company_id': self.company.id})
            intake_id = intake.id
            cr.commit()
        lead_id = None
        try:
            with self.registry.cursor() as first, self.registry.cursor() as stale:
                first_env = api.Environment(first, SUPERUSER_ID, context)
                stale_env = api.Environment(stale, SUPERUSER_ID, context)
                stale_env['liwan.crm.sales.request'].search_count([])
                lead_id = first_env['crm.lead.intake'].browse(intake_id)._liwan_submit(identity)
                first.commit()
                self.assertFalse(stale_env['liwan.crm.sales.request'].search([('request_id', '=', self.quote['id'])]))
                with self.assertRaises(ConcurrencyError):
                    stale_env['crm.lead.intake'].browse(intake_id)._liwan_submit(identity)
                stale.rollback()
                self.assertEqual(stale_env['crm.lead.intake'].browse(intake_id)._liwan_submit(identity), lead_id)
                self.assertEqual(stale_env['liwan.crm.sales.request'].search_count([('intake_id', '=', intake_id)]), 1)
        finally:
            with self.registry.cursor() as cr:
                env = api.Environment(cr, SUPERUSER_ID, context)
                env['crm.lead'].browse(lead_id).unlink()
                env['crm.lead.intake'].browse(intake_id).unlink()
                cr.commit()

    def test_restarting_a_hot_manager_opportunity_keeps_its_immediate_followup(self):
        self.enable()
        lead = self.make_lead(self.agent, phone=self.identity['phone'], email_from=self.identity['email'], liwan_needs_manager=True)
        self.assertEqual(self.submit().status_code, 202)
        due = fields.Datetime.now() - timedelta(hours=1)
        lead.liwan_next_call_at = due
        lead._liwan_restart()
        self.assertTrue(lead.liwan_sales_hot)
        self.assertEqual(lead.liwan_next_call_at, due)
        self.assertFalse(lead.liwan_needs_manager)

    def test_recorded_hot_call_consumes_urgent_due_when_future_followups_are_disabled(self):
        self.enable()
        self.set_settings(followup_attempts=0)
        lead = self.env['crm.lead'].browse(self.submit().json()['lead_id'])
        outcome = self.env['liwan.crm.call.outcome'].search([('effect', '=', 'follow_up')], limit=1)
        self.env['liwan.crm.followup']._liwan_record_call(lead, outcome)
        self.assertFalse(lead.liwan_sales_hot)
        self.assertFalse(lead.liwan_next_call_at)

    def test_unlinked_conflict_privacy_matches_only_the_exact_subject_contact(self):
        self.enable()
        customer = self.env['res.partner'].create({'name': 'Approved customer', 'phone': self.identity['phone'],
                                                   'email': 'approved@example.com', 'liwan_party': True})
        self.make_lead(self.agent, email_from=self.identity['email'], phone='+966551234567')
        self.make_lead(self.agent2, partner_id=customer.id, email_from='approved@example.com', phone=self.identity['phone'])
        self.assertEqual(self.submit().json(), {'status': 'review'})
        service = self.env['liwan.customers.privacy.hooks']
        export = next(row for row in service._liwan_subject_export(customer) if row['key'] == 'crm_sales_requests')
        values = dict(zip(export['header'], export['rows'][0], strict=True))
        self.assertEqual(values['registration_phone'], self.identity['phone'])
        self.assertFalse(values['registration_name'])
        self.assertFalse(values['registration_email'])
        self.assertFalse(values['request_company'])
        self.assertEqual(service._liwan_subject_erase(customer)['crm_sales_requests'], 1)
        row = self.requests()
        self.assertTrue(row)
        self.assertFalse(row.registration_phone)
        self.assertEqual(row.registration_name, self.identity['name'])
        self.assertEqual(row.registration_email, self.identity['email'])
        self.assertEqual(row.request_id, self.quote['id'])

    def test_erased_registration_conflict_drops_its_submission_digest(self):
        self.enable()
        customer = self.env['res.partner'].create({'name': 'Approved customer', 'phone': self.identity['phone'],
                                                   'email': 'approved@example.com', 'liwan_party': True})
        self.make_lead(self.agent, email_from=self.identity['email'], phone='+966551234567')
        self.make_lead(self.agent2, partner_id=customer.id, email_from='approved@example.com', phone=self.identity['phone'])
        self.assertEqual(self.call(self.secret, self.identity).json(), {'status': 'review'})
        row = self.requests()
        digest = row.request_id.removeprefix('registration:')
        self.env['liwan.customers.privacy.hooks']._liwan_subject_erase(customer)
        self.assertFalse(row.registration_phone)
        self.assertNotIn(digest, row.request_id)
        response = self.as_manager().url_open('/api/v1/crm/sales-requests')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['total'], 1)
        self.assertNotIn(digest, response.text)
        response = self.call(self.secret, self.identity)
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.json(), {'status': 'review'})
        self.assertEqual(len(self.requests()), 2)
        self.assertEqual((self.requests() - row).request_id, f'registration:{digest}')

    def test_revoked_queue_access_does_not_keep_warm_records_readable(self):
        self.enable()
        self.make_lead(self.agent, email_from=self.identity['email'], phone='+966551234567')
        self.make_lead(self.agent2, email_from='other@example.com', phone=self.identity['phone'])
        self.assertEqual(self.submit().json(), {'status': 'review'})
        reader = self.custom_user('crm_sales_reviewer', ['crm.leads.read', 'crm.leads.assign'])
        row = self.requests().with_user(reader)
        self.assertEqual(row.read(['registration_phone'])[0]['registration_phone'], self.identity['phone'])
        self.env['liwan.access.service']._liwan_replace_assignments(reader, [])
        with self.assertRaises(AccessError):
            row.read(['registration_phone'])

    def conflicting_contacts(self):
        self.enable()
        email_owner = self.make_lead(self.agent, contact_name='Email owner', email_from=self.identity['email'], phone='+966551234567')
        phone_owner = self.make_lead(self.agent2, contact_name='Phone owner', email_from='other@example.com', phone=self.identity['phone'])
        return email_owner, phone_owner

    def review_conflict(self, row):
        response = self.as_manager().url_open(f'/api/v1/crm/sales-requests/{row.id}/review', json={}, method='POST')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(row.state, 'reviewed')

    def repair_conflicting_contacts(self, email_owner, phone_owner):
        email_owner.email_from = False
        phone_owner.email_from = self.identity['email']

    def test_identical_unresolved_registration_keeps_one_conflict(self):
        email_owner, phone_owner = self.conflicting_contacts()
        for _ in range(2):
            self.assertEqual(self.call(self.secret, self.identity).json(), {'status': 'review'})
        self.assertEqual(len(self.requests()), 1)
        self.assertEqual(self.requests().state, 'review')
        self.assertEqual((email_owner.contact_name, phone_owner.contact_name), ('Email owner', 'Phone owner'))
        self.assertFalse((email_owner | phone_owner).filtered('liwan_sales_hot'))

    def test_reviewed_registration_matches_normally_after_identity_repair(self):
        email_owner, phone_owner = self.conflicting_contacts()
        self.assertEqual(self.call(self.secret, self.identity).json(), {'status': 'review'})
        row = self.requests()
        self.review_conflict(row)
        self.repair_conflicting_contacts(email_owner, phone_owner)
        response = self.call(self.secret, self.identity)
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.json(), {'status': 'received', 'lead_id': phone_owner.id})
        self.assertEqual(self.requests(), row)
        self.assertEqual(row.state, 'reviewed')
        self.assertFalse(row.lead_id)
        self.assertEqual(phone_owner.contact_name, 'Phone owner')
        self.assertFalse((email_owner | phone_owner).filtered('liwan_sales_hot'))
        self.assertEqual(self.call(self.secret, self.identity).json(), {'status': 'received', 'lead_id': phone_owner.id})
        self.assertEqual(len(self.requests()), 1)

    def test_review_acknowledgment_does_not_merge_still_conflicting_registration(self):
        email_owner, phone_owner = self.conflicting_contacts()
        self.assertEqual(self.call(self.secret, self.identity).json(), {'status': 'review'})
        row = self.requests()
        self.review_conflict(row)
        for _ in range(2):
            self.assertEqual(self.call(self.secret, self.identity).json(), {'status': 'review'})
        self.assertEqual(self.requests(), row)
        self.assertFalse(row.lead_id)
        self.assertEqual(email_owner.email_from, self.identity['email'])
        self.assertEqual(phone_owner.email_from, 'other@example.com')
        self.assertFalse((email_owner | phone_owner).filtered('liwan_sales_hot'))

    def test_reviewed_quote_uuid_replay_stays_terminal_after_identity_repair(self):
        email_owner, phone_owner = self.conflicting_contacts()
        self.assertEqual(self.submit().json(), {'status': 'review'})
        row = self.requests()
        self.review_conflict(row)
        self.repair_conflicting_contacts(email_owner, phone_owner)
        self.assertEqual(self.submit().json(), {'status': 'review'})
        self.assertEqual(self.requests(), row)
        self.assertFalse(row.lead_id)
        self.assertFalse((email_owner | phone_owner).filtered('liwan_sales_hot'))
