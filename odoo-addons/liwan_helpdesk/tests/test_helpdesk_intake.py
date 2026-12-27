# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The product intake: an integration key opens a ticket of its own customer, and nothing else of the desk."""
import itertools
import re

from odoo import Command
from odoo.exceptions import AccessError, ValidationError
from odoo.fields import Domain
from odoo.tests import new_test_user, tagged
from odoo.tools import html2plaintext

from .common import LiwanHelpdeskCase, company_values, seed_team, set_feature
from odoo.addons.base.models.ir_rule import IrRule
from odoo.addons.liwan_helpdesk.models.helpdesk_request_type import (
    DEFAULT_NEXT_STEPS,
    REQUEST_TYPE_CODES,
)
from odoo.addons.liwan_helpdesk.models.ir_rule import customer_binding
from odoo.addons.liwan_helpdesk.models.key_scopes import CUSTOMER_OPTIONS_LIMIT
from odoo.addons.liwan_integrations_sa.models.constants import INTEGRATION_USER
from odoo.addons.liwan_integrations_sa.models.ir_http import (
    AUTH_CONTEXT,
    OK,
    REFUSED,
    IntegrationAuth,
)

TICKETS = '/api/v1/integration/helpdesk/tickets'
SCOPE = 'helpdesk.tickets.create'
INTAKE_MODEL = 'liwan.helpdesk.intake'
CUSTOMER_OPTIONS = f'/api/v1/integrations/key-scopes/{SCOPE}/customer-options'
ANSWER_FIELDS = {'ticket_number', 'follow_up_url', 'next_step'}
WRONG_VALUE = 'liwan_sk_' + 'A' * 43


def request_body(**values):
    return {
        'type': 'issue', 'subject': 'Cannot sign in', 'body': 'The page stays blank.\nSecond line.',
        'application': 'billing', 'page': '/invoices/12',
        'user': {'name': 'Huda Ali', 'email': 'huda@customer.test', 'login': 'huda'},
        **values,
    }


