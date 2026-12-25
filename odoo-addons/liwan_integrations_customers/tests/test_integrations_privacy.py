# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The stored outbound events in the privacy export and erase of a customer."""
import io
import json
from unittest.mock import patch

import openpyxl

from odoo.tests import tagged

from odoo.addons.liwan_api.tests.common import PROBE_FEATURE
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_customers.models.privacy_hooks import is_erased
from odoo.addons.liwan_integrations_customers.models.privacy_hooks import (
    EVENT_KEY,
    OWNER,
    RECEIVERS_KEY,
)
from odoo.addons.liwan_integrations_sa.tests.events_common import (
    INVOICE,
    PROFILE,
    EventsCase,
)
from odoo.addons.liwan_integrations_sa.tests.test_integrations_event_sender import (
    receiver_verifies,
)

NAME = 'Rawabi Trading'
REF = 'CUST-0512'
REASON = 'The customer asked'
UNREACHED = {'key': EVENT_KEY, 'owner': OWNER, 'reason': 'caller_cannot_reach_all_records'}


@tagged('post_install', '-at_install', 'liwan')
class TestIntegrationsPrivacy(EventsCase):
    """The privacy service is called as the system administrator of the events fixture."""

    def setUp(self):
        super().setUp()
        customers = self.env['liwan.customers.service']
        self.customer = customers._liwan_create({'name': NAME, 'is_company': True})
        self.customer.ref = REF
        self.contact = customers._liwan_create({'name': 'Layla Contact', 'parent_id': self.customer.id})
        # A customer of this company: the administrator's session covers it.
        (self.customer | self.contact).company_id = self.env.company
        self.endpoint, self.secret = self.make_endpoint(types=(INVOICE, PROFILE))
        self.delivered, self.failed, self.pending = (self.emit_profile(self.customer) for _index in range(3))
        self.unrelated = self.emit(INVOICE)
        self.attempt(self.dispatch_of(self.delivered, self.endpoint))
        self.fail_with('timeout')
        self.attempt(self.dispatch_of(self.failed, self.endpoint))
        self.about = self.delivered | self.failed | self.pending
        self.opened.clear()

    @property
    def service(self):
        return self.env['liwan.customers.privacy.service'].with_user(self.admin)

    def preview(self, customer=None):
        return self.service._liwan_erase_preview((customer or self.customer).id)

    def item(self, customer=None):
        return next(item for item in self.preview(customer)['items'] if item['key'] == EVENT_KEY)

    def erase(self, customer=None):
        """Preview and erase ``customer``; what the erase returned."""
        customer = (customer or self.customer).with_context(active_test=False)
        result = self.service._liwan_erase(customer.id, self.preview(customer)['token'], customer.name, REASON)
        self.env.invalidate_all()
        return result

    def rows(self, records):
        records.invalidate_recordset()
        return records.sorted('id').read()

    def assertCarriesNothingPersonal(self, *bodies):
        for body in bodies:
            self.assertEqual([value for value in (NAME, REF) if value in body], [])

    # --- the body ---

    def test_a_pending_event_is_sent_after_the_erase_without_the_values_and_with_its_id_and_sequence(self):
        self.erase()
        for event in (self.pending, self.failed):
            self.attempt(self.dispatch_of(event, self.endpoint))
        self.assertEqual(len(self.opened), 2)
        for request, event in zip(self.opened, (self.pending, self.failed)):
            sent = json.loads(request.body)
            self.assertCarriesNothingPersonal(request.body.decode())
            self.assertEqual((sent['id'], sent['sequence'], sent['type']), (event.event_uuid, event.sequence, PROFILE))
            header = request.headers['Liwan-Signature']
            self.assertTrue(receiver_verifies(self.secret, header, request.body, int(header.split(',')[0][2:])))
            self.assertEqual(self.dispatch_of(event, self.endpoint).state, 'delivered')

    def test_a_delivered_event_keeps_its_row_and_envelope_and_no_dispatch_or_log_row_changes(self):
        dispatches = self.Dispatch.search([])
        deliveries = self.Delivery.search([])
        self.assertEqual((len(dispatches), len(deliveries)), (4, 2))
        work, log = self.rows(dispatches), self.rows(deliveries)
        kept = ['event_uuid', 'event_type', 'sequence', 'occurred_at', 'company_id', 'partner_ids']
        row, before = self.delivered.read(kept), json.loads(self.delivered.body)
        self.erase()
        after = json.loads(self.delivered.body)
        self.assertEqual(self.delivered.read(kept), row)
        self.assertEqual({**after, 'data': None}, {**before, 'data': None})
        self.assertEqual(after['data'], {
            'customer': {'id': self.customer.id, 'name': 'Erased', 'ref': None}, 'plan': 'yearly', 'portal_url': None,
        })
        self.assertEqual((self.rows(dispatches), self.rows(deliveries)), (work, log))

    # --- what the preview says and the erase answers ---

    def test_the_preview_count_is_what_the_erase_returns_and_the_rows_it_redacts(self):
        untouched = self.unrelated.body
        self.assertEqual(self.item(), {'key': EVENT_KEY, 'owner': OWNER, 'action': 'erase', 'count': 3, 'complete': True})
        logged, counts = self.erase()
        self.assertEqual((counts[EVENT_KEY], logged.counts[EVENT_KEY]), (3, 3))
        self.assertEqual(self.Event.search([('redacted_at', '!=', False)]), self.about.sorted('id', reverse=True))
        self.assertCarriesNothingPersonal(*self.about.mapped('body'))
        self.assertEqual((self.unrelated.body, self.unrelated.redacted_at), (untouched, False))

    def test_the_erase_says_that_the_copies_of_the_receivers_stay(self):
        self.assertIn(RECEIVERS_KEY, self.preview()['not_covered'])

    def test_a_second_erase_changes_nothing(self):
        self.erase()
        rows = self.rows(self.about)
        self.assertEqual((self.item()['count'], self.item()['complete']), (0, True))
        self.assertEqual(self.erase(), (None, {}))
        self.assertEqual(self.rows(self.about), rows)
        hooks = self.env['liwan.customers.privacy.hooks'].with_user(self.admin)
        self.assertEqual(hooks._liwan_subject_erase(self.customer)[EVENT_KEY], 0)
        self.assertEqual(self.rows(self.about), rows)

    def test_a_failure_anywhere_in_the_erase_leaves_every_body_unchanged(self):
        """Inside the hooks before the redaction, and after all of them."""
        rows = self.rows(self.about)
        for model, method in (('liwan.customers.service', '_liwan_write'), ('liwan.customers.privacy.service', '_liwan_log')):
            token = self.preview()['token']
            with self.subTest(method=method), patch.object(type(self.env[model]), method, side_effect=ZeroDivisionError), \
                    self.assertRaises(ZeroDivisionError), self.env.cr.savepoint():
                self.service._liwan_erase(self.customer.id, token, NAME, REASON)
            self.env.invalidate_all()
            self.assertEqual(self.rows(self.about), rows)
            self.assertEqual((self.customer.name, self.customer.ref), (NAME, REF))

    def test_an_event_that_is_being_sent_answers_409_conflict_on_the_route(self):
        self.patch(type(self.env['liwan.customers.service']), '_liwan_customers_feature_keys', lambda model: (PROBE_FEATURE,))
        self.assertTrue(self.dispatch_of(self.pending, self.endpoint)._liwan_claim())
        self.login(self.admin)
        privacy = f'/api/v1/customers/{self.customer.id}/privacy'
        preview = self.api('POST', f'{privacy}/erase-preview')
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertError(self.api('POST', f'{privacy}/erase', {
            'token': preview.json()['token'], 'confirmation': NAME, 'reason': REASON,
        }), 409, 'conflict')
        self.env.invalidate_all()
        self.assertEqual((self.customer.name, any(self.about.mapped('redacted_at'))), (NAME, False))

    # --- whose event it is ---

    def test_erasing_a_contact_leaves_the_events_of_its_company(self):
        rows = self.rows(self.about)
        self.assertEqual(self.item(self.contact)['count'], 0)
        _logged, counts = self.erase(self.contact)
        self.assertEqual(counts[EVENT_KEY], 0)
        self.assertEqual(self.rows(self.about), rows)
        self.assertEqual(self.erase()[1][EVENT_KEY], 3)

    def test_erasing_a_company_redacts_the_events_of_its_contacts(self):
        event = self.emit_profile(self.contact)
        self.assertEqual(self.erase()[1][EVENT_KEY], 4)
        self.assertNotIn('Layla', event.body)

    def test_an_event_about_two_customers_is_redacted_whole_with_the_first_one(self):
        other = self.env['liwan.customers.service']._liwan_create({'name': 'Second Customer'})
        other.company_id = self.env.company
        event = self.emit_profile(self.customer)
        event.partner_ids |= other
        self.erase(other)
        self.assertTrue(event.redacted_at)
        self.assertCarriesNothingPersonal(event.body)
        self.assertEqual((self.item()['count'], self.item()['complete']), (3, True))

    def test_a_merged_contact_leaves_its_events_to_the_survivor_whose_erase_redacts_them(self):
        """Stock merge repoints the links of the source and then deletes it."""
        source = self.env['liwan.customers.service']._liwan_create({'name': 'Rawabi Duplicate', 'is_company': True})
        source.ref = 'CUST-0999'
        source.company_id = self.env.company
        own, shared = self.emit_profile(source), self.emit_profile(source)
        shared.partner_ids |= self.customer
        self.env.flush_all()
        self.env['base.partner.merge.automatic.wizard']._merge((source | self.customer).ids, self.customer)
        self.env.invalidate_all()
        self.assertFalse(source.exists())
        for event in own | shared:
            self.assertEqual((event.partner_ids, event.redacted_at), (self.customer, False))
            self.assertIn('CUST-0999', event.body)
        self.assertEqual((self.item()['count'], self.item()['complete']), (5, True))
        self.assertEqual(self.erase()[1][EVENT_KEY], 5)
        for event in own | shared:
            self.assertTrue(event.redacted_at)
            self.assertNotIn('Rawabi Duplicate', event.body)
            self.assertNotIn('CUST-0999', event.body)

    # --- the reach of the caller ---

    def assert_refused_and_unchanged(self, unreached):
        rows = self.rows(self.about)
        token = self.preview()['token']
        with self.assertRaises(LiwanAccessRule) as caught, self.env.cr.savepoint():
            self.service._liwan_erase(self.customer.id, token, NAME, REASON)
        self.assertEqual((caught.exception.status, caught.exception.code), (409, 'erase_incomplete'))
        self.assertIn(unreached, caught.exception.details['incomplete'])
        self.env.invalidate_all()
        self.assertEqual(self.rows(self.about), rows)
        self.assertFalse(is_erased(self.customer))
        self.assertFalse(self.env['liwan.customers.privacy.request'].search([('partner_id', '=', self.customer.id)]))

    def test_an_event_of_a_company_the_caller_cannot_reach_refuses_the_erase(self):
        other = self.env['res.company'].create({'name': 'Events company B'})
        self.make_endpoint(types=(PROFILE,), company=other)
        hidden = self.emit_profile(self.customer, company=other)
        body = hidden.body
        self.assertEqual((self.item()['count'], self.item()['complete']), (3, False))
        self.assertIn(UNREACHED, self.preview()['incomplete'])
        self.assert_refused_and_unchanged(UNREACHED)
        self.assertEqual(hidden.body, body)

    def test_a_caller_who_reads_the_events_but_cannot_write_them_is_refused_before_any_write(self):
        self.env['ir.rule'].create({
            'name': 'privacy test: block event writes',
            'model_id': self.env['ir.model']._get_id('liwan.integration.event'),
            'domain_force': '[(0, "=", 1)]',
            'perm_read': False, 'perm_write': True, 'perm_create': False, 'perm_unlink': False,
        })
        self.assertEqual(self.preview()['incomplete'], [])
        self.assert_refused_and_unchanged(UNREACHED)

    # --- the export ---

    def test_the_export_lists_the_events_without_their_bodies(self):
        self.pending._liwan_redact()
        content, _filename, logged = self.service._liwan_export(self.customer.id, 'Access request')
        header, *rows = openpyxl.load_workbook(io.BytesIO(content))['Integration events'].values
        self.assertEqual(header, ('id', 'type', 'date', 'customer_id', 'redacted'))
        self.assertEqual({row[0]: (row[1], row[3], bool(row[4])) for row in rows}, {
            event.event_uuid: (PROFILE, self.customer.id, event == self.pending) for event in self.about
        })
        self.assertEqual(logged.counts[EVENT_KEY], 3)
        self.assertCarriesNothingPersonal(json.dumps(rows, default=str))
