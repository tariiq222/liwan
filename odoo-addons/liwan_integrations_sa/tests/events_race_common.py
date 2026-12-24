# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The races between an erase and the emitters and deliveries of an event, on real database cursors.

``EventRaceMixin`` holds the tests: this addon runs them on its own three steps, and the bridge with the customers service
on the whole erase of a customer.
"""
import base64
import ipaddress
import json
import os
from unittest.mock import patch
from uuid import uuid4

from psycopg2.errors import SerializationFailure

from odoo import SUPERUSER_ID, api
from odoo.exceptions import ValidationError
from odoo.tools import mute_logger

from .events_common import PUBLIC_ADDRESS, URL
from .test_integrations_event_sender import receiver_verifies
from odoo.addons.liwan_core.models import secret_box
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_integrations_sa.models.constants import FEATURE

TYPE = 'test_events.race.customer'
COUNTER = 'SELECT last_sequence FROM liwan_integration_event_counter WHERE company_id = %s'


class EventRaceMixin:
    """A committed customer, a committed endpoint that receives its events and a company without a sequence counter yet;
    all of it is removed after each test. Used with ``TransactionCase``: the HTTP harness would share one cursor."""
    # Odoo skips the tests a case inherits unless it says so.
    allow_inherited_tests_method = True

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        key = base64.urlsafe_b64encode(os.urandom(32)).decode()
        key_patch = patch.dict(os.environ, {secret_box.KEYS_ENV: f'k1:{key}', secret_box.KEY_ID_ENV: 'k1'})
        key_patch.start()
        cls.addClassCleanup(key_patch.stop)

    def setUp(self):
        super().setUp()
        self.assertTrue(self.env.cr.dbname.startswith('liwan_scratch_'), 'committed fixtures require a scratch database')
        # The features are opened here and not in the tenant profile: a committed policy would outlive the test.
        service = type(self.env['liwan.entitlement.service'])
        self.patch(service, '_liwan_feature_included', lambda model, key: True)
        self.patch(service, '_liwan_may_act_outward', lambda model: True)
        self.patch(type(self.env['liwan.integration.registry']), '_liwan_event_type_definitions', lambda model: (
            {'type': TYPE, 'owner': 'liwan_integrations_sa', 'feature': FEATURE, 'personal': {'customer_ref': None}},
        ))
        self.opened, self.answers = [], []
        webhook = type(self.env['liwan.integration.webhook'])
        self.patch(webhook, '_liwan_resolve', lambda model, host, port: [ipaddress.ip_address(PUBLIC_ADDRESS)])
        self.patch(webhook, '_liwan_open', self.fake_open)
        self.company_id = self.env.ref('base.main_company').id
        self.customer_ref = f'RACE-{uuid4().hex[:12]}'
        self.commit_fixtures()

    def fake_open(self, request):
        self.opened.append(request)
        return self.answers.pop(0) if self.answers else 200

    def environment(self, cursor):
        return api.Environment(cursor, SUPERUSER_ID, {'allowed_company_ids': [self.company_id]})

    def partner_values(self):
        return {'name': f'Race customer {self.customer_ref}', 'ref': self.customer_ref}

    def commit_fixtures(self):
        with self.registry.cursor() as cursor:
            env = self.environment(cursor)
            cursor.execute(COUNTER, [self.company_id])
            self.counter = cursor.fetchone()
            cursor.execute('DELETE FROM liwan_integration_event_counter WHERE company_id = %s', [self.company_id])
            self.last_trigger = env['ir.cron.trigger'].search([], order='id desc', limit=1).id
            self.partner_id = env['res.partner'].create(self.partner_values()).id
            endpoint, self.secret = env['liwan.integration.endpoint']._liwan_create_endpoint({
                'name': f'Race {self.customer_ref}', 'url': URL, 'event_types': [TYPE],
            })
            self.endpoint_id = endpoint.id
        self.addCleanup(self.discard_fixtures)

    def discard_fixtures(self):
        with self.registry.cursor() as cursor:
            env = self.environment(cursor)
            self.stored(env).unlink()
            env['liwan.integration.endpoint'].browse(self.endpoint_id).unlink()
            self.partner(env).unlink()
            env['ir.cron.trigger'].search([('id', '>', self.last_trigger)]).unlink()
            cursor.execute('DELETE FROM liwan_integration_event_counter WHERE company_id = %s', [self.company_id])
            if self.counter:
                cursor.execute(
                    'INSERT INTO liwan_integration_event_counter (company_id, last_sequence) VALUES (%s, %s)',
                    [self.company_id, self.counter[0]],
                )

    # --- the two sides ---

    def partner(self, env):
        return env['res.partner'].browse(self.partner_id)

    def stored(self, env):
        return env['liwan.integration.event'].search([('event_type', '=', TYPE)], order='sequence')

    def restore_customer(self, env):
        self.partner(env).write({'active': True, **self.partner_values()})

    def emit(self, env):
        partner = self.partner(env)
        return env['liwan.integration.event']._liwan_emit(TYPE, {'customer_ref': partner.ref or None}, partner)

    def erase(self, env):
        """The erase as the integrations service sees it; the bridge replaces this by the erase of the customer."""
        partner = self.partner(env)
        events = env['liwan.integration.event'].search([('partner_ids', 'in', partner.ids)])
        env['liwan.integration.event']._liwan_serialize_emitters()
        env['liwan.integration.dispatch']._liwan_serialize_deliveries(events)
        partner.ref = False
        events._liwan_redact()

    def committed(self, action):
        """Run ``action(env)`` in a transaction of its own and commit it."""
        with self.registry.cursor() as cursor:
            return action(self.environment(cursor))

    def bodies(self):
        return self.committed(lambda env: self.stored(env).mapped('body'))

    def assertRedacted(self, count):  # noqa: N802
        """``count`` events are stored and none holds the old reference."""
        bodies = self.bodies()
        self.assertEqual([json.loads(body)['data'] for body in bodies], [{'customer_ref': None}] * count)
        self.assertNotIn(self.customer_ref, ''.join(bodies))

    def dispatch(self, env):
        return env['liwan.integration.dispatch'].search([('endpoint_id', '=', self.endpoint_id)])

    def attempt(self, env):
        dispatch = self.dispatch(env)
        dispatch._liwan_attempt_due(dispatch.next_attempt_at)

    # --- an emit that overlaps the erase ---

    def test_an_emitter_that_read_the_customer_before_the_erase_cannot_store_the_old_value(self):
        """Twice: for a company that never emitted (no counter row yet) and for one that did."""
        for emitted in (0, 1):
            with self.subTest(events_before_the_erase=emitted):
                with self.registry.cursor() as emitting:
                    env = self.environment(emitting)
                    self.assertEqual(self.partner(env).ref, self.customer_ref)  # opens the emitter's snapshot
                    self.committed(self.erase)
                    with mute_logger('odoo.sql_db'), self.assertRaises(SerializationFailure):
                        self.emit(env)
                    emitting.rollback()
                    self.emit(env)
                self.assertRedacted(emitted + 1)
                self.committed(self.restore_customer)

    def test_an_erase_that_missed_a_newer_event_fails_and_its_retry_redacts_it(self):
        with self.registry.cursor() as erasing:
            env = self.environment(erasing)
            self.assertFalse(self.stored(env))  # opens the snapshot of the erase
            self.committed(self.emit)
            self.assertIn(self.customer_ref, self.bodies()[0])
            with mute_logger('odoo.sql_db'), self.assertRaises(SerializationFailure):
                self.erase(env)
            erasing.rollback()
            self.erase(env)
        self.assertRedacted(1)

    # --- an attempt that overlaps the erase ---

    def claim(self, env):
        self.assertTrue(self.dispatch(env)._liwan_claim())

    def test_a_claim_taken_before_the_erase_answers_a_conflict_and_nothing_is_written(self):
        self.committed(self.emit)
        self.committed(self.claim)
        with self.registry.cursor() as erasing:
            env = self.environment(erasing)
            with self.assertRaises(LiwanAccessRule) as caught:
                self.erase(env)
            self.assertEqual((caught.exception.status, caught.exception.code), (409, 'conflict'))
            erasing.rollback()
        self.assertIn(self.customer_ref, self.bodies()[0])
        self.assertEqual(self.committed(lambda env: self.partner(env).ref), self.customer_ref)

    def test_a_claim_the_erase_cannot_see_yet_makes_it_fail_and_its_retry_answers_the_conflict(self):
        self.committed(self.emit)
        with self.registry.cursor() as erasing:
            env = self.environment(erasing)
            self.assertTrue(self.stored(env))  # opens the snapshot of the erase
            self.committed(self.claim)
            with mute_logger('odoo.sql_db'), self.assertRaises(SerializationFailure):
                self.erase(env)
            erasing.rollback()
            with self.assertRaises(LiwanAccessRule) as caught:
                self.erase(env)
            self.assertEqual(caught.exception.code, 'conflict')
            erasing.rollback()

    def test_an_attempt_that_read_the_body_before_the_erase_never_sends_it(self):
        self.committed(self.emit)
        with self.registry.cursor() as sending:
            env = self.environment(sending)
            self.assertIn(self.customer_ref, self.stored(env).body)  # opens the sender's snapshot and fills its cache
            self.committed(self.erase)
            with mute_logger('odoo.sql_db'), self.assertRaises(SerializationFailure):
                self.attempt(env)
            self.assertEqual(self.opened, [])
            sending.rollback()
            self.attempt(env)
        request, = self.opened
        self.assertEqual(json.loads(request.body)['data'], {'customer_ref': None})

    def test_no_attempt_starts_while_the_erase_is_running(self):
        self.committed(self.emit)
        with self.registry.cursor() as erasing:
            self.erase(self.environment(erasing))
            self.committed(self.attempt)
            with self.registry.cursor() as redelivering, self.assertRaises(ValidationError):
                self.dispatch(self.environment(redelivering))._liwan_redeliver()
            self.assertEqual(self.opened, [])
        self.committed(self.attempt)
        self.assertNotIn(self.customer_ref, self.opened[0].body.decode())

    def test_a_failed_attempt_is_retried_after_the_erase_with_the_redacted_body_and_a_valid_signature(self):
        self.committed(self.emit)
        self.answers = [500]
        self.committed(self.attempt)
        self.committed(self.erase)
        self.committed(self.attempt)
        first, retry = (json.loads(request.body) for request in self.opened)
        self.assertEqual((first['data'], retry['data']), ({'customer_ref': self.customer_ref}, {'customer_ref': None}))
        self.assertEqual({**first, 'data': None}, {**retry, 'data': None})
        header = self.opened[-1].headers['Liwan-Signature']
        signed_at = int(header.split(',')[0][2:])
        self.assertTrue(receiver_verifies(self.secret, header, self.opened[-1].body, signed_at))
        self.assertFalse(receiver_verifies(self.secret, header, self.opened[0].body, signed_at))