class IntakeCase(LiwanHelpdeskCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ir.config_parameter'].sudo().set_param('web.base.url', 'https://liwan.test')
        cls.machine = cls.env.ref(INTEGRATION_USER)

    def setUp(self):
        super().setUp()
        set_feature(self, 'integrations.enabled', True)
        self.customer = self.register('Customer Co', self.company, external_ref='EXT-100')
        self.intake = self.env[INTAKE_MODEL].create({'name': 'Product', 'team_id': self.team.id})
        self.key, self.value = self.make_key()

    def register(self, name, company=None, **values):
        """A customer made by the customers service: of ``company``, or shared by the companies when none is given."""
        self.env['liwan.customers.settings']._liwan_current().sharing = 'branch' if company else 'establishment'
        service = self.env['liwan.customers.service'].with_company(company or self.company)
        customer = service._liwan_create({'name': name, **values})
        self.assertEqual(customer.company_id, company or self.env['res.company'])
        return customer.with_env(self.env)

    def make_key(self, intake=None, customer=None, company=None):
        intake = intake or self.intake
        customer = customer or self.customer
        key_model = self.env['liwan.integration.key'].with_company(company or self.company)
        return key_model._liwan_create_key({
            'name': 'Product key', 'kind': 'secret', 'scopes': [SCOPE], 'bound_model': INTAKE_MODEL,
            'bound_res_id': intake.id, 'customer_id': customer.id,
        })

    def call(self, body=None, value=None, headers=None, key=True):
        sent = {'Content-Type': 'application/json', **(headers or {})}
        if key:
            sent['Authorization'] = f'Bearer {value or self.value}'
        return self.url_open(TICKETS, json=request_body() if body is None else body, headers=sent, method='POST')

    def opened(self, response):
        self.assertEqual(response.status_code, 201, response.text)
        number = response.json()['ticket_number']
        self.assertNotEqual(number, '/')
        return self.env['helpdesk.ticket'].search([('number', '=', number)])

    def set_commercial_mode(self, mode):
        """Fixture-only conversion of the tenant between the two commercial modes."""
        source = {'saas': 'control_plane', 'non_saas': 'local_policy'}[mode]
        profile = self.env.ref('liwan_platform.tenant_profile')
        self.env.cr.execute(
            'UPDATE liwan_tenant_profile SET commercial_mode=%s, entitlement_source=%s, valid_until=NULL WHERE id=%s',
            [mode, source, profile.id],
        )
        profile.invalidate_recordset()

    @staticmethod
    def answer(response):
        """Everything a caller can compare between two answers but the date."""
        headers = {name: value for name, value in response.headers.items() if name.lower() != 'date'}
        return response.status_code, response.content, headers


@tagged('post_install', '-at_install', 'liwan')
class IntakeRouteTest(IntakeCase):

    def test_a_valid_key_opens_a_ticket_of_its_customer(self):
        response = self.call()
        ticket = self.opened(response)
        body = response.json()
        self.assertEqual(set(body), ANSWER_FIELDS)
        self.assertEqual(ticket.partner_id, self.customer)
        self.assertEqual((ticket.company_id, ticket.team_id), (self.company, self.team))
        self.assertEqual(ticket.create_uid, self.machine)
        self.assertEqual(
            (ticket.liwan_request_type, ticket.liwan_requester_name, ticket.liwan_requester_email,
             ticket.liwan_requester_login, ticket.liwan_request_page, ticket.liwan_request_application),
            ('issue', 'Huda Ali', 'huda@customer.test', 'huda', '/invoices/12', 'billing'),
        )
        self.assertEqual((ticket.name, ticket.priority), ('Cannot sign in', self.settings.default_priority))
        self.assertFalse(ticket.liwan_requester_user_id | ticket.user_id)
        self.assertFalse(ticket.stage_id.closed)
        self.assertEqual(
            body['follow_up_url'], f'https://liwan.test/support/{ticket.id}?token={ticket.liwan_portal_token}',
        )
        self.assertEqual(body['next_step'], DEFAULT_NEXT_STEPS['issue'][0])

    def test_the_answer_follows_the_first_language_tag(self):
        for header, index in (
            ('en', 1), ('en-GB,ar;q=0.8', 1), ('EN-us;q=0.9', 1), ('ar', 0), ('fr,en;q=0.8', 0), ('', 0), ('english', 0),
        ):
            with self.subTest(header):
                answer = self.call(headers={'Accept-Language': header}).json()
                self.assertEqual(answer['next_step'], DEFAULT_NEXT_STEPS['issue'][index])

    def test_every_type_has_its_own_default_and_the_tenant_can_word_one(self):
        for code in REQUEST_TYPE_CODES:
            with self.subTest(code):
                self.assertEqual(self.call(request_body(type=code)).json()['next_step'], DEFAULT_NEXT_STEPS[code][0])
        self.env['liwan.helpdesk.request.type']._liwan_save(
            self.company, 'feedback', {'next_step_ar': 'شكرًا لك', 'next_step_en': 'Thanks a lot'},
        )
        self.assertEqual(self.call(request_body(type='feedback')).json()['next_step'], 'شكرًا لك')
        english = self.call(request_body(type='feedback'), headers={'Accept-Language': 'en'}).json()
        self.assertEqual(english['next_step'], 'Thanks a lot')
        self.assertEqual(self.call(request_body(type='issue')).json()['next_step'], DEFAULT_NEXT_STEPS['issue'][0])

    def test_the_optional_fields_stay_empty_and_the_body_keeps_its_lines(self):
        body = request_body()
        del body['application']
        ticket = self.opened(self.call(body))
        self.assertEqual((ticket.liwan_request_page, ticket.liwan_request_application), ('/invoices/12', False))
        self.assertEqual(html2plaintext(ticket.description).strip(), 'The page stays blank.\nSecond line.')
        self.assertIn('<br', ticket.description)

    def test_the_request_is_plain_data_and_never_markup(self):
        hostile = request_body(
            subject='<img src=x onerror=alert(1)>', body='<script>alert(1)</script>\n<b>bold</b>',
            application='<i>app</i>', page='/<svg onload=alert(1)>',
            user={'name': '<b>Huda</b>', 'email': 'h<u>@customer.test', 'login': '"><script>'},
        )
        ticket = self.opened(self.call(hostile))
        self.assertEqual(ticket.name, '<img src=x onerror=alert(1)>')
        self.assertEqual(ticket.liwan_requester_name, '<b>Huda</b>')
        self.assertEqual(ticket.liwan_requester_login, '"><script>')
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', ticket.description)
        self.assertLessEqual(set(re.findall(r'<(\w+)', ticket.description)), {'p', 'br'})
        self.assertNotIn('<script', ticket.description)
        self.assertNotIn('<b>', ticket.description)

    def test_internal_notes_never_reach_the_sender(self):
        set_feature(self, 'helpdesk.portal', True)
        response = self.call()
        ticket = self.opened(response)
        ticket.message_post(body='SECRET internal note', message_type='comment', subtype_xmlid='mail.mt_note')
        ticket.write({'user_id': self.agent.id})
        self.assertEqual(set(response.json()), ANSWER_FIELDS)
        # The key answers nothing of the ticket's thread, and the page its link opens never lists a note either.
        page = self.url_open(f'/api/v1/public/helpdesk/tickets/{ticket.id}?token={ticket.liwan_portal_token}')
        self.assertEqual(page.status_code, 200, page.text)
        self.assertNotIn('SECRET', response.text)
        self.assertNotIn('SECRET', page.text)

    def test_a_refusal_is_one_and_the_same_404(self):
        baseline = self.answer(self.call(key=False))
        self.assertEqual(baseline[0], 404)
        self.assertEqual(self.call(key=False).json(), {'code': 'not_found', 'message': 'Record does not exist'})
        other_company = self.env['res.company'].create(company_values(self.env, 'Intake other company'))
        other_team = seed_team(self.env, other_company, 'Other intake team')
        foreign_intake = self.env[INTAKE_MODEL].create({
            'name': 'Foreign', 'company_id': other_company.id, 'team_id': other_team.id,
        })
        foreign_customer = self.register('Foreign Co', other_company)
        _foreign_key, foreign_value = self.make_key(foreign_intake, foreign_customer, company=other_company)
        moved_intake = self.env[INTAKE_MODEL].create({'name': 'Moved', 'team_id': self.team.id})
        _moved_key, moved_value = self.make_key(moved_intake)
        moved_intake.company_id = other_company
        archived_customer = self.register('Gone Co', self.company)
        _gone_key, gone_value = self.make_key(customer=archived_customer)
        archived_customer.active = False
        disabled_intake = self.env[INTAKE_MODEL].create({'name': 'Disabled', 'team_id': self.team.id})
        _disabled_key, disabled_value = self.make_key(disabled_intake)
        disabled_intake.active = False
        cases = {
            'wrong key': lambda: self.call(value=WRONG_VALUE),
            'archived (disabled) intake': lambda: self.call(value=disabled_value),
            'intake moved to another company': lambda: self.call(value=moved_value),
            'archived key customer': lambda: self.call(value=gone_value),
            'invalid body of a refused key': lambda: self.call({'customer_id': 1}, value=disabled_value),
        }
        for name, request_it in cases.items():
            with self.subTest(name):
                self.assertEqual(self.answer(request_it()), baseline)
        self.assertEqual(self.call().status_code, 201, 'the working key is untouched')
        # A key of company B reaches its own company's intake and ticket, never this company's.
        foreign_ticket = self.opened(self.call(value=foreign_value))
        self.assertEqual((foreign_ticket.company_id, foreign_ticket.partner_id), (other_company, foreign_customer))
        self.assertEqual(foreign_ticket.team_id, other_team)
        set_feature(self, 'helpdesk.enabled', False)
        self.assertEqual(self.answer(self.call()), baseline, 'application off')

    def test_a_customer_moved_out_of_the_company_is_the_single_404(self):
        baseline = self.answer(self.call(key=False))
        other_company = self.env['res.company'].create(company_values(self.env, 'Customer new company'))
        customer = self.register('Moving Co', self.company)
        _key, value = self.make_key(customer=customer)
        self.assertEqual(self.call(value=value).status_code, 201)
        customer.company_id = other_company
        self.assertEqual(self.answer(self.call(value=value)), baseline)
        customer.company_id = False
        self.assertEqual(self.opened(self.call(value=value)).partner_id, customer, 'a shared customer')

    def test_a_customer_archived_or_no_longer_registered_is_the_single_404(self):
        baseline = self.answer(self.call(key=False))
        for name, company in (('of the company', self.company), ('shared', None)):
            for change in ({'liwan_party': False}, {'active': False}):
                customer = self.register(f'Leaving Co {name}', company)
                _key, value = self.make_key(customer=customer)
                self.assertEqual(self.call(value=value).status_code, 201, name)
                customer.write(change)
                with self.subTest(name, change=change):
                    self.assertEqual(self.answer(self.call(value=value)), baseline)

    def test_each_key_reaches_its_own_intake_only(self):
        second_team = seed_team(self.env, self.company, 'Second intake team')
        second = self.env[INTAKE_MODEL].create({'name': 'Second', 'team_id': second_team.id, 'priority': '3'})
        other_customer = self.register('Second Co', self.company)
        _key, value = self.make_key(second, other_customer)
        first = self.opened(self.call())
        other = self.opened(self.call(value=value))
        self.assertEqual((first.team_id, first.partner_id), (self.team, self.customer))
        self.assertEqual((other.team_id, other.partner_id, other.priority), (second_team, other_customer, '3'))

    def test_the_body_names_no_customer_and_no_unknown_field(self):
        before = self.env['helpdesk.ticket'].search_count([])
        hostile = {
            'customer_id': request_body(customer_id=self.customer.id),
            'customer': request_body(customer='EXT-100'),
            'partner_id': request_body(partner_id=self.customer.id),
            'team_id': request_body(team_id=self.team.id),
            'extra': request_body(extra=1),
            'user extra': request_body(user={'name': 'A', 'email': 'a@b.test', 'login': 'a', 'id': 1}),
            'no user': {key: value for key, value in request_body().items() if key != 'user'},
            'user not an object': request_body(user='huda'),
            'not an object': [request_body()],
        }
        for name, body in hostile.items():
            with self.subTest(name):
                response = self.call(body)
                self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'), response.text)
        self.assertEqual(self.env['helpdesk.ticket'].search_count([]), before)

    def test_every_field_is_bounded(self):
        user = request_body()['user']
        cases = {
            'type': (request_body(type='question'), 'type'),
            'type not text': (request_body(type=['issue']), 'type'),
            'subject empty': (request_body(subject='   '), 'subject'),
            'subject long': (request_body(subject='x' * 201), 'subject'),
            'subject not text': (request_body(subject=5), 'subject'),
            'subject control': (request_body(subject='a\x00b'), 'subject'),
            'subject newline': (request_body(subject='a\nb'), 'subject'),
            'body empty': (request_body(body=''), 'body'),
            'body long': (request_body(body='x' * 5001), 'body'),
            'body control': (request_body(body='a\x1bb'), 'body'),
            'body surrogate': (request_body(body='a\ud800b'), 'body'),
            'body bidi override': (request_body(body='a\u202eb'), 'body'),
            'body bidi isolate': (request_body(body='a\u2066b'), 'body'),
            'subject surrogate': (request_body(subject='\ud800'), 'subject'),
            'subject bidi override': (request_body(subject='gnp.\u202eexe'), 'subject'),
            'application bidi embedding': (request_body(application='a\u202ab'), 'application'),
            'page bidi override': (request_body(page='/a\u202eb'), 'page'),
            'page missing': ({key: value for key, value in request_body().items() if key != 'page'}, 'page'),
            'page null': (request_body(page=None), 'page'),
            'name surrogate': (request_body(user={**user, 'name': 'A\udfffB'}), 'user.name'),
            'name bidi override': (request_body(user={**user, 'name': '\u202eHuda'}), 'user.name'),
            'login bidi isolate': (request_body(user={**user, 'login': 'hu\u2069da'}), 'user.login'),
            'email bidi override': (request_body(user={**user, 'email': 'a\u202e@customer.test'}), 'user.email'),
            'application long': (request_body(application='x' * 65), 'application'),
            'application empty': (request_body(application=' '), 'application'),
            'page prefix': (request_body(page='invoices'), 'page'),
            'page long': (request_body(page='/' + 'x' * 2048), 'page'),
            'page control': (request_body(page='/a\tb'), 'page'),
            'name empty': (request_body(user={**user, 'name': ''}), 'user.name'),
            'name long': (request_body(user={**user, 'name': 'x' * 201}), 'user.name'),
            'name control': (request_body(user={**user, 'name': 'a\x07'}), 'user.name'),
            'login empty': (request_body(user={**user, 'login': ' '}), 'user.login'),
            'login long': (request_body(user={**user, 'login': 'x' * 201}), 'user.login'),
            'email no at': (request_body(user={**user, 'email': 'huda.customer.test'}), 'user.email'),
            'email two at': (request_body(user={**user, 'email': 'a@b@customer.test'}), 'user.email'),
            'email space': (request_body(user={**user, 'email': 'hu da@customer.test'}), 'user.email'),
            'email no local': (request_body(user={**user, 'email': '@customer.test'}), 'user.email'),
            'email no domain': (request_body(user={**user, 'email': 'huda@'}), 'user.email'),
            'email long': (request_body(user={**user, 'email': 'a' * 250 + '@b.test'}), 'user.email'),
            'email missing': (request_body(user={'name': 'A', 'login': 'a'}), 'user.email'),
        }
        for name, (body, field) in cases.items():
            with self.subTest(name):
                response = self.call(body)
                self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'), response.text)
                self.assertEqual(response.json()['field'], field)

    def test_joiners_and_direction_marks_pass_and_are_kept(self):
        family = '\U0001f468\u200d\U0001f469\u200d\U0001f467'
        persian = 'می\u200cخواهم'
        marks = 'a\u200eb\u200fc\u061cd'
        ticket = self.opened(self.call(request_body(
            subject=f'{family} {persian}', body=f'{family}\n{marks}',
            user={'name': persian, 'email': 'huda@customer.test', 'login': marks},
        )))
        self.assertEqual((ticket.name, ticket.liwan_requester_name, ticket.liwan_requester_login),
                         (f'{family} {persian}', persian, marks))
        self.assertIn(marks, ticket.description)

    def test_a_company_in_the_body_is_an_unknown_field_not_a_404(self):
        other_company = self.env['res.company'].create(company_values(self.env, 'Body company'))
        for name, company in (('another company', other_company), ('this company', self.company)):
            with self.subTest(name):
                response = self.call(request_body(company_id=company.id))
                self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'), response.text)

    def test_the_number_of_a_company_without_its_own_sequence_comes_from_the_engine_one(self):
        company = self.env['res.company'].create(company_values(self.env, 'No settings company'))
        team = seed_team(self.env, company, 'No settings team')
        intake = self.env[INTAKE_MODEL].create({'name': 'Bare', 'company_id': company.id, 'team_id': team.id})
        customer = self.register('Bare Co', company)
        self.env.cr.execute('DELETE FROM liwan_helpdesk_settings WHERE company_id = %s', [company.id])
        self.env['ir.sequence'].search(
            [('code', '=', 'helpdesk.ticket.sequence'), ('company_id', '=', company.id)]).unlink()
        self.env.registry.clear_cache()
        _key, value = self.make_key(intake, customer, company=company)
        ticket = self.opened(self.call(value=value))
        self.assertEqual((ticket.company_id, ticket.team_id), (company, team))
        self.assertEqual(ticket.priority, '1')

    def test_a_team_with_service_levels_gets_its_deadline_for_the_machine_identity(self):
        stages = self.env['helpdesk.ticket.stage'].search([('team_ids', 'in', self.team.ids)], order='sequence')
        opening = stages[0]
        target = stages.filtered(lambda stage: stage.sequence > opening.sequence)[:1]
        self.team.use_sla = True
        policy = self.env['helpdesk.sla'].create({
            'name': 'First answer in 4h', 'days': 0, 'hours': 4, 'stage_id': target.id,
            'team_ids': [(6, 0, self.team.ids)],
        })
        ticket = self.opened(self.call())
        self.assertEqual(ticket.ticket_sla_ids.sla_id, policy)
        self.assertTrue(ticket.ticket_sla_ids.deadline)
        self.assertEqual(ticket.ticket_sla_ids.create_uid, self.machine)

    def test_an_empty_or_unparsable_body_is_never_a_500(self):
        headers = {'Content-Type': 'application/json', 'Authorization': f'Bearer {self.value}'}
        for name, data, status in (('no body', b'', 422), ('array', b'[]', 422), ('null', b'null', 422)):
            with self.subTest(name):
                response = self.url_open(TICKETS, data=data, headers=headers, method='POST')
                self.assertEqual((response.status_code, response.json()['code']), (status, 'invalid'), response.text)
        # Odoo's own dispatcher answers an unparsable body before any route or key is looked at.
        broken = self.url_open(TICKETS, data=b'{"type":', headers=headers, method='POST')
        self.assertEqual(broken.status_code, 400)

    def test_white_space_is_the_javascript_set(self):
        for name, value, field in (
            ('unit separator', 'Hi\u001f', 'subject'),
            ('next line', 'Hi\u0085', 'subject'),
            ('only a byte order mark', '\ufeff', 'subject'),
            ('only no-break spaces', '\u00a0\u3000\u2028', 'subject'),
        ):
            with self.subTest(name):
                response = self.call(request_body(subject=value))
                self.assertEqual((response.status_code, response.json()['field']), (422, field), response.text)
        ticket = self.opened(self.call(request_body(subject='\ufeff\u00a0 Hi \u3000\ufeff')))
        self.assertEqual(ticket.name, 'Hi')
        user = request_body()['user']
        for name, address in (('byte order mark', 'a\ufeff@customer.test'), ('ideographic space', 'a@cust\u3000omer.test')):
            with self.subTest(name):
                response = self.call(request_body(user={**user, 'email': address}))
                self.assertEqual((response.status_code, response.json()['field']), (422, 'user.email'), response.text)

    def test_strings_are_stripped(self):
        ticket = self.opened(self.call(request_body(
            subject='  Spaced  ', user={'name': ' Huda ', 'email': ' huda@customer.test ', 'login': ' huda '},
        )))
        self.assertEqual((ticket.name, ticket.liwan_requester_name, ticket.liwan_requester_email,
                          ticket.liwan_requester_login), ('Spaced', 'Huda', 'huda@customer.test', 'huda'))

    def test_the_route_works_in_both_commercial_modes(self):
        for mode in ('non_saas', 'saas'):
            with self.subTest(mode):
                self.set_commercial_mode(mode)
                self.opened(self.call())


@tagged('post_install', '-at_install', 'liwan')
class IntakeRoutingTest(IntakeCase):

    def setUp(self):
        super().setUp()
        self.type_team = seed_team(self.env, self.company, 'Type team')
        self.default_team = seed_team(self.env, self.company, 'Default team')
        self.settings.default_team_id = self.default_team
        self.intake.team_id = False

    def routed(self, **body):
        return self.opened(self.call(request_body(**body))).team_id

    def test_the_request_type_team_comes_first_then_the_intake_then_the_default(self):
        self.assertEqual(self.routed(), self.default_team)
        self.intake.team_id = self.team
        self.assertEqual(self.routed(), self.team)
        self.env['liwan.helpdesk.request.type']._liwan_save(self.company, 'issue', {'team_id': self.type_team.id})
        self.assertEqual(self.routed(), self.type_team)
        self.assertEqual(self.routed(type='feedback'), self.team, 'another type keeps the intake team')

    def test_an_archived_team_is_skipped(self):
        self.env['liwan.helpdesk.request.type']._liwan_save(self.company, 'issue', {'team_id': self.type_team.id})
        self.intake.team_id = self.team
        self.type_team.active = False
        self.assertEqual(self.routed(), self.team)

    def test_a_ticket_without_any_team_is_refused(self):
        self.settings.default_team_id = False
        before = self.env['helpdesk.ticket'].search_count([])
        response = self.call()
        self.assertEqual((response.status_code, response.json()['code'], response.json()['field']),
                         (422, 'invalid', 'team_id'))
        self.assertEqual(self.env['helpdesk.ticket'].search_count([]), before)

    def test_the_intake_category_and_priority_apply(self):
        category = self.env['helpdesk.ticket.category'].create({'name': 'Product requests'})
        self.intake.write({'team_id': self.team.id, 'category_id': category.id, 'priority': '2'})
        ticket = self.opened(self.call())
        self.assertEqual((ticket.category_id, ticket.priority), (category, '2'))


@tagged('post_install', '-at_install', 'liwan')
class IntakeAccessTest(IntakeCase):
    """What the machine identity of the keys may do on its own ACL rows."""

    def as_machine(self, model):
        return self.env[model].with_user(self.machine).with_context(
            allowed_company_ids=[self.company.id],
            **{AUTH_CONTEXT: IntegrationAuth(OK, self.key.id, self.company.id, customer_id=self.customer.id, scope=SCOPE)},
        )

    def values(self):
        return {
            'type': 'issue', 'subject': 'S', 'body': 'B', 'name': 'N', 'email': 'n@c.test', 'login': 'n', 'page': '/p',
        }

    def open_ticket(self):
        """A ticket opened by the machine identity itself, the way the route does."""
        intake = self.as_machine(INTAKE_MODEL).browse(self.intake.id)
        request_type = self.as_machine('liwan.helpdesk.request.type')._liwan_for(self.company, 'issue')
        return intake._liwan_open_ticket(self.customer, request_type, self.values())

    def test_the_identity_opens_a_ticket_and_reads_it_back(self):
        ticket = self.open_ticket()
        self.assertTrue(ticket.number)
        self.assertEqual(self.as_machine('helpdesk.ticket').search([('id', '=', ticket.id)]), ticket)

    def test_the_identity_changes_and_deletes_nothing(self):
        ticket = self.open_ticket()
        intake = self.as_machine(INTAKE_MODEL).browse(self.intake.id)
        refused = (
            lambda: ticket.write({'name': 'Changed'}),
            ticket.unlink,
            lambda: intake.write({'name': 'Changed'}),
            intake.unlink,
            lambda: self.as_machine(INTAKE_MODEL).create({'name': 'New', 'company_id': self.company.id}),
            lambda: self.as_machine('liwan.helpdesk.settings').browse(self.settings.id).write({'visibility': 'all'}),
            lambda: self.as_machine('liwan.helpdesk.request.type').create({
                'company_id': self.company.id, 'code': 'issue', 'next_step_ar': 'a', 'next_step_en': 'b'}),
            lambda: self.team.with_user(self.machine).write({'name': 'Changed'}),
            lambda: self.customer.with_user(self.machine).write({'name': 'Changed'}),
            lambda: self.as_machine('res.partner').create({'name': 'New contact'}),
            self.customer.with_user(self.machine).unlink,
        )
        for index, action in enumerate(refused):
            with self.subTest(index), self.assertRaises(AccessError):
                action()

    def test_the_identity_reads_no_ticket_it_did_not_open(self):
        mine = self.open_ticket()
        theirs = self.env['helpdesk.ticket'].create({
            'name': 'Agent ticket', 'description': '<p>x</p>', 'company_id': self.company.id, 'team_id': self.team.id,
        })
        found = self.as_machine('helpdesk.ticket').search([])
        self.assertEqual(found & (mine | theirs), mine)
        with self.assertRaises(AccessError):
            theirs.with_user(self.machine).read(['name'])

    def test_the_identity_reads_no_other_company_and_no_user_data(self):
        other_company = self.env['res.company'].create(company_values(self.env, 'Machine other company'))
        foreign = self.env['res.partner'].create({'name': 'Foreign Co', 'company_id': other_company.id})
        partners = self.as_machine('res.partner')
        self.assertIn(self.customer, partners.search([]))
        self.assertNotIn(foreign, partners.search([]))
        for model in ('res.users', 'helpdesk.ticket.tag', 'helpdesk.ticket.channel'):
            with self.subTest(model), self.assertRaises(AccessError):
                self.as_machine(model).search([])

    def test_a_key_manager_lists_the_intakes_without_the_desk_capability(self):
        role = self.env['liwan.access.role'].create({
            'key': 'intake_key_manager', 'name_ar': 'مدير المفاتيح', 'name_en': 'Key manager', 'type': 'custom',
            'permission_ids': [Command.set(self.env['liwan.access.permission'].search(
                [('key', 'in', ['integrations.read', 'integrations.manage'])]).ids)],
        })
        key_manager = new_test_user(
            self.env, login='intake_key_manager', password='intake_key_manager_pass_123', name='Key manager',
            groups='liwan_core.group_employee',
        )
        self.env['liwan.access.service']._liwan_replace_assignments(
            key_manager, [{'role_id': role.id, 'company_id': self.company.id}],
        )
        registry = self.env['liwan.integration.registry'].with_user(key_manager)
        options = registry._liwan_key_binding_options(SCOPE)
        self.assertIn({'id': self.intake.id, 'name': 'Product'}, options)
        self.intake.active = False
        archived = registry._liwan_key_binding_options(SCOPE)
        self.assertNotIn(self.intake.id, [item['id'] for item in archived])


@tagged('post_install', '-at_install', 'liwan')
class IntakeSharedCustomerTest(IntakeCase):
    """One explicitly selected shared party, never an arbitrary contact or a second key's party."""

    def as_key_manager(self):
        """Sign in as a holder of the two integrations capabilities and nothing else."""
        role = self.env['liwan.access.role'].create({
            'key': 'scoped_key_manager', 'name_ar': 'مدير المفاتيح', 'name_en': 'Key manager', 'type': 'custom',
            'permission_ids': [Command.set(self.env['liwan.access.permission'].search(
                [('key', 'in', ['integrations.read', 'integrations.manage'])]).ids)],
        })
        manager = new_test_user(self.env, login='scoped_key_manager', password='scoped_key_manager_pass_123', groups='liwan_core.group_employee')
        self.env['liwan.access.service']._liwan_replace_assignments(manager, [{'role_id': role.id, 'company_id': self.company.id}])
        self.as_user(manager)

    def test_a_bound_key_finds_no_other_contact_of_its_own_company(self):
        neighbour = self.register('Same company neighbour', self.company)
        both = self.customer | neighbour

        def found(scope):
            auth = IntegrationAuth(OK, self.key.id, self.company.id, customer_id=self.customer.id, scope=scope)
            partners = self.env['res.partner'].with_user(self.machine).with_context(
                allowed_company_ids=[self.company.id], **{AUTH_CONTEXT: auth},
            )
            return partners.search([('id', 'in', both.ids)])

        self.assertEqual(found(SCOPE).ids, self.customer.ids)
        self.assertEqual(set(found('crm.leads.create').ids), set(both.ids))

    def test_the_record_rule_and_the_helper_accept_the_same_customers(self):
        other_company = self.env['res.company'].create(company_values(self.env, 'Agreement other company'))
        candidates = {}
        for registered, owner, active in itertools.product((True, False), ('company', 'shared', 'other'), (True, False)):
            company = {'company': self.company, 'shared': None, 'other': other_company}[owner]
            name = f'Agreement {registered} {owner} {active}'
            partner = self.register(name, company) if registered else self.env['res.partner'].create({
                'name': name, 'company_id': company.id if company else False,
            })
            partner.active = active
            candidates[registered, owner, active] = partner
        ids = [partner.id for partner in candidates.values()]
        every_partner = self.env['res.partner'].with_context(active_test=False)
        helper = self.env['liwan.integration.registry']._liwan_key_customer_domain(self.company)
        accepted = every_partner.search(helper & Domain('id', 'in', ids))
        self.assertEqual(
            {case for case, partner in candidates.items() if partner in accepted},
            {(True, 'company', True), (True, 'shared', True)},
        )
        for case, partner in candidates.items():
            auth = IntegrationAuth(OK, self.key.id, self.company.id, customer_id=partner.id, scope=SCOPE)
            found = every_partner.with_user(self.machine).with_context(
                allowed_company_ids=[self.company.id], **{AUTH_CONTEXT: auth},
            ).search([('id', 'in', ids)])
            with self.subTest(case):
                self.assertEqual(found.ids, (partner & accepted).ids)

    def test_canary_stock_rules_still_know_nothing_of_the_key(self):
        """Fails once stock evaluates or caches a rule with the request's context: then drop our two overrides."""
        rules = self.env['ir.rule'].with_user(self.machine).with_context(
            allowed_company_ids=[self.company.id], **{AUTH_CONTEXT: IntegrationAuth(REFUSED)},
        )
        stock = IrRule._eval_context(rules)
        self.assertEqual(set(stock), {'user', 'company_ids', 'company_id'})
        self.assertNotIn(AUTH_CONTEXT, stock['user'].env.context)
        self.assertEqual(IrRule._compute_domain_keys(rules), ['allowed_company_ids'])

    def test_shared_party_is_selected_and_used_without_access_to_others(self):
        first, second = self.register('Shared first'), self.register('Shared second')
        key, value = self.make_key(customer=first)
        self.assertEqual(self.opened(self.call(value=value)).partner_id, first)
        self.make_key(customer=second)
        partners = self.env['res.partner'].with_user(self.machine).with_context(
            allowed_company_ids=[self.company.id],
            **{AUTH_CONTEXT: IntegrationAuth(OK, key.id, self.company.id, customer_id=first.id, scope=SCOPE)},
        )
        self.assertEqual(partners.search([('id', 'in', (first | second).ids)]).ids, first.ids)
        other = partners.with_context(**{AUTH_CONTEXT: IntegrationAuth(
            OK, key.id, self.company.id, customer_id=second.id, scope=SCOPE,
        )})
        self.assertEqual(other.search([('id', 'in', (first | second).ids)]).ids, second.ids)
        self.assertFalse(partners.with_context(**{AUTH_CONTEXT: {'customer_id': second.id, 'outcome': OK}}).search([
            ('id', 'in', (first | second).ids),
        ]))
        self.assertEqual(self.call(request_body(customer_id=second.id), value=value).status_code, 422)

    def test_shared_private_or_archived_contacts_and_foreign_company_are_rejected(self):
        foreign_company = self.env['res.company'].create(company_values(self.env, 'Foreign binding company'))
        for values in (
            {'company_id': False},
            {'company_id': self.company.id},
            {'company_id': False, 'liwan_party': True, 'active': False},
            {'company_id': foreign_company.id, 'liwan_party': True},
        ):
            customer = self.env['res.partner'].create({'name': 'Unavailable binding', **values})
            with self.subTest(values), self.assertRaises(ValidationError), self.env.cr.savepoint():
                self.make_key(customer=customer)

    def test_archiving_disabling_and_rotation_revoke_the_shared_customer_key(self):
        customer = self.register('Shared revocable')
        key, value = self.make_key(customer=customer)
        baseline = self.answer(self.call(key=False))
        key.active = False
        self.assertEqual(self.answer(self.call(value=value)), baseline)
        key.active = True
        replacement = key._liwan_rotate()
        self.assertEqual(self.answer(self.call(value=value)), baseline)
        self.assertEqual(self.call(value=replacement).status_code, 201)
        customer.active = False
        self.assertEqual(self.answer(self.call(value=replacement)), baseline)

    def test_customer_binding_decision_rejects_forgery_company_and_scope_mismatch(self):
        good = IntegrationAuth(OK, self.key.id, self.company.id, customer_id=self.customer.id, scope=SCOPE)
        args = {'uid': self.machine.id, 'machine_uid': self.machine.id, 'company_ids': [self.company.id]}
        self.assertEqual(customer_binding(good, **args), (self.company.id, self.customer.id))
        for auth in (None, {'outcome': OK, 'customer_id': self.customer.id}, IntegrationAuth(REFUSED),
                     IntegrationAuth(OK, self.key.id, self.company.id, customer_id=self.customer.id, scope='crm.leads.create')):
            self.assertEqual(customer_binding(auth, **args), (0, 0))
        self.assertEqual(customer_binding(good, **{**args, 'uid': self.env.uid}), (0, 0))
        self.assertEqual(customer_binding(good, **{**args, 'company_ids': [self.company.id + 100]}), (0, 0))

    def test_scoped_picker_is_manager_only_and_lists_no_private_foreign_or_archived_contacts(self):
        shared = self.register('Picker shared')
        local = self.register('Picker local', self.company)
        private = self.env['res.partner'].create({'name': 'Picker private', 'company_id': False})
        unregistered = self.env['res.partner'].create({'name': 'Picker unregistered', 'company_id': self.company.id})
        archived = self.env['res.partner'].create({'name': 'Picker archived', 'company_id': False, 'liwan_party': True, 'active': False})
        other_company = self.env['res.company'].create(company_values(self.env, 'Picker foreign company'))
        foreign = self.env['res.partner'].create({'name': 'Picker foreign', 'company_id': other_company.id, 'liwan_party': True})
        self.as_key_manager()
        response = self.api('GET', CUSTOMER_OPTIONS + '?q=Picker')
        self.assertEqual(response.status_code, 200, response.text)
        ids = {item['id'] for item in response.json()['items']}
        self.assertEqual(ids & set((shared | local | private | unregistered | archived | foreign).ids), set((shared | local).ids))
        self.assertEqual(self.api('GET', '/api/v1/customers/pick').status_code, 403)
        payload = {'name': 'Shared API key', 'kind': 'secret', 'scopes': [SCOPE],
                   'bound_record': {'model': INTAKE_MODEL, 'id': self.intake.id}, 'customer_id': shared.id}
        for customer in (shared, local):
            created = self.api('POST', '/api/v1/integrations/keys', json={**payload, 'customer_id': customer.id})
            self.assertEqual(created.status_code, 201, created.text)
            self.assertEqual(created.json()['key']['customer'], {'id': customer.id, 'name': customer.name})
        for customer in (private, unregistered, archived, foreign):
            with self.subTest(customer.name):
                refused = self.api('POST', '/api/v1/integrations/keys', json={**payload, 'customer_id': customer.id})
                self.assertEqual((refused.status_code, refused.json().get('field')), (422, 'customer_id'), refused.text)
        set_feature(self, 'helpdesk.enabled', False)
        self.assertEqual(self.api('GET', CUSTOMER_OPTIONS).status_code, 404)

    def test_the_picker_total_counts_every_match_of_a_capped_list(self):
        count = CUSTOMER_OPTIONS_LIMIT + 5
        self.env['res.partner'].create([
            {'name': f'Capped picker {index}', 'company_id': self.company.id, 'liwan_party': True} for index in range(count)
        ])
        self.as_key_manager()
        body = self.api('GET', CUSTOMER_OPTIONS + '?q=Capped picker').json()
        self.assertEqual((len(body['items']), body['total']), (CUSTOMER_OPTIONS_LIMIT, count))
