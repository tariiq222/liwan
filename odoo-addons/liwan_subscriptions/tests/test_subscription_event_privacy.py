# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The stored subscription events and the erase of their customer, for new events and for those stored before the link."""
import importlib.util
import json
from pathlib import Path

from odoo import Command
from odoo.tests import tagged

from .common import SubscriptionEventsCase
from odoo.addons.liwan_customers.models.privacy_hooks import is_erased
from odoo.addons.liwan_integrations_sa.models.integration_event import without_personal

LINK = Path(__file__).resolve().parents[1] / 'migrations' / '19.0.1.2.0' / 'post-link-subscription-events.py'
EVENT_KEY = 'integration_events'
PORTAL = 'https://billing.example.sa/t/portal-token-1'


@tagged('post_install', '-at_install', 'liwan')
class TestSubscriptionEventPrivacy(SubscriptionEventsCase):

    def setUp(self):
        super().setUp()
        # The portal address goes with the erase of the portal's own token; here only the stored copies are looked at.
        self.portal = PORTAL
        self.patch(type(self.env['liwan.subscription']), '_liwan_customer_portal_url', lambda record: self.portal)
        self.party = self.dress(self.new_party('Rowad Trading'))
        self.subscription = self.make(party=self.party, external_ref='SUB-9')
        self.subscription._liwan_edit({'admin_name': 'Huda Admin'}, 'handover')
        self.subscription._liwan_end('over')
        self.originals = (
            'Rowad Trading', '300000000000003', '1010000000', 'King Fahd Road 100', 'Riyadh', '12211', 'CUST-0318',
            self.party.email, '+966500000001', 'Sara', 'sara@rowad.example.sa', 'Huda Admin', PORTAL,
        )

    @property
    def service(self):
        return self.env['liwan.customers.privacy.service']

    def stored(self):
        return self.env['liwan.integration.event'].search([('company_id', '=', self.company.id)], order='sequence')

    def erase(self):
        """``(preview count, returned counts)`` of the whole erase."""
        self.portal = None
        preview = self.service._liwan_erase_preview(self.party.id)
        self.assertEqual(preview['incomplete'], [])
        _logged, counts = self.service._liwan_erase(self.party.id, preview['token'], self.party.name, 'the customer asked')
        self.env.invalidate_all()
        return next(item['count'] for item in preview['items'] if item['key'] == EVENT_KEY), counts

    def assertNothingPersonal(self, events):  # noqa: N802
        for event in events:
            self.assertEqual([value for value in self.originals if value in event.body], [], event.event_type)

    def migrate(self, version='19.0.1.1.0'):
        spec = importlib.util.spec_from_file_location('link_subscription_events', LINK)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.env.flush_all()
        module.migrate(self.env.cr, version)
        self.env.invalidate_all()

    def unlink_from_customer(self, events):
        """``events`` as a version before the link stored them."""
        events.write({'partner_ids': [Command.clear()], 'redacted_at': False})

    def test_every_event_names_the_customer_of_the_subscription(self):
        events = self.stored()
        self.assertEqual(events.mapped('event_type'), ['subscription.created', 'subscription.updated', 'subscription.ended'])
        for event in events:
            self.assertEqual(event.partner_ids, self.party)

    def test_an_erase_redacts_the_stored_events_and_the_one_it_emits_carries_placeholders_only(self):
        before = self.stored()
        envelopes = [json.loads(event.body) for event in before]
        previewed, counts = self.erase()
        redacted = self.stored().filtered('redacted_at')
        self.assertEqual((previewed, counts[EVENT_KEY], redacted), (3, 3, before))
        self.assertNothingPersonal(before)
        for event, envelope in zip(before, envelopes):
            data = envelope['data']
            self.assertEqual(json.loads(event.body), {**envelope, 'data': {
                **data, 'customer': {'id': self.party.id, 'external_ref': None}, 'admin': {'name': 'Erased', 'login': 'erased'},
                'company_profile': {**dict.fromkeys(data['company_profile']), 'name': 'Erased'}, 'customer_portal_url': None,
            }})
            self.assertEqual(data['external_ref'], 'SUB-9', 'the reference of the subscription is not personal and stays')
        # The revision hold tells the erase in one newer event, after the hooks returned.
        newer = self.stored() - before
        self.assertEqual((newer.event_type, newer.partner_ids, newer.redacted_at), ('subscription.updated', self.party, False))
        self.assertGreater(newer.sequence, max(before.mapped('sequence')))
        self.assertNothingPersonal(newer)
        self.assertEqual(json.loads(newer.body)['data']['admin'], {
            'name': f'Erased {self.subscription.id}', 'login': f'erased-{self.subscription.id}',
        })

    def test_a_second_erase_changes_nothing(self):
        self.erase()
        fields = ['body', 'redacted_at', 'partner_ids', 'write_date']
        rows = self.stored().read(fields)
        token = self.service._liwan_erase_preview(self.party.id)['token']
        self.assertEqual(self.service._liwan_erase(self.party.id, token, self.party.name, 'again'), (None, {}))
        self.assertEqual(self.stored().read(fields), rows)

    def test_the_redacted_contract_fixtures_are_what_the_registered_template_makes(self):
        """The contracts package proves that these fixtures parse."""
        types = self.env['liwan.integration.registry']._liwan_event_type_map()
        for name in self.TYPES:
            with self.subTest(type=name):
                event, redacted = self.fixture(name), self.fixture(f'redacted/{name}')
                self.assertEqual({**event, 'data': without_personal(event['data'], types[name]['personal'])}, redacted)

    def test_the_upgrade_links_the_old_events_to_the_customer_they_name(self):
        events = self.stored()
        bodies = events.mapped('body')
        self.unlink_from_customer(events)
        self.migrate()
        for event in events:
            self.assertEqual((event.partner_ids, event.redacted_at), (self.party, False))
        self.assertEqual(events.mapped('body'), bodies)
        self.assertEqual(self.erase()[1][EVENT_KEY], 3)
        self.assertNothingPersonal(events)

    def test_the_upgrade_redacts_the_events_of_a_customer_that_is_gone_or_already_erased(self):
        events = self.stored()
        orphan, *rest = events
        bodies = events.mapped('body')
        self.erase()
        self.assertTrue(is_erased(self.party))
        for event, body in zip(events, bodies):
            event.body = body
        envelope = json.loads(orphan.body)
        envelope['data']['customer']['id'] = self.env['res.partner'].with_context(active_test=False).search(
            [], order='id desc', limit=1).id + 1_000_000
        orphan.body = json.dumps(envelope, ensure_ascii=False)
        self.unlink_from_customer(events)
        self.migrate()
        self.assertFalse(orphan.partner_ids)
        for event in rest:
            self.assertEqual(event.partner_ids, self.party)
        self.assertTrue(all(event.redacted_at for event in events))
        self.assertNothingPersonal(events)

    def test_the_upgrade_is_idempotent_and_does_nothing_on_a_new_database(self):
        events = self.stored()
        self.unlink_from_customer(events)
        fields = ['body', 'partner_ids', 'redacted_at', 'write_date']
        untouched = events.read(fields)
        self.migrate(version=None)
        self.assertEqual(events.read(fields), untouched)
        self.migrate()
        rows = events.read(fields)
        self.assertNotEqual(rows, untouched)
        self.migrate()
        self.assertEqual(events.read(fields), rows)
