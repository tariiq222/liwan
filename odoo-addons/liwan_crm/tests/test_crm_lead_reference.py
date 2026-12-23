# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The lead reference of integration keys, and the intakes a lead keeps for it."""
from datetime import timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import AccessError, ConcurrencyError, ValidationError
from odoo.tests import new_test_user, tagged
from odoo.tools import mute_logger

from .common import LiwanCrmCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_crm.serializers.reference import parse_reference_body
from odoo.addons.liwan_integrations_sa.models.constants import INTEGRATION_USER

LEADS = '/api/v1/integration/crm/leads'
CREATE_SCOPE = 'crm.leads.create'
REFERENCE_SCOPE = 'crm.leads.reference.write'


def utc_time(**delta):
    return (fields.Datetime.now() + timedelta(**delta)).strftime('%Y-%m-%dT%H:%M:%SZ')


def reference_body(**values):
    return {
        'kind': 'trial', 'id': 'a1b2c3', 'title': 'Trial workspace', 'state': 'active', 'reported_at': utc_time(minutes=-10),
        **values,
    }


@tagged('post_install', '-at_install', 'liwan')
class TestCrmLeadReference(LiwanCrmCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.machine = cls.env.ref(INTEGRATION_USER)
        cls.source = cls.env.ref('liwan_crm.source_website')
        cls.set_settings(distribution_mode='manual')

    def setUp(self):
        super().setUp()
        # The routes of this addon were defined after the routing map may have been built.
        self.env.registry.clear_cache('routing')
        self.intake = self.make_intake(name='Site intake')
        self.key, self.value = self.make_key(self.intake)

    # --- fixtures ---

    def make_intake(self, company=None, **values):
        company = company or self.company
        values = {'name': 'Intake', 'mode': 'server', 'source_id': self.source.id, **values}
        return self.env['crm.lead.intake'].with_company(company).create({'company_id': company.id, **values})

    def make_key(self, intake, company=None, scopes=(CREATE_SCOPE, REFERENCE_SCOPE)):
        return self.env['liwan.integration.key'].with_company(company or self.company)._liwan_create_key({
            'name': 'Intake key', 'kind': 'secret', 'scopes': list(scopes),
            'bound_model': 'crm.lead.intake', 'bound_res_id': intake.id,
        })

    def key_headers(self, value):
        return {'Content-Type': 'application/json', 'Authorization': f'Bearer {value}'}

    def post_intake_lead(self, value=None, **body):
        body = {'name': 'Visitor One', 'email': 'visitor@acme-corp.com', **body}
        response = self.url_open(LEADS, json=body, headers=self.key_headers(value or self.value), method='POST')
        self.assertEqual(response.status_code, 202, response.text)
        return self.env['crm.lead'].browse(response.json()['lead_id'])

    def put_reference(self, lead_id, body=None, value=None):
        return self.url_open(
            f'{LEADS}/{lead_id}/reference', json=reference_body() if body is None else body,
            headers=self.key_headers(value or self.value), method='PUT',
        )

    def assert_applied(self, response, applied=True):
        self.assertEqual((response.status_code, response.json()), (200, {'applied': applied}), response.text)

    def references_of(self, lead):
        self.env.invalidate_all()
        return self.env['liwan.crm.lead.reference'].search([('lead_id', '=', lead.id)])

    def machine_leads(self):
        return self.env['crm.lead'].with_user(self.machine).with_company(self.company).with_context(active_test=False)

    # --- the write ---

    def test_a_reference_is_stored_and_read_on_the_opportunity(self):
        lead = self.post_intake_lead()
        expires = utc_time(hours=24)
        reported = utc_time(minutes=-10)
        self.assert_applied(self.put_reference(lead.id, reference_body(
            detail='Ready', url='https://trial.example.com/w/1', expires_at=expires, reported_at=reported)))
        self.assert_applied(self.put_reference(lead.id, reference_body(kind='audit', id='7', title='Audit', state='pending')))
        answer = self.as_manager().api('GET', f'/api/v1/crm/opportunities/{lead.id}')
        self.assertEqual(answer.status_code, 200, answer.text)
        first, second = answer.json()['references']
        self.assertEqual((first['kind'], first['detail'], first['url'], first['expires_at']), ('audit', None, None, None))
        self.assertEqual(second, {
            'kind': 'trial', 'id': 'a1b2c3', 'title': 'Trial workspace', 'state': 'active', 'detail': 'Ready',
            'url': 'https://trial.example.com/w/1', 'expires_at': expires, 'reported_at': reported,
        })
        listed = self.api('GET', '/api/v1/crm/opportunities').json()['items']
        row = next(item for item in listed if item['id'] == lead.id)
        self.assertEqual([item['kind'] for item in row['references']], ['audit', 'trial'])

    def test_the_same_kind_again_replaces_the_reference_in_place(self):
        lead = self.post_intake_lead()
        self.assert_applied(self.put_reference(lead.id, reference_body(
            detail='Preparing', url='http://trial.example.com', expires_at=utc_time(hours=1), state='pending')))
        first = self.references_of(lead)
        self.assert_applied(self.put_reference(lead.id, reference_body(
            id='next', title='Next trial', state='ended', detail=None, reported_at=utc_time(minutes=-5))))
        again = self.references_of(lead)
        self.assertEqual(again, first)
        self.assertEqual((again.external_id, again.title, again.state), ('next', 'Next trial', 'ended'))
        self.assertFalse(again.detail)
        self.assertFalse(again.url)
        self.assertFalse(again.expires_at)

    def test_an_older_or_equal_report_changes_nothing(self):
        lead = self.post_intake_lead()
        stored = utc_time(minutes=-10)
        self.assert_applied(self.put_reference(lead.id, reference_body(reported_at=stored)))
        for reported_at in (stored, utc_time(minutes=-20)):
            with self.subTest(reported_at=reported_at):
                self.assert_applied(self.put_reference(lead.id, reference_body(
                    title='Late', state='failed', reported_at=reported_at)), applied=False)
        reference = self.references_of(lead)
        self.assertEqual((reference.title, reference.state), ('Trial workspace', 'active'))

    def test_a_report_more_than_five_minutes_ahead_is_refused(self):
        lead = self.post_intake_lead()
        refused = self.put_reference(lead.id, reference_body(reported_at=utc_time(seconds=330)))
        self.assertEqual((refused.status_code, refused.json()['field']), (422, 'reported_at'), refused.text)
        self.assertFalse(self.references_of(lead))
        self.assert_applied(self.put_reference(lead.id, reference_body(reported_at=utc_time(seconds=240))))

    def test_the_body_is_validated_with_the_field_named(self):
        lead = self.post_intake_lead()
        cases = (
            ({'kind': ''}, 'kind'), ({'kind': 'k' * 65}, 'kind'), ({'id': None}, 'id'), ({'id': 'i' * 129}, 'id'),
            ({'title': ' '}, 'title'), ({'title': 't' * 201}, 'title'), ({'state': 'done'}, 'state'),
            ({'detail': 'd' * 501}, 'detail'), ({'detail': 'two\nlines'}, 'detail'),
            ({'url': 'javascript:alert(1)'}, 'url'), ({'url': 'data:text/html,x'}, 'url'), ({'url': 'ftp://acme.test'}, 'url'),
            ({'url': 'https:acme.test'}, 'url'), ({'url': '//acme.test'}, 'url'), ({'url': 'https://acme test'}, 'url'),
            ({'url': 'https://' + 'a' * 2050}, 'url'),
            ({'url': 'https://acme.test:abc/'}, 'url'), ({'url': 'https://acme.test:70000/'}, 'url'),
            ({'title': 'a\x00b'}, 'title'), ({'detail': 'a\x00b'}, 'detail'), ({'url': 'https://acme.test/\x00'}, 'url'),
            ({'kind': ['trial']}, 'kind'), ({'id': 7}, 'id'), ({'title': {'ar': 'x'}}, 'title'), ({'detail': 1}, 'detail'),
            ({'url': True}, 'url'), ({'state': 1}, 'state'), ({'reported_at': 1}, 'reported_at'),
            ({'lead_id': lead.id}, 'lead_id'),
            ({'expires_at': ''}, 'expires_at'), ({'expires_at': '2030-02-30T00:00:00Z'}, 'expires_at'),
            ({'reported_at': None}, 'reported_at'), ({'reported_at': '2030-01-01T00:00:00+03:00'}, 'reported_at'),
            ({'extra': 1}, 'extra'),
        )
        for values, field in cases:
            with self.subTest(values=values):
                response = self.put_reference(lead.id, reference_body(**values))
                self.assertEqual((response.status_code, response.json()['field']), (422, field), response.text)
        self.assertFalse(self.references_of(lead))

    @mute_logger('odoo.sql_db')
    def test_a_first_write_that_loses_the_race_is_replayed(self):
        lead = self.post_intake_lead()
        references = self.env['liwan.crm.lead.reference']
        references._liwan_report(lead, parse_reference_body(reference_body()))
        model, original = type(references), type(references).search
        missed = []

        def miss_once(records, *args, **kwargs):
            if not missed:
                missed.append(True)
                return records.browse()
            return original(records, *args, **kwargs)

        with patch.object(model, 'search', miss_once), self.assertRaises(ConcurrencyError):
            references._liwan_report(lead, parse_reference_body(reference_body()))
        missed.clear()
        with patch.object(model, 'search', miss_once):
            response = self.put_reference(lead.id, reference_body(state='ended', reported_at=utc_time(minutes=-1)))
        self.assert_applied(response)
        self.assertEqual(self.references_of(lead).mapped('state'), ['ended'])

    # --- who may write ---

    def test_every_refusal_is_the_same_404_and_stores_nothing(self):
        lead = self.post_intake_lead()
        manual = self.make_lead(self.agent, contact_name='Manual')
        other_intake = self.make_intake(name='Other intake')
        other_lead = self.post_intake_lead(self.make_key(other_intake)[1], email='other@acme-corp.com')
        foreign_intake = self.make_intake(self.other_company, name='Foreign intake')
        _foreign_key, foreign_value = self.make_key(foreign_intake, company=self.other_company)
        foreign_lead = self.post_intake_lead(foreign_value, email='foreign@acme-corp.com')
        _create_only, create_only_value = self.make_key(self.intake, scopes=(CREATE_SCOPE,))
        disabled, disabled_value = self.make_key(self.intake)
        disabled.active = False
        archived_intake = self.make_intake(name='Archived intake')
        archived_value = self.make_key(archived_intake)[1]
        archived_lead = self.post_intake_lead(archived_value, email='archived@acme-corp.com')
        archived_intake.active = False
        deleted_intake = self.make_intake(name='Deleted intake')
        deleted_value = self.make_key(deleted_intake)[1]
        deleted_intake.unlink()
        answers = [
            self.put_reference(999999999),
            self.put_reference(manual.id),
            self.put_reference(other_lead.id),
            self.put_reference(foreign_lead.id),
            self.put_reference(lead.id, value=foreign_value),
            self.put_reference(lead.id, value=create_only_value),
            self.put_reference(lead.id, value=disabled_value),
            self.put_reference(archived_lead.id, value=archived_value),
            self.put_reference(lead.id, value=deleted_value),
            self.put_reference(lead.id, value='liwan_sk_' + 'A' * 43),
            self.put_reference(manual.id, {'extra': 1}),
        ]
        set_probe_feature(self, key='crm.enabled', enabled=False)
        answers.append(self.put_reference(lead.id))
        self.assertEqual({(answer.status_code, answer.text) for answer in answers}, {(404, answers[0].text)})
        self.assertFalse(self.env['liwan.crm.lead.reference'].search([]))

    def test_a_rotated_key_value_gets_the_single_404(self):
        lead = self.post_intake_lead()
        rotated = self.key._liwan_rotate()
        self.assertEqual(self.put_reference(lead.id).status_code, 404)
        self.assertFalse(self.references_of(lead))
        self.assert_applied(self.put_reference(lead.id, value=rotated))

    def test_the_reference_scope_is_bound_to_an_intake_and_never_publishable(self):
        registry = self.env['liwan.integration.registry']
        scope = registry._liwan_key_scope_map()[REFERENCE_SCOPE]
        self.assertEqual(
            (scope['owner'], scope['feature'], scope['browser_safe'], scope['binding_model'], scope['needs_customer']),
            ('liwan_crm', 'crm.enabled', False, 'crm.lead.intake', False),
        )
        options = registry.with_company(self.company)._liwan_key_binding_options(REFERENCE_SCOPE)
        self.assertIn(self.intake.id, [option['id'] for option in options])
        values = {'name': 'Reference key', 'kind': 'secret', 'scopes': [REFERENCE_SCOPE]}
        with self.assertRaises(ValidationError):
            self.env['liwan.integration.key']._liwan_create_key(values)
        with self.assertRaises(ValidationError):
            self.env['liwan.integration.key']._liwan_create_key({
                **values, 'kind': 'publishable', 'allowed_origins': ['https://forms.example.com'],
                'bound_model': 'crm.lead.intake', 'bound_res_id': self.intake.id,
            })

    # --- the intakes a lead keeps ---

    def test_a_match_keeps_the_intake_adds_its_tags_and_lets_its_key_write(self):
        own, extra, shared = self.env['crm.tag'].create([{'name': 'Own'}, {'name': 'Extra'}, {'name': 'Shared'}])
        self.intake.tag_ids = [Command.set((own + shared).ids)]
        quote = self.make_intake(
            name='Quote intake', source_id=self.env.ref('liwan_crm.source_phone').id,
            tag_ids=[Command.set((extra + shared).ids)],
        )
        quote_value = self.make_key(quote)[1]
        lead = self.post_intake_lead()
        self.assertEqual(self.put_reference(lead.id, value=quote_value).status_code, 404)
        for index in range(2):
            self.assertEqual(self.post_intake_lead(quote_value, name='Another Name', message=f'Quote {index}'), lead)
        self.assertEqual(self.post_intake_lead(), lead)
        self.env.invalidate_all()
        self.assertEqual(lead.liwan_intake_id, self.intake)
        self.assertEqual(lead.liwan_matched_intake_ids, quote)
        self.assertEqual(lead.tag_ids, own + shared + extra)
        self.assertEqual((lead.contact_name, lead.source_id), ('Visitor One', self.source))
        self.assert_applied(self.put_reference(lead.id, value=quote_value))
        self.assert_applied(self.put_reference(lead.id, reference_body(reported_at=utc_time())))

    def test_a_lead_made_in_the_product_is_writable_once_an_intake_matched_it(self):
        lead = self.make_lead(self.agent, contact_name='Manual', email_from='visitor@acme-corp.com')
        self.assertEqual(self.put_reference(lead.id).status_code, 404)
        self.assertEqual(self.post_intake_lead(), lead)
        self.assertEqual(lead.liwan_matched_intake_ids, self.intake)
        self.assert_applied(self.put_reference(lead.id))

    # --- closed leads and the machine identity ---

    def test_a_won_or_lost_lead_of_the_intake_still_takes_a_reference(self):
        won = self.post_intake_lead()
        lost = self.post_intake_lead(email='second@acme-corp.com')
        won.action_set_won()
        lost.action_set_lost()
        self.assertEqual((won.won_status, lost.won_status, lost.active), ('won', 'lost', False))
        for lead in (won, lost):
            with self.subTest(status=lead.won_status):
                self.assert_applied(self.put_reference(lead.id))
                self.assertTrue(self.machine_leads().search([('id', '=', lead.id)]))
                with self.assertRaises(AccessError):
                    lead.with_user(self.machine).with_company(self.company).write({'contact_name': 'Changed'})
        answer = self.as_manager().api('GET', f'/api/v1/crm/opportunities/{lost.id}')
        self.assertEqual([item['kind'] for item in answer.json()['references']], ['trial'])

    def test_the_machine_identity_does_not_read_a_closed_lead_no_intake_touched(self):
        lead = self.make_lead(self.agent, contact_name='Manual')
        self.assertTrue(self.machine_leads().search([('id', '=', lead.id)]))
        lead.action_set_won()
        self.assertFalse(self.machine_leads().search([('id', '=', lead.id)]))
        with self.assertRaises(AccessError):
            self.machine_leads().browse(lead.id).read(['contact_name'])

    # --- visibility and isolation ---

    def test_users_read_a_reference_where_they_read_the_lead_and_never_write_it(self):
        lead = self.post_intake_lead()
        lead.user_id = self.agent
        self.assert_applied(self.put_reference(lead.id))
        reference = self.references_of(lead)
        domain = [('lead_id', '=', lead.id)]
        references = self.env['liwan.crm.lead.reference']
        self.assertEqual(references.with_user(self.agent).search(domain), reference)
        self.assertEqual(references.with_user(self.manager).search(domain), reference)
        self.assertFalse(references.with_user(self.agent2).search(domain))
        with self.assertRaises(AccessError):
            references.with_user(self.outsider).search(domain)
        for operation in ('write', 'create', 'unlink'):
            self.assertFalse(reference.with_user(self.manager).has_access(operation), operation)
        lead.action_set_lost()
        self.assertEqual(references.with_user(self.agent).search(domain), reference)

    def test_the_machine_identity_stays_in_its_company_and_deletes_nothing(self):
        lead = self.post_intake_lead()
        self.assert_applied(self.put_reference(lead.id))
        foreign_lead = self.make_lead(company=self.other_company, contact_name='Foreign')
        values = parse_reference_body(reference_body())
        foreign = self.env['liwan.crm.lead.reference'].create({**values, 'lead_id': foreign_lead.id})
        self.assertEqual(foreign.company_id, self.other_company)
        machine = self.env['liwan.crm.lead.reference'].with_user(self.machine).with_company(self.company)
        self.assertEqual(machine.search([]), self.references_of(lead))
        with self.assertRaises(AccessError):
            machine.create({**values, 'kind': 'audit', 'lead_id': foreign_lead.id})
        self.assertFalse(self.references_of(lead).with_user(self.machine).has_access('unlink'))

    # --- after a privacy erase ---

    def make_customer(self, name, number, **values):
        return self.env['liwan.customers.service']._liwan_create({
            'name': name, 'phone': f'+9665012300{number:02d}', **values,
        })

    def erase(self, customer):
        admin = new_test_user(
            self.env, login=f'ref_eraser_{customer.id}', name='Eraser', groups='liwan_core.group_employee',
        )
        self.env['liwan.access.service']._liwan_replace_assignments(admin, [
            {'role_id': self.env.ref(xmlid).id, 'company_id': self.company.id}
            for xmlid in ('liwan_core.role_system_admin', 'liwan_crm.role_crm_manager')
        ])
        service = self.env['liwan.customers.privacy.service'].with_user(admin)
        token = service._liwan_erase_preview(customer.id)['token']
        service._liwan_erase(customer.id, token, customer.name, 'Customer request')
        self.env.invalidate_all()

    def test_a_lead_of_an_erased_customer_takes_no_key_write(self):
        person = self.make_customer('Erased Person', 10)
        group = self.make_customer('Erased Group', 11, is_company=True)
        contact = self.make_customer('Erased Contact', 12, parent_id=group.id)
        live = self.make_customer('Live Person', 13)
        leads = {
            label: self.post_intake_lead(email=f'{label}@acme-corp.com')
            for label in ('person', 'contact', 'live', 'unlinked')
        }
        for label, customer in (('person', person), ('contact', contact), ('live', live)):
            # With the company: an unassigned lead otherwise takes it from its new customer, which is shared.
            leads[label].write({'partner_id': customer.id, 'company_id': self.company.id})
        leads['contact'].action_set_lost()
        self.assert_applied(self.put_reference(leads['person'].id))
        self.erase(person)
        self.erase(group)
        for label in ('person', 'contact'):
            with self.subTest(erased=label):
                lead = leads[label]
                answers = [
                    self.put_reference(lead.id, reference_body(title='Erased Person', reported_at=utc_time())),
                    self.put_reference(lead.id, {'extra': 1}),
                    self.put_reference(999999999),
                ]
                self.assertEqual({(answer.status_code, answer.text) for answer in answers}, {(404, answers[0].text)})
                self.assertFalse(self.references_of(lead))
                self.assertFalse(self.machine_leads().search([('id', '=', lead.id)]))
                self.assertEqual(lead.liwan_intake_id, self.intake)
        for label in ('live', 'unlinked'):
            with self.subTest(kept=label):
                self.assert_applied(self.put_reference(leads[label].id))

    def test_deleting_the_lead_deletes_its_references(self):
        lead = self.post_intake_lead()
        self.assert_applied(self.put_reference(lead.id))
        reference = self.references_of(lead)
        lead.unlink()
        self.assertFalse(reference.exists())
