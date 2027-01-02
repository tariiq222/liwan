# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The lead forms of a website: the component CRM registers, its forms, and the lead route on the key of a website."""
from types import SimpleNamespace
from unittest.mock import patch

from psycopg2.errors import ForeignKeyViolation, UniqueViolation

from odoo import Command
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .test_crm_lead_intake import (
    LEADS,
    MODES,
    ORIGIN,
    PASSED,
    VERIFY,
    WRONG_VALUE,
    CrmIntakeCase,
    lead_body,
)
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_crm.models.crm_site_form import _repeated_name_message
from odoo.addons.liwan_crm.models.integration_registry import LEAD_FORM_COMPONENT
from odoo.addons.liwan_integrations_sa.models import integration_key, ir_http
from odoo.addons.liwan_integrations_sa.models.constants import SITES_FEATURE
from odoo.addons.liwan_integrations_sa.models.integration_key_usage import charge_key

SITES = '/api/v1/integrations/sites'
COMPONENTS = '/api/v1/integrations/site-components'
OPTIONS = f'{COMPONENTS}/{LEAD_FORM_COMPONENT}/options/crm_form_ids.intake_id'
FORM_MODEL = 'liwan.crm.site.form'


@tagged('post_install', '-at_install', 'liwan')
class TestCrmSiteForms(CrmIntakeCase):

    def setUp(self):
        super().setUp()
        self.pricing = self.make_intake(
            name='Pricing form', mode='web_form', source_id=self.env.ref('liwan_crm.source_phone').id)

    def post(self, value, **body):
        return self.post_form(value, lead_body(**body))

    def answer(self, response):
        """Everything a caller can compare between two answers but the date."""
        headers = {name: value for name, value in response.headers.items() if name.lower() != 'date'}
        return response.status_code, response.content, headers

    def refusal(self):
        answer = self.answer(self.call(WRONG_VALUE, origin=ORIGIN))
        self.assertEqual(answer[0], 404)
        return answer

    def assertLimited(self, response):
        self.assertEqual((response.status_code, response.json()['code']), (429, 'rate_limited'), response.text)
        self.assertTrue(1 <= int(response.headers['Retry-After']) <= 60)

    def integrations_manager(self, *, crm_settings=False):
        """A manager of integrations; with ``crm_settings`` also of the CRM settings, which need the assigning of leads."""
        capabilities = ['integrations.read', 'integrations.manage']
        if crm_settings:
            capabilities += ['crm.leads.read', 'crm.leads.assign', 'crm.settings.read', 'crm.settings.manage']
        return self.custom_user(f'site_manager_{len(capabilities)}', capabilities)

    def component_body(self, site, **forms):
        return {'revision': site.revision, 'enabled': True, 'values': {
            'crm_form_ids': [{'name': name, 'intake_id': intake.id} for name, intake in forms.items()],
        }}

    # --- the component and its forms ---

    def test_the_lead_form_component_is_registered_with_its_rows_field(self):
        definition = self.env['liwan.integration.registry']._liwan_site_component_map()[LEAD_FORM_COMPONENT]
        self.assertEqual(definition, {
            'key': 'crm.lead_form', 'owner': 'liwan_crm', 'scopes': ('crm.leads.create',),
            'manage_capability': 'crm.settings.manage', 'label': 'integrations.sites.component.crm.lead_form.label',
            'fields': ({
                'name': 'crm_form_ids', 'type': 'rows', 'label': 'integrations.sites.component.crm.lead_form.forms', 'required': True,
                'columns': (
                    {'name': 'name', 'type': 'text', 'label': 'integrations.sites.component.crm.lead_form.formName', 'required': True},
                    {'name': 'intake_id', 'type': 'relation', 'label': 'integrations.sites.component.crm.lead_form.intake', 'required': True},
                ),
            },),
        })

    def test_a_form_names_a_web_form_intake_of_the_sites_company(self):
        site, _value = self.make_site(forms={'default': self.form})
        foreign = self.make_intake(self.other_company, name='Foreign form', mode='web_form')
        Form = self.env[FORM_MODEL]
        for values in (
            {'name': 'other', 'intake_id': self.server.id},
            {'name': 'other', 'intake_id': foreign.id},
            *({'name': name, 'intake_id': self.form.id} for name in ('Other', '1st', 'two words', 'x' * 33, 'x\n', ' ')),
        ):
            with self.subTest(values=values), self.assertRaises(ValidationError), self.env.cr.savepoint():
                Form.create({'site_id': site.id, **values})
        form = Form.create({'site_id': site.id, 'name': 'a-b_2', 'intake_id': self.form.id})
        self.assertEqual(form.company_id, self.company)
        with mute_logger('odoo.sql_db'), self.assertRaises(UniqueViolation), self.env.cr.savepoint():
            Form.create({'site_id': site.id, 'name': 'default', 'intake_id': self.pricing.id})
        with mute_logger('odoo.sql_db'), self.assertRaises(ForeignKeyViolation), self.env.cr.savepoint():
            self.form.unlink()
        site.unlink()
        self.assertFalse(form.exists())

    # --- the lead route on the key of a website ---

    def test_a_site_key_creates_a_lead_through_the_default_form(self):
        _site, value = self.make_site(forms={'default': self.form})
        for email, body in (('omitted@acme-corp.com', {}), ('named@acme-corp.com', {'form': 'default'})):
            response = self.post(value, email=email, **body)
            self.assertEqual(response.status_code, 202, response.text)
            self.assertEqual(response.json(), {'status': 'received'})
            self.assertEqual(response.headers['Access-Control-Allow-Origin'], ORIGIN)
            lead = self.env['crm.lead'].search([('email_from', '=', email)])
            self.assertEqual((lead.liwan_intake_id, lead.company_id), (self.form, self.company))
        preflight = self.url_open(LEADS, headers={'Origin': ORIGIN}, method='OPTIONS')
        self.assertEqual((preflight.status_code, preflight.headers['Access-Control-Allow-Origin']), (204, ORIGIN))

    def test_a_named_form_sends_the_lead_to_its_own_intake(self):
        tag = self.env['crm.tag'].create({'name': 'Pricing'})
        self.pricing.tag_ids = [Command.set(tag.ids)]
        _site, value = self.make_site(forms={'default': self.form, 'pricing': self.pricing})
        self.assertEqual(self.post(value, form='pricing').status_code, 202)
        lead = self.env['crm.lead'].search([('email_from', '=', 'visitor@acme-corp.com')])
        self.assertEqual(lead.liwan_intake_id, self.pricing)
        self.assertEqual((lead.source_id, lead.tag_ids), (self.env.ref('liwan_crm.source_phone'), tag))

    def test_an_unknown_or_malformed_form_is_the_single_404(self):
        _site, value = self.make_site(forms={'default': self.form})
        refusal = self.refusal()
        for form in ('pricing', 'DEFAULT', 'default\n', '', ' ', 'x' * 5000, 'a\x00', None, 0, True, ['default'], {'name': 'default'}):
            with self.subTest(form=form):
                self.assertEqual(self.answer(self.post(value, form=form)), refusal)
        # A site with no default form, called without a form; and an invalid body, which is not read before the form.
        _named, named_value = self.make_site(forms={'pricing': self.pricing})
        self.assertEqual(self.answer(self.post(named_value)), refusal)
        self.assertEqual(self.answer(self.post_form(named_value, {'extra': 1})), refusal)
        self.assertEqual(self.lead_count(), 0)

    def test_a_form_of_another_site_is_the_single_404(self):
        _site, value = self.make_site(forms={'default': self.form})
        _other, other_value = self.make_site(forms={'default': self.form, 'pricing': self.pricing})
        self.assertEqual(self.answer(self.post(value, form='pricing')), self.refusal())
        self.assertEqual(self.lead_count(), 0)
        self.assertEqual(self.post(other_value, form='pricing').status_code, 202)

    def test_another_companys_site_key_never_reaches_this_companys_intake(self):
        foreign = self.make_intake(self.other_company, name='Foreign form', mode='web_form')
        self.connect_turnstile(self.other_company)
        self.make_site(forms={'default': self.form, 'pricing': self.pricing})
        foreign_site, foreign_value = self.make_site(self.other_company, forms={'default': foreign})
        self.assertEqual(self.answer(self.post(foreign_value, form='pricing')), self.refusal())
        self.assertEqual(self.post(foreign_value).status_code, 202)
        self.assertEqual((self.lead_count(), self.lead_count(self.other_company)), (0, 1))
        # The model refuses such a form; the route must not depend on that.
        self.env.flush_all()
        self.env.cr.execute('UPDATE liwan_crm_site_form SET intake_id = %s WHERE site_id = %s', [self.form.id, foreign_site.id])
        self.env.invalidate_all()
        self.assertEqual(self.answer(self.post(foreign_value)), self.refusal())
        self.assertEqual((self.lead_count(), self.lead_count(self.other_company)), (0, 1))

    def test_an_archived_intake_behind_a_form_is_the_single_404(self):
        _site, value = self.make_site(forms={'default': self.form})
        self.form.active = False
        self.assertEqual(self.answer(self.post(value)), self.refusal())
        self.form.active = True
        self.assertEqual(self.post(value).status_code, 202)

    def test_the_refusals_of_the_form_do_the_same_queries(self):
        archived = self.make_intake(name='Archived form', mode='web_form', active=False)
        _site, value = self.make_site(forms={'default': self.form, 'archived': archived})
        self.make_site(forms={'pricing': self.pricing})
        refusal = self.refusal()

        def queries(form):
            self.env.flush_all()
            before = self.env.cr.sql_log_count
            self.assertEqual(self.answer(self.post(value, form=form)), refusal)
            return self.env.cr.sql_log_count - before

        queries('unknown')  # warms the access rules
        counts = {form: queries(form) for form in ('unknown', 'pricing', 'archived', 'Not a name')}
        self.assertEqual(len(set(counts.values())), 1, counts)

    def test_a_secret_key_sending_form_is_the_single_404_and_without_it_works_as_before(self):
        _key, value = self.make_key(self.server)
        for form in ('default', None):
            with self.subTest(form=form):
                self.assertEqual(self.answer(self.call(value, lead_body(form=form))), self.refusal())
        self.assertEqual(self.lead_count(), 0)
        response = self.call(value)
        self.assertEqual((response.status_code, response.json()['status']), (202, 'received'), response.text)
        self.assertTrue(response.json()['lead_id'])

    def test_the_component_switched_off_stops_the_form_and_on_again_resumes_it(self):
        site, value = self.make_site(forms={'default': self.form})
        refusal = self.refusal()
        for enabled in (True, False, True):
            with self.subTest(enabled=enabled):
                site._liwan_set_component(LEAD_FORM_COMPONENT, enabled, {})
                response = self.post(value)
                self.assertEqual(response.status_code, 202 if enabled else 404, response.text)
                if not enabled:
                    self.assertEqual(self.answer(response), refusal)
        self.assertEqual(site.crm_form_ids.intake_id, self.form)

    def test_a_closed_feature_is_the_single_404(self):
        _site, value = self.make_site(forms={'default': self.form})
        refusal = self.refusal()
        for feature in ('crm.enabled', SITES_FEATURE):
            with self.subTest(feature=feature):
                set_probe_feature(self, key=feature, enabled=False)
                self.assertEqual(self.answer(self.post(value)), refusal)
                set_probe_feature(self, key=feature, enabled=True)
        self.assertEqual(self.post(value).status_code, 202)

    # --- the limits ---

    def test_the_visitor_limit_of_the_site_applies_before_the_human_check(self):
        self.wait_for_a_fresh_minute()
        _site, value = self.make_site(forms={'default': self.form})
        body = {'human_check_token': 'token'}
        with patch(VERIFY, return_value=PASSED) as verify:
            answers = [self.call(value, lead_body(email=f'v{index}@acme-corp.com', **body), origin=ORIGIN) for index in range(6)]
        self.assertEqual([answer.status_code for answer in answers], [202] * 5 + [429])
        self.assertLimited(answers[-1])
        self.assertEqual((verify.call_count, self.lead_count()), (5, 5))

    def test_visitors_past_fifty_share_a_budget_of_the_key_size_before_the_human_check(self):
        self.wait_for_a_fresh_minute()
        _site, value = self.make_site(forms={'default': self.form}, rate_limit_per_minute=2, visitor_limit_per_minute=1)
        # Every visitor is one too many, as when fifty others already filled the minute.
        with patch.object(ir_http, 'SITE_WRITE_VISITOR_ROWS_MAX', 0), patch(VERIFY, return_value=PASSED) as verify:
            answers = [
                self.call(value, lead_body(email=f's{index}@acme-corp.com', human_check_token='token'), origin=ORIGIN)
                for index in range(3)
            ]
        self.assertEqual([answer.status_code for answer in answers], [202, 202, 429])
        self.assertLimited(answers[-1])
        self.assertEqual((verify.call_count, self.lead_count()), (2, 2))

    def test_the_intake_limit_applies_after_the_key_limit_to_every_kind_of_key(self):
        self.wait_for_a_fresh_minute()
        Bucket, steps = type(self.env['liwan.crm.lead.intake.bucket']), []
        charge_intake = Bucket._liwan_charge

        def key_charged(*args):
            steps.append('key')
            return charge_key(*args)

        def intake_charged(*args):
            steps.append('intake')
            return charge_intake(*args)

        self.startPatcher(patch.object(integration_key, 'charge_key', side_effect=key_charged))
        self.startPatcher(patch.object(Bucket, '_liwan_charge', autospec=True, side_effect=intake_charged))
        for intake, make, send in (
            (self.server, lambda **values: self.make_key(self.server, **values), self.call),
            (self.form, lambda **values: self.make_site(forms={'default': self.form}, **values), self.post_form),
        ):
            with self.subTest(mode=intake.mode):
                intake.rate_limit_per_minute = 2
                _first, value = make()
                _second, other_value = make()
                _narrow, narrow_value = make(rate_limit_per_minute=1)
                answers = [
                    send(sent, lead_body(email=f'{intake.mode[:3]}{index}@acme-corp.com'))
                    for index, sent in enumerate((value, narrow_value, narrow_value, other_value))
                ]
                self.assertEqual([answer.status_code for answer in answers], [202, 202, 429, 429])
                # The third is over its key's limit and never reaches the intake's; the fourth is over the intake's.
                self.assertEqual(steps, ['key', 'intake', 'key', 'intake', 'key', 'key', 'intake'])
                steps.clear()
        self.assertEqual(self.lead_count(), 4)

    # --- who changes the forms ---

    def test_an_integrations_manager_without_crm_settings_cannot_change_the_forms(self):
        site, _value = self.make_site(forms={'default': self.form})
        path, body = f'{SITES}/{site.id}/components/{LEAD_FORM_COMPONENT}', self.component_body(site, pricing=self.pricing)
        self.as_user(self.integrations_manager())
        response = self.api('PUT', path, json=body)
        self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'), response.text)
        self.assertEqual(site.crm_form_ids.mapped('name'), ['default'])
        # He still reads the websites with their forms.
        self.assertEqual(self.api('GET', f'{SITES}/{site.id}').status_code, 200)
        self.assertEqual(self.as_manager().api('PUT', path, json=body).status_code, 403, 'CRM settings alone are not enough')

    def test_a_manager_of_both_sets_the_forms_and_a_reader_sees_them(self):
        site, value = self.make_site(forms={'default': self.form})
        path = f'{SITES}/{site.id}/components/{LEAD_FORM_COMPONENT}'
        self.as_user(self.integrations_manager(crm_settings=True))
        archived = self.make_intake(name='Archived form', mode='web_form', active=False)
        foreign = self.make_intake(self.other_company, name='Foreign form', mode='web_form')
        self.assertEqual(
            {option['id'] for option in self.api('GET', OPTIONS).json()['items']}, {self.form.id, self.pricing.id})
        for intake in (self.server, archived, foreign):
            with self.subTest(intake=intake.name):
                response = self.api('PUT', path, json=self.component_body(site, default=intake))
                self.assertEqual((response.status_code, response.json()['field']), (422, 'values.crm_form_ids'), response.text)
        response = self.api('PUT', path, json=self.component_body(site, default=self.pricing, support=self.form))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.post(value).status_code, 202)
        self.assertEqual(self.env['crm.lead'].search([('company_id', '=', self.company.id)]).liwan_intake_id, self.pricing)
        self.as_user(self.custom_user('site_reader', ['integrations.read']))
        listed = self.api('GET', SITES)
        self.assertEqual(listed.status_code, 200, listed.text)
        component = next(item for item in listed.json()['items'][0]['components'] if item['key'] == LEAD_FORM_COMPONENT)
        self.assertEqual(
            [(row['name'], row['intake_id']) for row in component['values']['crm_form_ids']],
            [('default', {'id': self.pricing.id, 'name': 'Pricing form'}), ('support', {'id': self.form.id, 'name': 'Web form'})],
        )

    def test_two_forms_of_one_name_are_refused_by_name_in_the_users_language(self):
        site, _value = self.make_site(forms={'default': self.form})
        manager = self.integrations_manager(crm_settings=True)
        path = f'{SITES}/{site.id}/components/{LEAD_FORM_COMPONENT}'
        body = self.component_body(site)
        body['values']['crm_form_ids'] = [{'name': 'contact', 'intake_id': intake.id} for intake in (self.form, self.pricing)]
        self.env['res.lang']._activate_lang('ar_001')
        for lang, message in (
            ('en_US', 'Two forms of this website are named contact. Give each form a different name.'),
            ('ar_001', 'في هذا الموقع نموذجان بالاسم contact. اختر لكل نموذج اسمًا مختلفًا.'),
        ):
            with self.subTest(lang=lang):
                manager.lang = lang
                # The session keeps the language the user had when he signed in.
                self.as_user(manager)
                with mute_logger('odoo.sql_db'):
                    response = self.api('PUT', path, json=body)
                self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'), response.text)
                self.assertIn(message, response.json()['message'])
        self.assertEqual(site.crm_form_ids.mapped('name'), ['default'])

    def test_a_repeated_name_that_cannot_be_read_is_refused_without_it(self):
        for diagnostics in (SimpleNamespace(message_detail='Key is duplicated.'), SimpleNamespace(message_detail=None), None):
            with self.subTest(diagnostics=diagnostics):
                self.assertEqual(
                    _repeated_name_message(self.env, diagnostics),
                    'Two forms of this website have the same name. Give each form a different name.')

    def test_the_machine_identity_reads_forms_of_its_company_only(self):
        foreign = self.make_intake(self.other_company, name='Foreign form', mode='web_form')
        site, _value = self.make_site(forms={'default': self.form})
        foreign_site, _foreign_value = self.make_site(self.other_company, forms={'default': foreign})
        Form = self.env[FORM_MODEL].with_user(self.machine).with_context(allowed_company_ids=[self.company.id])
        self.assertEqual(Form.search([]), site.crm_form_ids)
        form, foreign_form = Form.browse(site.crm_form_ids.id), Form.browse(foreign_site.crm_form_ids.id)
        for label, operation in {
            'read another company\'s form': lambda: foreign_form.read(['name']),
            'write a form': lambda: form.write({'name': 'renamed'}),
            'create a form': lambda: Form.create({'site_id': site.id, 'name': 'extra', 'intake_id': self.form.id}),
            'delete a form': form.unlink,
        }.items():
            with self.subTest(label), self.assertRaises(AccessError):
                operation()
                self.env.flush_all()

    def test_a_crm_settings_reader_reads_no_integration_connection(self):
        reader = self.custom_user('crm_connection_reader', ['crm.settings.read'])
        with self.assertRaises(AccessError):
            self.connection.with_user(reader).read(['label'])

    # --- both commercial modes ---

    def test_everything_works_in_both_commercial_modes(self):
        self.as_user(self.integrations_manager(crm_settings=True))
        for mode in MODES:
            with self.subTest(mode=mode):
                self.set_mode(mode)
                created = self.api('POST', SITES, json={
                    'name': f'Site {mode}', 'allowed_origins': [ORIGIN], 'human_check_connection_id': self.connection.id})
                self.assertEqual(created.status_code, 201, created.text)
                site = self.env['liwan.integration.site'].browse(created.json()['site']['id'])
                path = f'{SITES}/{site.id}/components/{LEAD_FORM_COMPONENT}'
                enabled = self.api('PUT', path, json=self.component_body(site, default=self.form))
                self.assertEqual(enabled.status_code, 200, enabled.text)
                response = self.post(created.json()['value'], email=f'{mode}@acme-corp.com')
                self.assertEqual(response.status_code, 202, response.text)
