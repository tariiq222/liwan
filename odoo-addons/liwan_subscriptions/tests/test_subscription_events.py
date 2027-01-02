# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The outbound events of a subscription: exactly one per revision, each with the snapshot of its own moment."""
import json
from datetime import timedelta
from unittest.mock import patch

from odoo.tests import tagged

from .common import SubscriptionEventsCase, shape_problems
from odoo.addons.liwan_subscriptions.serializers.snapshot import dump_snapshot


@tagged('post_install', '-at_install', 'liwan')
class TestSubscriptionEvents(SubscriptionEventsCase):

    def make_dressed(self, **kwargs):
        return self.make(party=self.dress(self.new_party('Rowad Trading')), **kwargs)

    def revisions(self, subscription):
        return [(item['type'], item['data']['revision']) for item in self.events(subscription)]

    def test_creation_emits_one_created_event_with_the_snapshot_of_the_first_revision(self):
        subscription = self.make_dressed(cycle='yearly')
        events = self.events(subscription)
        self.assertEqual([item['type'] for item in events], ['subscription.created'])
        data = events[0]['data']
        self.assertEqual((data['id'], data['revision'], data['status'], data['delivery_state']), (subscription.id, 1, 'founding', 'pending'))
        self.assertEqual(data, dump_snapshot(subscription))
        self.assertEqual(data['updated_at'], '2027-01-10T09:00:00Z')

    def test_the_snapshot_has_the_shape_of_the_contract_fixtures(self):
        subscription = self.make_dressed(cycle='yearly')
        created = self.events(subscription)[0]['data']
        self.assertEqual(shape_problems(created, self.fixture('subscription.created')['data']), [])
        self.assertEqual(created['customer'], {'id': subscription.partner_id.id, 'external_ref': 'CUST-0318'})
        self.assertEqual(created['company_profile'], {
            'name': 'Rowad Trading', 'legal_name': None, 'tax_number': '300000000000003', 'commercial_registration': '1010000000',
            'address': {'street': 'King Fahd Road 100', 'city': 'Riyadh', 'postal_code': '12211', 'country_code': 'SA'},
            'phone': '+966500000001', 'email': subscription.partner_id.email, 'logo_url': None,
        })
        self.assertEqual(created['admin'], {'name': 'Sara', 'login': 'sara@rowad.example.sa'})
        self.assertEqual(created['lines'], [
            {'product_code': 'APP-CRM', 'quantity': 5, 'free_until': None},
            {'product_code': 'APP-HELPDESK', 'quantity': 5, 'free_until': None},
        ])
        self.assertIsNone(created['customer_portal_url'])
        subscription._liwan_end('over')
        ended = self.events(subscription)[-1]['data']
        self.assertEqual(shape_problems(ended, self.fixture('subscription.ended')['data']), [])

    def test_the_snapshot_with_an_address_has_the_shape_of_the_fixture_that_carries_one(self):
        subscription = self.make_dressed(cycle='yearly', workspace_slug='rowad')
        subscription._liwan_edit({'admin_name': 'Mona'}, 'handover')
        updated = self.events(subscription)[-1]['data']
        self.assertEqual(shape_problems(updated, self.fixture('subscription.updated')['data']), [])

    def test_the_customer_portal_address_comes_from_the_hook(self):
        self.patch(type(self.env['liwan.subscription']), '_liwan_customer_portal_url', lambda record: 'https://billing.example.sa/t/abc')
        subscription = self.make()
        self.assertEqual(self.events(subscription)[0]['data']['customer_portal_url'], 'https://billing.example.sa/t/abc')

    def test_a_customer_without_an_address_has_a_null_address(self):
        subscription = self.make()
        self.assertIsNone(self.events(subscription)[0]['data']['company_profile']['address'])

    def test_each_change_of_a_snapshot_field_is_one_updated_event_with_its_own_revision(self):
        subscription = self.make()
        subscription._liwan_edit({'admin_name': 'Mona', 'external_ref': 'EXT-9'}, 'handover')
        subscription._liwan_set_founding_end(self.day(20), 'later')
        self.assertEqual(self.revisions(subscription), [('subscription.created', 1), ('subscription.updated', 2), ('subscription.updated', 3)])
        second, third = (item['data'] for item in self.events(subscription)[1:])
        self.assertEqual((second['admin']['name'], second['external_ref']), ('Mona', 'EXT-9'))
        self.assertEqual((third['founding_ends_on'], third['admin']['name']), (str(self.day(20)), 'Mona'))
        self.assertEqual(subscription.revision, 3)

    def test_a_write_that_changes_nothing_emits_nothing(self):
        subscription = self.make()
        subscription._liwan_write({'admin_name': subscription.admin_name})
        self.assertEqual(self.revisions(subscription), [('subscription.created', 1)])

    def test_the_lines_and_the_cycle_each_emit_once(self):
        subscription = self.make()
        subscription._liwan_set_lines([
            {'product_id': self.crm.id, 'quantity': 7}, {'product_id': self.desk.id, 'quantity': 5},
        ], 'more seats', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines())
        subscription._liwan_change_cycle('yearly', {self.crm.id: 1000.0, self.desk.id: 400.0}, 'prepay')
        self.assertEqual(self.revisions(subscription), [('subscription.created', 1), ('subscription.updated', 2), ('subscription.updated', 3)])
        lines = self.events(subscription)[1]['data']['lines']
        self.assertEqual([(line['product_code'], line['quantity']) for line in lines], [('APP-CRM', 7), ('APP-HELPDESK', 5)])
        self.assertEqual(self.events(subscription)[2]['data']['cycle'], 'yearly')

    def test_a_price_alone_bumps_nothing_and_emits_nothing(self):
        subscription = self.make()
        subscription._liwan_set_lines([
            {'product_id': self.crm.id, 'quantity': 5, 'unit_price': 99.0}, {'product_id': self.desk.id, 'quantity': 5},
        ], 'discount', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines())
        self.assertEqual(self.revisions(subscription), [('subscription.created', 1)])

    def test_the_payment_and_the_end_are_typed(self):
        subscription = self.make()
        self.today = subscription.founding_ends_on
        self.assertEqual(self.pay(subscription), 'applied')
        self.assertEqual(subscription.status, 'active')
        subscription._liwan_end('customer left')
        events = self.events(subscription)
        self.assertEqual([item['type'] for item in events], ['subscription.created', 'subscription.updated', 'subscription.ended'])
        self.assertEqual([item['data']['revision'] for item in events], [1, 2, 3])
        ended = events[-1]['data']
        self.assertEqual((ended['status'], ended['renewal_date']), ('ended', None))
        self.assertEqual(ended['covered_until'], str(subscription.paid_until))

    def test_ending_by_the_timers_emits_the_ended_event_once(self):
        subscription = self.make()
        self.today = subscription.founding_ends_on
        subscription._liwan_settle_timers()
        self.today = subscription.grace_ends_on + timedelta(days=1)
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.status, 'suspended')
        self.today = subscription.suspension_ends_on + timedelta(days=1)
        subscription._liwan_settle_timers()
        events = self.events(subscription)
        types = [item['type'] for item in events]
        self.assertEqual((types.count('subscription.ended'), types[-1]), (1, 'subscription.ended'))
        revisions = [item['data']['revision'] for item in events]
        self.assertEqual(revisions, list(range(1, len(revisions) + 1)))

    def test_a_customer_edit_emits_one_update_per_subscription_ended_ones_included(self):
        party = self.new_party()
        ended = self.make(party=party)
        ended._liwan_end('over')
        self.settings.write({'one_live_per_customer': False})
        live = self.make(party=party)
        party.write({'name': 'Renamed Trading'})
        self.assertEqual(self.revisions(live), [('subscription.created', 1), ('subscription.updated', 2)])
        self.assertEqual(
            self.revisions(ended), [('subscription.created', 1), ('subscription.ended', 2), ('subscription.updated', 3)],
        )
        self.assertEqual(self.events(ended)[-1]['data']['company_profile']['name'], 'Renamed Trading')
        self.assertEqual(self.events(ended)[-1]['data'], dump_snapshot(ended))

    def test_a_product_code_change_updates_an_ended_subscription(self):
        subscription = self.make()
        subscription._liwan_end('over')
        self.crm.product_variant_id.write({'default_code': 'APP-CRM-3'})
        events = self.events(subscription)
        self.assertEqual([item['type'] for item in events][-1], 'subscription.updated')
        self.assertEqual(events[-1]['data']['lines'][0]['product_code'], 'APP-CRM-3')

    def erasable(self):
        """Two ended subscriptions of one fully dressed customer, and every personal value they carried."""
        party = self.dress(self.new_party('Rowad Trading'))
        first = self.make(party=party)
        first._liwan_end('over')
        self.settings.write({'one_live_per_customer': False})
        second = self.make(party=party, admin_login='huda@rowad.example.sa', admin_name='Huda Admin')
        second._liwan_end('over')
        originals = (
            'Rowad Trading', '300000000000003', '1010000000', 'King Fahd Road 100', 'Riyadh', '12211', 'CUST-0318',
            party.email, '+966500000001', 'Sara', 'sara@rowad.example.sa', 'Huda Admin', 'huda@rowad.example.sa',
        )
        return party, first | second, originals

    def assert_erased_events(self, subscriptions, before, originals):
        during = self.events()[before:]
        self.assertEqual(sorted(item['data']['id'] for item in during), subscriptions.ids)
        for item in during:
            body = json.dumps(item['data'], ensure_ascii=False)
            self.assertEqual([value for value in originals if value in body], [])
            self.assertIsNone(item['data']['company_profile']['address'])
        for subscription in subscriptions:
            self.assertEqual(self.events(subscription)[-1]['type'], 'subscription.updated')
            self.assertEqual(self.events(subscription)[-1]['data']['revision'], subscription.revision)

    def test_an_erase_emits_one_event_per_subscription_and_none_carries_an_old_value(self):
        party, subscriptions, originals = self.erasable()
        before = len(self.events())
        self.env['liwan.customers.privacy.hooks']._liwan_subject_erase(party)
        self.assert_erased_events(subscriptions, before, originals)

    def test_the_whole_erase_of_the_privacy_service_is_held_too(self):
        party, subscriptions, originals = self.erasable()
        service = self.env['liwan.customers.privacy.service']
        preview = service._liwan_erase_preview(party.id)
        before = len(self.events())
        service._liwan_erase(party.id, preview['token'], party.name, 'the customer asked')
        self.assertEqual(party.name.startswith('Rowad'), False)
        self.assert_erased_events(subscriptions, before, originals)
        for subscription in subscriptions:
            self.assertEqual(self.events(subscription)[-1]['data'], dump_snapshot(subscription))

    def test_a_failed_erase_releases_the_hold_and_emits_nothing(self):
        party, subscriptions, _originals = self.erasable()
        model = type(self.env['liwan.subscription'])
        before = len(self.events())

        def fail(record, vals):
            raise ZeroDivisionError

        with patch.object(model, 'write', fail), self.assertRaises(ZeroDivisionError), self.env.cr.savepoint():
            self.env['liwan.customers.privacy.hooks']._liwan_subject_erase(party)
        self.env.invalidate_all()
        self.assertEqual(self.events()[before:], [])
        party.write({'name': 'Renamed after the failure'})
        self.assertEqual(len(self.events()[before:]), len(subscriptions))

    def test_a_customer_field_the_snapshot_does_not_carry_emits_nothing(self):
        subscription = self.make()
        subscription.partner_id.write({'comment': 'a note'})
        self.assertEqual(self.revisions(subscription), [('subscription.created', 1)])

    def test_a_product_code_change_emits_for_the_subscriptions_that_use_it(self):
        subscription = self.make()
        self.crm.product_variant_id.write({'default_code': 'APP-CRM-2'})
        events = self.events(subscription)
        self.assertEqual([item['data']['revision'] for item in events], [1, 2])
        self.assertEqual(events[-1]['data']['lines'][0]['product_code'], 'APP-CRM-2')

    def test_a_transaction_that_bumps_twice_emits_two_events_with_consecutive_revisions(self):
        subscription = self.make()
        subscription._liwan_edit({'admin_name': 'Mona'}, 'first')
        subscription._liwan_edit({'admin_name': 'Huda'}, 'second')
        events = self.events(subscription)
        self.assertEqual([item['data']['revision'] for item in events], [1, 2, 3])
        self.assertEqual([item['data']['admin']['name'] for item in events], ['Sara', 'Mona', 'Huda'])
        self.assertEqual(dump_snapshot(subscription)['admin']['name'], 'Huda')

    def test_a_rolled_back_change_emits_nothing_and_leaves_no_sequence_gap(self):
        subscription = self.make()
        before = self.events()
        with self.assertRaises(ZeroDivisionError), self.env.cr.savepoint():
            subscription._liwan_edit({'admin_name': 'Mona'}, 'x')
            raise ZeroDivisionError
        subscription.invalidate_recordset()
        self.assertEqual((subscription.revision, subscription.admin_name), (1, 'Sara'))
        self.assertEqual(self.events(), before)
        subscription._liwan_edit({'admin_name': 'Huda'}, 'again')
        sequences = [item['sequence'] for item in self.events()]
        self.assertEqual(sequences, list(range(sequences[0], sequences[0] + len(sequences))))

    def test_a_refused_change_emits_nothing(self):
        subscription = self.make()
        self.refused(lambda: subscription._liwan_edit({'customer_id': self.new_party().id}, 'x'), 409, 'conflict', reason='customer_fixed')
        self.assertEqual(self.revisions(subscription), [('subscription.created', 1)])

    def test_updated_at_is_the_moment_of_the_bump(self):
        subscription = self.make()
        self.moment = self.MOMENT + timedelta(hours=1, minutes=5, seconds=7)
        subscription._liwan_edit({'admin_name': 'Mona'}, 'later')
        self.assertEqual(self.events(subscription)[-1]['data']['updated_at'], '2027-01-10T10:05:07Z')
        self.assertEqual(subscription.revised_at, self.moment)

    def test_nothing_is_stored_when_no_endpoint_receives_the_type(self):
        self.env['liwan.integration.endpoint'].search([]).write({'event_types': ['subscription.ended']})
        subscription = self.make()
        subscription._liwan_edit({'admin_name': 'Mona'}, 'x')
        self.assertEqual(self.events(subscription), [])
        subscription._liwan_end('over')
        self.assertEqual([item['type'] for item in self.events(subscription)], ['subscription.ended'])

    def test_the_event_types_and_key_scopes_are_registered(self):
        registry = self.env['liwan.integration.registry']
        types = registry._liwan_event_type_map()
        for name in self.TYPES:
            self.assertEqual((types[name]['owner'], types[name]['feature']), ('liwan_subscriptions', 'subscriptions.enabled'))
        scopes = registry._liwan_key_scope_map()
        for name in ('subscriptions.read', 'subscriptions.delivery.write', 'subscriptions.usage.write', 'subscriptions.founding.execute'):
            self.assertEqual((scopes[name]['owner'], scopes[name]['binding_model'], scopes[name]['browser_safe']), ('liwan_subscriptions', None, False))
