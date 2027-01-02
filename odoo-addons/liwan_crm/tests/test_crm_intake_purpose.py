# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Intake purposes restrict receiver authority before CRM writes; readiness reveals only that binding."""
from unittest.mock import patch
from uuid import uuid4

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import tagged

from . import test_crm_lead_intake as intake_tests
from odoo.addons.liwan_api.tests.common import set_probe_feature

INTAKES = intake_tests.INTAKES
LEADS = intake_tests.LEADS
READINESS = f'{LEADS}/readiness'
DEMO = f'{LEADS}/demo'
CONTROLLER = 'odoo.addons.liwan_crm.controllers.lead_intake'
REFUSAL = {'code': 'not_found', 'message': 'Record does not exist'}


@tagged('post_install', '-at_install', 'liwan')
class TestCrmIntakePurpose(intake_tests.CrmIntakeCase):

    def setUp(self):
        super().setUp()
        self.env.registry.clear_cache('routing')
        self.registration = self.make_intake(
            name='Registration', submission_purpose='registration', allow_sales_requests=True,
        )
        self.quote_intake = self.make_intake(name='Quotes', submission_purpose='quote', allow_sales_requests=True)
        self.registration_key, self.registration_secret = self.make_key(self.registration)
        self.quote_key, self.quote_secret = self.make_key(self.quote_intake)
        self.identity = {'name': 'Visitor', 'company': 'Registered company', 'email': 'visitor@example.com', 'phone': '+966501234567'}
        self.quote = {'id': str(uuid4()), 'company': 'Requested company', 'activity': 'Retail', 'contact': 'registered'}

    def quote_body(self):
        return {**self.identity, 'sales_request': self.quote}

    def readiness(self, value, body=None, **kwargs):
        headers = {'Content-Type': 'application/json'}
        if value is not None:
            headers['Authorization'] = f'Bearer {value}'
        return self.url_open(READINESS, json={} if body is None else body, headers=headers, method='POST', **kwargs)

    def demo(self, value, body, *, origin=None):
        headers = {'Content-Type': 'application/json', 'Authorization': f'Bearer {value}'}
        if origin:
            headers['Origin'] = origin
        return self.url_open(DEMO, json=body, headers=headers, method='POST')

    def business_counts(self):
        return {
            model: self.env[model].with_context(active_test=False).search_count([])
            for model in ('crm.lead', 'liwan.crm.sales.request', 'crm.phonecall', 'mail.message', 'liwan.crm.lead.intake.bucket')
        }

    def assert_refused_before_crm(self, call):
        counts = self.business_counts()
        with patch(f'{CONTROLLER}.site_write_guard') as guard, \
                patch(f'{CONTROLLER}._charge_intake') as limits, \
                patch.object(type(self.registration), '_liwan_submit') as submit:
            response = call()
        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(response.json(), REFUSAL)
        self.assertNotIn('Access-Control-Allow-Origin', response.headers)
        guard.assert_not_called()
        limits.assert_not_called()
        submit.assert_not_called()
        self.assertEqual(self.business_counts(), counts)

    def test_each_dedicated_key_accepts_only_its_purpose(self):
        registered = self.call(self.registration_secret, self.identity)
        self.assertEqual(registered.status_code, 202, registered.text)
        lead = self.env['crm.lead'].browse(registered.json()['lead_id'])
        self.assertFalse(lead.liwan_sales_hot)
        quoted = self.call(self.quote_secret, self.quote_body())
        self.assertEqual(quoted.status_code, 202, quoted.text)
        self.assertEqual(quoted.json(), {'status': 'received', 'lead_id': lead.id})
        self.assertTrue(lead.liwan_sales_hot)
        self.assertEqual((lead.phone, lead.source_id), (self.identity['phone'], self.source))
        for value, body in ((self.registration_secret, self.quote_body()), (self.quote_secret, self.identity)):
            with self.subTest(purpose='quote' if 'sales_request' in body else 'registration'):
                self.assert_refused_before_crm(lambda: self.call(value, body))

    def test_default_any_preserves_registration_quote_and_opt_in_policy(self):
        intake = self.make_intake()
        self.assertEqual(intake.submission_purpose, 'any')
        _key, value = self.make_key(intake)
        registered = self.call(value, self.identity)
        self.assertEqual(registered.status_code, 202, registered.text)
        self.assert_refused_before_crm(lambda: self.call(value, self.quote_body()))
        self.assert_refused_before_crm(lambda: self.readiness(value))
        self.assert_refused_before_crm(lambda: self.demo(value, self.identity))
        intake.allow_sales_requests = True
        quoted = self.call(value, self.quote_body())
        self.assertEqual(quoted.status_code, 202, quoted.text)
        self.assertEqual(quoted.json()['lead_id'], registered.json()['lead_id'])
        self.assert_refused_before_crm(lambda: self.readiness(value))
        self.assert_refused_before_crm(lambda: self.demo(value, self.quote_body()))

    def test_demo_receiver_rechecks_purpose_and_eligibility_on_every_submission(self):
        registered = self.demo(self.registration_secret, self.identity)
        self.assertEqual(registered.status_code, 202, registered.text)
        lead = self.env['crm.lead'].browse(registered.json()['lead_id'])
        self.assertFalse(lead.liwan_sales_hot)
        for _ in range(2):
            response = self.demo(self.quote_secret, self.quote_body())
            self.assertEqual(response.status_code, 202, response.text)
            self.assertEqual(response.json(), {'status': 'received', 'lead_id': lead.id})
        rows = self.env['liwan.crm.sales.request'].search([('intake_id', '=', self.quote_intake.id)])
        self.assertEqual(len(rows), 1)
        self.assertTrue(lead.liwan_sales_hot)
        self.assert_refused_before_crm(lambda: self.demo(self.registration_secret, self.quote_body()))
        self.assert_refused_before_crm(lambda: self.demo(self.quote_secret, self.identity))
        self.assertEqual(self.readiness(self.registration_secret).status_code, 200)
        self.registration.submission_purpose = 'any'
        self.assert_refused_before_crm(lambda: self.demo(self.registration_secret, self.identity))
        self.registration.submission_purpose = 'registration'
        self.registration.dedup = 'email'
        self.assert_refused_before_crm(lambda: self.demo(self.registration_secret, self.identity))

    def test_both_dedicated_purposes_keep_identity_conflicts_for_manager_review(self):
        email_lead = self.make_lead(self.agent, email_from=self.identity['email'], phone='+966551234567')
        phone_lead = self.make_lead(self.agent2, email_from='other@example.com', phone=self.identity['phone'])
        for value, body in ((self.registration_secret, self.identity), (self.quote_secret, self.quote_body())):
            response = self.demo(value, body)
            self.assertEqual(response.status_code, 202, response.text)
            self.assertEqual(response.json(), {'status': 'review'})
        rows = self.env['liwan.crm.sales.request'].search([('intake_id', 'in', (self.registration | self.quote_intake).ids)])
        self.assertEqual(set(rows.mapped('kind')), {'registration', 'quote'})
        self.assertEqual(len(rows), 2)
        self.assertFalse(rows.mapped('lead_id'))
        self.assertFalse((email_lead | phone_lead).filtered('liwan_sales_hot'))
        self.assertEqual((email_lead.phone, phone_lead.email_from), ('+966551234567', 'other@example.com'))
        self.assertFalse(rows.with_user(self.agent).search([('id', 'in', rows.ids)]))
        self.assertEqual(rows.with_user(self.manager).search([('id', 'in', rows.ids)]), rows)

    def test_readiness_has_only_the_eligible_key_binding_and_never_reaches_crm(self):
        counts = self.business_counts()
        with patch(f'{CONTROLLER}.site_write_guard') as guard, \
                patch(f'{CONTROLLER}._charge_intake') as limits, \
                patch.object(type(self.registration), '_liwan_submit') as submit:
            for intake, value in ((self.registration, self.registration_secret), (self.quote_intake, self.quote_secret)):
                response = self.readiness(value)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json(), {
                    'company_id': self.company.id, 'intake_id': intake.id, 'submission_purpose': intake.submission_purpose,
                })
                self.assertIs(type(response.json()['company_id']), int)
                self.assertIs(type(response.json()['intake_id']), int)
                self.assertNotIn('Access-Control-Allow-Origin', response.headers)
        guard.assert_not_called()
        limits.assert_not_called()
        submit.assert_not_called()
        self.assertEqual(self.business_counts(), counts)

    def test_readiness_refuses_nonempty_nonobject_and_missing_bodies(self):
        for body in ({'email': self.identity['email']}, {'intake_id': self.quote_intake.id}, {'company_id': self.other_company.id}, [], False, 'text'):
            with self.subTest(body_type=type(body).__name__):
                self.assert_refused_before_crm(lambda: self.readiness(self.registration_secret, body))
        headers = {'Authorization': f'Bearer {self.registration_secret}', 'Content-Type': 'application/json'}
        for data in ('', 'null'):
            with self.subTest(body_type='empty' if not data else 'null'):
                self.assert_refused_before_crm(lambda: self.url_open(READINESS, data=data, headers=headers, method='POST'))

    def test_readiness_refuses_wrong_disabled_rotated_and_overly_broad_keys(self):
        self.assert_refused_before_crm(lambda: self.readiness(None))
        self.assert_refused_before_crm(lambda: self.readiness(intake_tests.WRONG_VALUE))
        _broad, broad_value = self.make_key(
            self.registration, scopes=['crm.leads.create', 'crm.leads.reference.write'],
        )
        self.assert_refused_before_crm(lambda: self.readiness(broad_value))
        self.assert_refused_before_crm(lambda: self.demo(broad_value, self.identity))
        ordinary = self.call(broad_value, self.identity)
        self.assertEqual(ordinary.status_code, 202, ordinary.text)
        _reference, reference_value = self.make_key(self.registration, scopes=['crm.leads.reference.write'])
        self.assert_refused_before_crm(lambda: self.readiness(reference_value))
        self.registration_key.active = False
        self.assert_refused_before_crm(lambda: self.readiness(self.registration_secret))
        self.registration_key.active = True
        self.registration_key._liwan_rotate()
        self.assert_refused_before_crm(lambda: self.readiness(self.registration_secret))

    def test_disabled_intake_and_web_form_refuse_before_crm(self):
        self.registration.active = False
        self.assert_refused_before_crm(lambda: self.readiness(self.registration_secret))
        self.assert_refused_before_crm(lambda: self.call(self.registration_secret, self.identity))
        self.assert_refused_before_crm(lambda: self.demo(self.registration_secret, self.identity))
        _site, value = self.make_site(forms={'default': self.form})
        self.assert_refused_before_crm(lambda: self.readiness(value))
        self.assert_refused_before_crm(lambda: self.demo(value, self.identity, origin=intake_tests.ORIGIN))
        self.assert_refused_before_crm(lambda: self.call(value, self.quote_body(), origin=intake_tests.ORIGIN))

    def test_site_default_and_named_forms_keep_their_guard_and_any_purpose(self):
        named = self.make_intake(name='Named web intake', mode='web_form')
        _site, value = self.make_site(forms={'default': self.form, 'contact': named})
        for form_name, intake in ((None, self.form), ('contact', named)):
            with self.subTest(form=form_name):
                body = {**self.identity, 'email': f'{intake.id}@example.com', 'phone': ''}
                if form_name:
                    body['form'] = form_name
                response = self.post_form(value, body)
                self.assertEqual(response.status_code, 202, response.text)
                self.assertEqual(response.json(), {'status': 'received'})
                self.assertEqual(response.headers.get('Access-Control-Allow-Origin'), intake_tests.ORIGIN)
                self.assertEqual(intake.submission_purpose, 'any')
                self.assertEqual(self.bucket_total(intake), 1)
                lead = self.env['crm.lead'].search([('liwan_intake_id', '=', intake.id)])
                self.assertEqual(lead.email_from, body['email'])
        for body in ({**self.identity, 'form': 'unknown'}, {**self.identity, 'form': None}):
            self.assert_refused_before_crm(lambda: self.call(value, body, origin=intake_tests.ORIGIN))
        self.assert_refused_before_crm(lambda: self.readiness(value))
        self.assert_refused_before_crm(lambda: self.demo(value, self.identity, origin=intake_tests.ORIGIN))
        self.assert_refused_before_crm(lambda: self.call(
            self.registration_secret, {**self.identity, 'form': 'default'},
        ))

    def test_dedicated_receivers_work_in_both_modes_and_recheck_changed_purpose(self):
        for mode in intake_tests.MODES:
            with self.subTest(mode=mode):
                self.set_mode(mode)
                self.registration.submission_purpose = 'registration'
                response = self.readiness(self.registration_secret)
                self.assertEqual(response.status_code, 200, response.text)
                response = self.demo(self.registration_secret, self.identity)
                self.assertEqual(response.status_code, 202, response.text)
                self.registration.submission_purpose = 'quote'
                self.assert_refused_before_crm(lambda: self.demo(self.registration_secret, self.identity))
                response = self.demo(self.registration_secret, self.quote_body())
                self.assertEqual(response.status_code, 202, response.text)
                self.registration.write({'submission_purpose': 'any', 'allow_sales_requests': False})
                self.assert_refused_before_crm(lambda: self.readiness(self.registration_secret))
                self.assert_refused_before_crm(lambda: self.demo(self.registration_secret, self.identity))
                self.registration.allow_sales_requests = True

    def test_readiness_refuses_nonmatching_dedup_and_disabled_feature(self):
        for dedup in ('email', 'phone'):
            self.registration.dedup = dedup
            self.assert_refused_before_crm(lambda: self.readiness(self.registration_secret))
        self.registration.dedup = 'email_or_phone'
        set_probe_feature(self, key='crm.enabled', enabled=False)
        self.assert_refused_before_crm(lambda: self.readiness(self.registration_secret))
        self.assert_refused_before_crm(lambda: self.demo(self.registration_secret, self.identity))

    def test_binding_is_checked_again_and_cannot_name_another_intake_or_company(self):
        foreign = self.make_intake(
            self.other_company, name='Other company', submission_purpose='registration', allow_sales_requests=True,
        )
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.make_key(foreign)
        # The original bound-record guard decides the refusal; no forged key row or SQL is needed.
        original = type(self.registration_key)._liwan_require_bound
        for requested in (self.quote_intake.id, foreign.id):
            def wrong_binding(key, model, record, requested=requested):
                return original(key, model, requested)
            with self.subTest(binding='foreign' if requested == foreign.id else 'other intake'), \
                    patch.object(type(self.registration_key), '_liwan_require_bound', wrong_binding):
                self.assert_refused_before_crm(lambda: self.readiness(self.registration_secret))
                self.assert_refused_before_crm(lambda: self.call(self.registration_secret, self.identity))
                self.assert_refused_before_crm(lambda: self.demo(self.registration_secret, self.identity))

    def test_keys_and_matching_stay_in_their_own_company(self):
        foreign = self.make_intake(
            self.other_company, name='Other company', submission_purpose='registration', allow_sales_requests=True,
        )
        _key, value = self.make_key(foreign, company=self.other_company)
        own = self.make_lead(self.agent, email_from=self.identity['email'], phone=self.identity['phone'])
        response = self.readiness(value)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {
            'company_id': self.other_company.id, 'intake_id': foreign.id, 'submission_purpose': 'registration',
        })
        response = self.call(value, self.identity)
        self.assertEqual(response.status_code, 202, response.text)
        lead = self.env['crm.lead'].browse(response.json()['lead_id'])
        self.assertNotEqual(lead, own)
        self.assertEqual(lead.company_id, self.other_company)
        for record in (self.company, self.registration, self.registration_key):
            record.with_user(self.machine).with_context(allowed_company_ids=[self.company.id]).check_access('read')
        permitted = self.env['crm.lead.intake'].with_user(self.machine).with_context(allowed_company_ids=[self.company.id])
        self.assertEqual(permitted.search([('id', 'in', (self.registration | foreign).ids)]), self.registration)
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            self.registration.with_user(self.machine).write({'submission_purpose': 'quote'})

    def test_manager_can_set_purpose_and_invalid_create_or_merged_patch_writes_nothing(self):
        self.as_manager()
        body = {'name': 'Managed', 'mode': 'server', 'source_id': self.source.id, 'allow_sales_requests': True,
                'submission_purpose': 'registration'}
        response = self.api('POST', INTAKES, json=body)
        self.assertEqual(response.status_code, 201, response.text)
        created = self.env['crm.lead.intake'].browse(response.json()['id'])
        self.assertEqual(response.json()['submission_purpose'], 'registration')
        response = self.api('PATCH', f'{INTAKES}/{created.id}', json={'revision': 1, 'submission_purpose': 'quote'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['submission_purpose'], 'quote')
        for invalid in ('invalid', None, False, [], {}):
            response = self.api('PATCH', f'{INTAKES}/{created.id}', json={'revision': 2, 'submission_purpose': invalid})
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.json()['field'], 'submission_purpose')
        response = self.api('PATCH', f'{INTAKES}/{created.id}', json={'revision': 2, 'allow_sales_requests': False})
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual((created.submission_purpose, created.allow_sales_requests, created.revision), ('quote', True, 2))
        response = self.api('PATCH', f'{INTAKES}/{created.id}', json={
            'revision': 2, 'submission_purpose': 'any', 'allow_sales_requests': False,
        })
        self.assertEqual(response.status_code, 200, response.text)
        response = self.api('PATCH', f'{INTAKES}/{created.id}', json={'revision': 3, 'submission_purpose': 'registration'})
        self.assertEqual(response.status_code, 422, response.text)
        count = self.env['crm.lead.intake'].search_count([])
        for overrides in ({'allow_sales_requests': False}, {'mode': 'web_form', 'allow_sales_requests': False}):
            response = self.api('POST', INTAKES, json={**body, **overrides})
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.json()['field'], 'submission_purpose')
        self.assertEqual(self.env['crm.lead.intake'].search_count([]), count)

    def test_readers_agents_and_foreign_company_cannot_change_the_purpose(self):
        reader = self.custom_user('crm_purpose_reader', ['crm.settings.read'])
        for user in (reader, self.agent):
            response = self.as_user(user).api('PATCH', f'{INTAKES}/{self.registration.id}', json={
                'revision': 1, 'submission_purpose': 'quote',
            })
            self.assertEqual(response.status_code, 403, response.text)
        foreign = self.make_intake(self.other_company)
        response = self.as_manager().api('PATCH', f'{INTAKES}/{foreign.id}', json={
            'revision': 1, 'submission_purpose': 'registration', 'allow_sales_requests': True,
        })
        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(self.registration.submission_purpose, 'registration')
        self.assertEqual(foreign.submission_purpose, 'any')

    def test_orm_enforces_purpose_configuration_on_create_and_patch(self):
        for purpose in ('registration', 'quote'):
            for overrides in ({}, {'mode': 'web_form'}):
                with self.subTest(purpose=purpose, mode=overrides.get('mode', 'server')), \
                        self.assertRaises(ValidationError), self.env.cr.savepoint():
                    self.make_intake(submission_purpose=purpose, **overrides)
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.registration.allow_sales_requests = False
        plain = self.make_intake()
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            plain.submission_purpose = 'registration'
        self.assertEqual((self.registration.submission_purpose, self.registration.allow_sales_requests), ('registration', True))
