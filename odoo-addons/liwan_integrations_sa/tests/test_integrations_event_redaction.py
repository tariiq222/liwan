# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The personal data of an event: what an emit must declare, and what a redaction replaces and leaves."""
import json
from datetime import timedelta

from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .events_common import INVOICE, PROFILE, TYPES, EventsCase
from .test_integrations_event_sender import receiver_verifies
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_integrations_sa.models.constants import CLAIM_STALE_AFTER

NAME = 'Noura Alqahtani'
REF = 'CUST-0427'
COUNTER = 'SELECT last_sequence FROM liwan_integration_event_counter WHERE company_id = %s'


class EventPrivacyCase(EventsCase):

    def setUp(self):
        super().setUp()
        self.partner = self.env['res.partner'].create({'name': NAME, 'ref': REF})

    def assertNoPersonalValue(self, text):  # noqa: N802
        self.assertEqual([value for value in (NAME, REF) if value in text], [])


@tagged('post_install', '-at_install', 'liwan')
class TestEmitDeclaration(EventPrivacyCase):

    def data(self):
        return {'customer': {'id': 1, 'name': NAME, 'ref': REF}, 'plan': 'yearly', 'portal_url': 'https://portal.example.com/x'}

    def assert_wrong_emits_are_refused(self):
        with self.assertRaises(TypeError):
            self.Event._liwan_emit(PROFILE, self.data())
        nobody = self.env['res.partner']
        without_url, without_ref = self.data(), self.data()
        del without_url['portal_url']
        del without_ref['customer']['ref']
        for case, (event_type, data, partners) in {
            'no partner': (PROFILE, self.data(), nobody),
            'none': (PROFILE, self.data(), None),
            'ids': (PROFILE, self.data(), self.partner.ids),
            'another model': (PROFILE, self.data(), self.env.user),
            'a missing key': (PROFILE, without_url, self.partner),
            'a missing nested key': (PROFILE, without_ref, self.partner),
            'a parent that is not an object': (PROFILE, {**self.data(), 'customer': None}, self.partner),
            'a partner of a type that declares nothing personal': (INVOICE, {'invoice_id': 7}, self.partner),
            'none for a type that declares nothing personal': (INVOICE, {'invoice_id': 7}, None),
        }.items():
            with self.subTest(case=case), self.assertRaises(ValidationError):
                self.Event._liwan_emit(event_type, data, partners)

    def test_an_emit_that_does_not_match_the_declaration_is_refused(self):
        self.make_endpoint(types=(INVOICE, PROFILE))
        self.assert_wrong_emits_are_refused()
        self.assertEqual(self.Event.search_count([]), 0)
        self.assertEqual(self.Event._liwan_emit(PROFILE, self.data(), self.partner).partner_ids, self.partner)

    def test_a_wrong_emit_is_refused_when_nobody_listens_and_while_the_feature_is_closed(self):
        self.assert_wrong_emits_are_refused()
        self.assertFalse(self.Event._liwan_emit(PROFILE, self.data(), self.partner))
        set_probe_feature(self, enabled=False)
        self.assert_wrong_emits_are_refused()
        self.assertFalse(self.Event._liwan_emit(PROFILE, self.data(), self.partner))

    def test_an_archived_partner_stays_linked(self):
        self.make_endpoint(types=(PROFILE,))
        event = self.emit_profile(self.partner)
        self.partner.active = False
        self.env.invalidate_all()
        self.assertEqual(event.partner_ids, self.partner)
        self.assertEqual(self.Event.search([('partner_ids', 'in', self.partner.ids)]), event)


