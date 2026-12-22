# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The intake and request type settings routes, the ticket's intake fields and the request type list filter."""
from odoo.tests import tagged

from .common import LiwanHelpdeskCase, seed_team, set_feature
from .test_helpdesk_intake import INTAKE_MODEL, IntakeCase, request_body
from odoo.addons.liwan_helpdesk.models.helpdesk_request_type import (
    DEFAULT_NEXT_STEPS,
    REQUEST_TYPE_CODES,
)

INTAKES = '/api/v1/helpdesk/intakes'
REQUEST_TYPES = '/api/v1/helpdesk/request-types'


@tagged('post_install', '-at_install', 'liwan')
class IntakeSettingsRoutesTest(LiwanHelpdeskCase):

    def create_intake(self, **values):
        return self.api('POST', INTAKES, json={'name': 'Web product', **values})

    def test_a_manager_creates_lists_and_edits_an_intake(self):
        self.as_user(self.manager)
        category = self.env['helpdesk.ticket.category'].create({'name': 'Requests'})
        created = self.create_intake(team_id=self.team.id, category_id=category.id, priority='2')
        self.assertEqual(created.status_code, 201, created.text)
        item = created.json()
        self.assertEqual(item, {
            'id': item['id'], 'name': 'Web product', 'enabled': True, 'team': {'id': self.team.id, 'name': self.team.name},
            'category': {'id': category.id, 'name': category.name}, 'priority': '2',
        })
        bare = self.create_intake(name='Bare', enabled=False).json()
        self.assertEqual((bare['enabled'], bare['team'], bare['category'], bare['priority']), (False, None, None, None))
        listed = self.api('GET', INTAKES).json()
        self.assertEqual(listed['total'], 2)
        self.assertEqual([row['name'] for row in listed['items']], ['Bare', 'Web product'])
        edited = self.api('PATCH', f'{INTAKES}/{item["id"]}', json={'name': 'Renamed', 'team_id': None, 'enabled': False})
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual((edited.json()['name'], edited.json()['team'], edited.json()['enabled']), ('Renamed', None, False))
        intake = self.env[INTAKE_MODEL].with_context(active_test=False).browse(item['id'])
        self.assertEqual((intake.name, intake.active, intake.company_id), ('Renamed', False, self.company))
        self.assertEqual(self.api('DELETE', f'{INTAKES}/{item["id"]}').status_code, 405)

    def test_the_capabilities_decide_who_reads_and_who_writes(self):
        item = self.env[INTAKE_MODEL].create({'name': 'Existing'})
        self.as_user(self.agent)
        self.assertEqual(self.api('GET', INTAKES).status_code, 403)
        self.assertEqual(self.api('GET', REQUEST_TYPES).status_code, 403)
        self.as_user(self.requester)
        self.assertEqual(self.api('GET', INTAKES).status_code, 403)
        self.as_user(self.supervisor)
        self.assertEqual(self.api('GET', INTAKES).status_code, 200)
        self.assertEqual(self.api('GET', REQUEST_TYPES).status_code, 200)
        self.assertEqual(self.create_intake().status_code, 403)
        self.assertEqual(self.api('PATCH', f'{INTAKES}/{item.id}', json={'name': 'X'}).status_code, 403)
        self.assertEqual(self.api('PATCH', f'{REQUEST_TYPES}/issue', json={'team_id': None}).status_code, 403)
        self.as_user(self.manager)
        self.assertEqual(self.api('PATCH', f'{INTAKES}/{item.id}', json={'name': 'X'}).status_code, 200)

    def test_the_feature_gates_every_route(self):
        item = self.env[INTAKE_MODEL].create({'name': 'Existing'})
        self.as_user(self.manager)
        set_feature(self, 'helpdesk.enabled', False)
        for method, path, body in (
            ('GET', INTAKES, None), ('POST', INTAKES, {'name': 'X'}), ('PATCH', f'{INTAKES}/{item.id}', {'name': 'X'}),
            ('GET', REQUEST_TYPES, None), ('PATCH', f'{REQUEST_TYPES}/issue', {'team_id': None}),
        ):
            with self.subTest(path=path, method=method):
                self.assertIn(self.api(method, path, json=body).status_code, (403, 404))
        self.assertEqual(self.env[INTAKE_MODEL].browse(item.id).name, 'Existing')

    def test_an_intake_write_is_validated(self):
        self.as_user(self.manager)
        other_team = seed_team(self.env, self.other_company, 'Foreign team')
        for payload, field in (
            ({}, 'name'),
            ({'name': ''}, 'name'),
            ({'name': 'x' * 121}, 'name'),
            ({'name': 'a\nb'}, 'name'),
            ({'name': 'a\u202eb'}, 'name'),
            ({'name': 'a\ud800'}, 'name'),
            ({'enabled': 'yes'}, 'enabled'),
            ({'priority': '9'}, 'priority'),
            ({'team_id': 0}, 'team_id'),
            ({'team_id': 999999999}, 'team_id'),
            ({'team_id': other_team.id}, 'team_id'),
            ({'category_id': 999999999}, 'category_id'),
        ):
            with self.subTest(payload=payload):
                response = self.api('POST', INTAKES, json={'name': 'ok', **payload} if payload else {})
                self.assertEqual((response.status_code, response.json()['code'], response.json()['field']),
                                 (422, 'invalid', field), response.text)
        extra = self.api('POST', INTAKES, json={'name': 'ok', 'company_id': 1})
        self.assertEqual((extra.status_code, extra.json()['code']), (422, 'invalid'))
        self.assertFalse(self.env[INTAKE_MODEL].search([('name', 'in', ['ok', ''])]))

    def test_an_intake_of_another_company_is_not_found(self):
        foreign = self.env[INTAKE_MODEL].create({'name': 'Foreign', 'company_id': self.other_company.id})
        self.as_user(self.manager)
        self.assertEqual(self.api('PATCH', f'{INTAKES}/{foreign.id}', json={'name': 'X'}).status_code, 404)
        self.assertEqual(self.api('PATCH', f'{INTAKES}/999999999', json={'name': 'X'}).status_code, 404)
        self.assertNotIn(foreign.id, [row['id'] for row in self.api('GET', INTAKES).json()['items']])

    def test_the_request_types_are_always_the_five_with_their_defaults(self):
        self.as_user(self.supervisor)
        listed = self.api('GET', REQUEST_TYPES).json()
        self.assertEqual(listed['total'], 5)
        self.assertEqual([row['code'] for row in listed['items']], list(REQUEST_TYPE_CODES))
        for row in listed['items']:
            self.assertEqual((row['team'], row['next_step_ar'], row['next_step_en']),
                             (None, *DEFAULT_NEXT_STEPS[row['code']]))
        self.assertFalse(self.env['liwan.helpdesk.request.type'].search([]), 'reading stores nothing')

    def test_a_manager_routes_and_words_a_request_type(self):
        self.as_user(self.manager)
        response = self.api('PATCH', f'{REQUEST_TYPES}/app_trial', json={'team_id': self.team.id})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {
            'code': 'app_trial', 'team': {'id': self.team.id, 'name': self.team.name},
            'next_step_ar': DEFAULT_NEXT_STEPS['app_trial'][0], 'next_step_en': DEFAULT_NEXT_STEPS['app_trial'][1],
        })
        stored = self.env['liwan.helpdesk.request.type'].search([('code', '=', 'app_trial')])
        self.assertEqual((stored.team_id, stored.next_step_ar, stored.next_step_en), (self.team, False, False),
                         'the first change stores only the team')
        worded = self.api('PATCH', f'{REQUEST_TYPES}/app_trial', json={'next_step_en': 'We call you tomorrow'}).json()
        self.assertEqual((worded['team']['id'], worded['next_step_en']), (self.team.id, 'We call you tomorrow'))
        self.assertEqual(worded['next_step_ar'], DEFAULT_NEXT_STEPS['app_trial'][0])
        cleared = self.api('PATCH', f'{REQUEST_TYPES}/app_trial', json={'team_id': None}).json()
        self.assertEqual((cleared['team'], cleared['next_step_en']), (None, 'We call you tomorrow'))
        self.assertEqual(self.env['liwan.helpdesk.request.type'].search_count([('code', '=', 'app_trial')]), 1)
        listed = {row['code']: row for row in self.api('GET', REQUEST_TYPES).json()['items']}
        self.assertEqual(listed['app_trial']['next_step_en'], 'We call you tomorrow')
        self.assertEqual(listed['issue']['next_step_en'], DEFAULT_NEXT_STEPS['issue'][1])
        empty = self.api('PATCH', f'{REQUEST_TYPES}/feedback', json={})
        self.assertEqual(empty.status_code, 200)
        self.assertFalse(self.env['liwan.helpdesk.request.type'].search([('code', '=', 'feedback')]))

    def test_null_returns_a_next_step_to_its_default(self):
        self.as_user(self.manager)
        worded = self.api('PATCH', f'{REQUEST_TYPES}/issue', json={
            'next_step_ar': 'نص خاص', 'next_step_en': 'Our own text', 'team_id': self.team.id,
        })
        self.assertEqual((worded.json()['next_step_ar'], worded.json()['next_step_en']), ('نص خاص', 'Our own text'))
        back = self.api('PATCH', f'{REQUEST_TYPES}/issue', json={'next_step_en': None})
        self.assertEqual(back.status_code, 200, back.text)
        self.assertEqual((back.json()['next_step_ar'], back.json()['next_step_en']),
                         ('نص خاص', DEFAULT_NEXT_STEPS['issue'][1]))
        stored = self.env['liwan.helpdesk.request.type'].search([('code', '=', 'issue')])
        self.assertEqual((stored.next_step_ar, stored.next_step_en, stored.team_id), ('نص خاص', False, self.team))
        self.api('PATCH', f'{REQUEST_TYPES}/issue', json={'next_step_ar': None})
        self.assertEqual(self.api('GET', REQUEST_TYPES).json()['items'][1]['next_step_ar'], DEFAULT_NEXT_STEPS['issue'][0])
        nothing = self.api('PATCH', f'{REQUEST_TYPES}/feedback', json={'next_step_ar': None, 'team_id': None})
        self.assertEqual(nothing.status_code, 200, nothing.text)
        self.assertFalse(self.env['liwan.helpdesk.request.type'].search([('code', '=', 'feedback')]))

    def test_an_empty_body_is_a_422_not_a_500(self):
        self.as_user(self.manager)
        for method, path in (('POST', INTAKES), ('PATCH', f'{REQUEST_TYPES}/issue')):
            with self.subTest(path):
                response = self.url_open(path, data=b'', headers={'Content-Type': 'application/json'}, method=method)
                self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'), response.text)

    def test_a_request_type_write_is_validated(self):
        self.as_user(self.manager)
        other_team = seed_team(self.env, self.other_company, 'Foreign team')
        for code, payload, status, field in (
            ('question', {'team_id': None}, 404, None),
            ('issue', {'next_step_ar': ''}, 422, 'next_step_ar'),
            ('issue', {'next_step_en': 'x' * 501}, 422, 'next_step_en'),
            ('issue', {'next_step_en': 'a\u202eb'}, 422, 'next_step_en'),
            ('issue', {'next_step_ar': 'a\ud800'}, 422, 'next_step_ar'),
            ('issue', {'team_id': other_team.id}, 422, 'team_id'),
            ('issue', {'team_id': 'x'}, 422, 'team_id'),
            ('issue', {'code': 'feedback'}, 422, None),
        ):
            with self.subTest(code=code, payload=payload):
                response = self.api('PATCH', f'{REQUEST_TYPES}/{code}', json=payload)
                self.assertEqual(response.status_code, status, response.text)
                if field:
                    self.assertEqual(response.json()['field'], field)
        self.assertFalse(self.env['liwan.helpdesk.request.type'].search([]))