@tagged('post_install', '-at_install', 'liwan')
class TestRedaction(EventPrivacyCase):

    def setUp(self):
        super().setUp()
        self.endpoint, self.secret = self.make_endpoint(types=(INVOICE, PROFILE))
        self.event = self.emit_profile(self.partner)
        self.dispatch = self.dispatch_of(self.event, self.endpoint)

    def test_the_personal_values_are_replaced_and_everything_else_is_kept(self):
        before = json.loads(self.event.body)
        self.assertIn(REF, self.event.body)
        kept = ['event_uuid', 'event_type', 'sequence', 'occurred_at', 'company_id', 'partner_ids']
        row = self.event.read(kept)
        self.assertEqual(self.event._liwan_redact(), self.event)
        self.env.invalidate_all()
        self.assertEqual(self.event.read(kept), row)
        self.assertTrue(self.event.redacted_at)
        self.assertNoPersonalValue(self.event.body)
        after = json.loads(self.event.body)
        self.assertEqual(list(after), list(before))
        self.assertEqual({**after, 'data': None}, {**before, 'data': None})
        self.assertEqual(after['data'], {
            'customer': {'id': self.partner.id, 'name': 'Erased', 'ref': None}, 'plan': 'yearly', 'portal_url': None,
        })

    def test_a_second_redaction_changes_nothing(self):
        self.event._liwan_redact()
        self.event.redacted_at = self.now() - timedelta(days=1)
        row = self.event.read(['body', 'redacted_at', 'write_date'])
        self.assertFalse(self.event._liwan_redact())
        self.assertEqual(self.event.read(['body', 'redacted_at', 'write_date']), row)

    def test_a_type_nobody_registers_any_more_loses_its_whole_data(self):
        registry = type(self.env['liwan.integration.registry'])
        self.patch(registry, '_liwan_event_type_definitions', lambda model: TYPES[:1])
        self.event._liwan_redact()
        envelope = json.loads(self.event.body)
        self.assertEqual((envelope['data'], envelope['type'], envelope['id']), ({}, PROFILE, self.event.event_uuid))

    def test_a_body_older_than_a_declared_path_gains_no_key(self):
        envelope = json.loads(self.event.body)
        del envelope['data']['portal_url']
        envelope['data']['customer'] = None
        self.event.body = json.dumps(envelope)
        self.event._liwan_redact()
        self.assertEqual(json.loads(self.event.body)['data'], {'customer': None, 'plan': 'yearly'})

    def test_a_manual_redeliver_of_a_delivered_event_sends_the_redacted_body(self):
        self.attempt(self.dispatch)
        self.assertEqual(self.dispatch.state, 'delivered')
        self.event._liwan_redact()
        self.assertEqual(self.dispatch._liwan_redeliver().status, 'delivered')
        first, again = self.opened
        self.assertIn(REF, first.body.decode())
        self.assertNoPersonalValue(again.body.decode())
        self.assertEqual(json.loads(again.body)['id'], json.loads(first.body)['id'])
        header = again.headers['Liwan-Signature']
        self.assertTrue(receiver_verifies(self.secret, header, again.body, int(header.split(',')[0][2:])))

    def test_a_live_claim_is_a_conflict_and_a_crashed_one_blocks_nothing(self):
        dispatches = self.Dispatch
        dispatches._liwan_serialize_deliveries(self.event)
        self.assertTrue(self.dispatch._liwan_claim(self.dispatch.next_attempt_at))
        with self.assertRaises(LiwanAccessRule) as caught:
            dispatches._liwan_serialize_deliveries(self.event)
        self.assertEqual((caught.exception.status, caught.exception.code), (409, 'conflict'))
        dispatches._liwan_serialize_deliveries(self.emit_profile(self.partner))
        self.dispatch.claimed_at = self.now() - CLAIM_STALE_AFTER - timedelta(seconds=5)
        dispatches._liwan_serialize_deliveries(self.event)
        dispatches._liwan_serialize_deliveries(self.Event)

    def test_serializing_the_emitters_moves_no_sequence_number(self):
        other = self.env['res.company'].create({'name': 'Events company B'})
        self.make_endpoint(company=other)
        self.Event.with_context(allowed_company_ids=[self.env.company.id, other.id])._liwan_serialize_emitters()
        counters = []
        for company in (self.env.company, other):
            self.env.cr.execute(COUNTER, [company.id])
            counters.append(self.env.cr.fetchone()[0])
        self.assertEqual(counters, [1, 0])
        self.assertEqual((self.emit().sequence, self.emit(company=other).sequence), (2, 1))