@tagged('post_install', '-at_install', 'liwan')
class IntakeTicketFieldsTest(IntakeCase):

    def test_the_ticket_shows_its_request_and_the_list_filters_by_type(self):
        self.opened(self.call(request_body(type='issue', subject='An issue')))
        feedback = self.opened(self.call(request_body(type='feedback', subject='A feedback')))
        self.as_user(self.agent)
        agent_ticket = self.ticket_body()
        everything = self.api('GET', '/api/v1/helpdesk/tickets?state=all').json()
        self.assertEqual(everything['total'], 3)
        feedbacks = self.api('GET', '/api/v1/helpdesk/tickets?request_type=feedback').json()
        self.assertEqual([row['id'] for row in feedbacks['items']], [feedback.id])
        self.assertEqual(feedbacks['items'][0]['request_type'], 'feedback')
        self.assertEqual(self.api('GET', '/api/v1/helpdesk/tickets?request_type=issue').json()['total'], 1)
        self.assertEqual(self.api('GET', '/api/v1/helpdesk/tickets?request_type=app_trial').json()['total'], 0)
        unknown = self.api('GET', '/api/v1/helpdesk/tickets?request_type=question')
        self.assertEqual((unknown.status_code, unknown.json()['code'], unknown.json()['field']),
                         (422, 'invalid', 'request_type'))
        detail = self.api('GET', f'/api/v1/helpdesk/tickets/{feedback.id}').json()
        self.assertEqual((detail['request_type'], detail['request_page'], detail['request_application']),
                         ('feedback', '/invoices/12', 'billing'))
        self.assertEqual(detail['request_requester'], {'name': 'Huda Ali', 'email': 'huda@customer.test', 'login': 'huda'})
        self.assertEqual(detail['requester'], {'kind': 'customer', 'id': self.customer.id, 'name': 'Customer Co'})
        plain = self.api('GET', f'/api/v1/helpdesk/tickets/{agent_ticket["id"]}').json()
        self.assertEqual((plain['request_type'], plain['request_requester'], plain['request_page']), (None, None, None))
