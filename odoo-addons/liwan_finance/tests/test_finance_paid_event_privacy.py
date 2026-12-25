# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A ``finance.invoice.paid`` event and the erase of its customer, for new events and for those stored before the link."""
import json
from pathlib import Path

from odoo import Command
from odoo.tests import tagged

from .paid_event_common import CUSTOMER_REF, PaidEventMixin
from .write_common import LiwanFinanceWriteCase
from odoo.addons.liwan_customers.models.privacy_hooks import is_erased
from odoo.addons.liwan_finance.models.invoice_paid_event import EVENT_TYPE
from odoo.addons.liwan_integrations_sa.models.integration_event import without_personal

FIXTURES = Path(__file__).resolve().parents[3] / 'packages' / 'contracts' / 'fixtures' / 'events'
LINK = '19.0.1.29.0/post-link-paid-events.py'


@tagged('post_install', '-at_install', 'liwan')
class TestFinancePaidEventPrivacy(PaidEventMixin, LiwanFinanceWriteCase):

    def paid(self, partner=None):
        """The stored event of a new paid invoice of ``partner``."""
        known = self.events()
        self.settle(self.make_move(partner=partner))
        return self.events() - known

    def invoice_of(self, event):
        return self.env['account.move'].browse(self.data_of(event)['invoice_id'])

    def erase(self, partner):
        counts = self.env['liwan.customers.privacy.hooks']._liwan_subject_erase(partner)
        self.env.invalidate_all()
        return counts

    def unlink_from_customer(self, event, **values):
        """``event`` as a version before the link stored it."""
        event.write({'partner_ids': [Command.clear()], 'redacted_at': False, **values})

    def moved_to_another_customer(self):
        """The event of an invoice announced about ``self.customer``, and the customer the invoice was given to afterwards."""
        other = self.env['res.partner'].create({'name': 'Later Customer', 'ref': 'CUST-LATER', 'liwan_party': True})
        move = self.make_move(lines=[self.line(self.crm, 1, price_unit=0)])
        event = self.only_event()
        move.button_draft()
        move.partner_id = other
        move.action_post()
        self.assertEqual(self.only_event(), event)
        self.assertEqual(move.commercial_partner_id, other)
        return event, other

    def migrate(self):
        self.run_migration(LINK, version='19.0.1.28.0')

    def test_the_event_names_the_commercial_party_whose_reference_it_carries(self):
        contact = self.env['res.partner'].create({'name': 'Buyer', 'parent_id': self.customer.id, 'ref': 'NOT-SENT'})
        event = self.paid(contact)
        self.assertEqual(event.partner_ids, self.customer)
        self.assertEqual(self.data_of(event)['customer_external_ref'], CUSTOMER_REF)

    def test_an_erase_leaves_the_paid_fact_without_the_reference(self):
        event = self.paid()
        before = json.loads(event.body)
        self.assertEqual(before['data']['customer_external_ref'], CUSTOMER_REF)
        counts = self.erase(self.customer)
        self.assertEqual((counts['integration_events'], counts['finance_paid_announcements']), (1, 1))
        self.assertFalse(self.announcements(self.invoice_of(event)))
        self.assertTrue(event.redacted_at)
        self.assertNotIn(CUSTOMER_REF, event.body)
        self.assertEqual(json.loads(event.body), {**before, 'data': {**before['data'], 'customer_external_ref': None}})

    def test_the_redacted_contract_fixture_is_what_the_registered_template_makes(self):
        """The contracts package proves that this fixture parses."""
        event, redacted = (
            json.loads((FIXTURES / folder / f'{EVENT_TYPE}.json').read_text(encoding='utf-8'))['event']
            for folder in ('', 'redacted')
        )
        personal = self.env['liwan.integration.registry']._liwan_event_type_map()[EVENT_TYPE]['personal']
        self.assertEqual({**event, 'data': without_personal(event['data'], personal)}, redacted)

    def test_the_upgrade_links_an_old_event_to_its_customer_and_an_erase_then_finds_it(self):
        contact = self.env['res.partner'].create({'name': 'Buyer', 'parent_id': self.customer.id})
        event = self.paid(contact)
        body = event.body
        self.unlink_from_customer(event)
        # An invoice paid before the announcements were stored has none.
        self.announcements(self.invoice_of(event)).unlink()
        self.migrate()
        self.assertEqual((event.partner_ids, event.redacted_at, event.body), (self.customer, False, body))
        self.erase(self.customer)
        self.assertNotIn(CUSTOMER_REF, event.body)

    def test_the_upgrade_links_the_party_of_the_announcement_when_the_invoice_names_another_one_by_now(self):
        event, other = self.moved_to_another_customer()
        self.unlink_from_customer(event)
        self.migrate()
        self.assertEqual((event.partner_ids, event.redacted_at), (self.customer, False))
        self.assertEqual(self.erase(other)['integration_events'], 0)
        self.assertEqual(self.data_of(event)['customer_external_ref'], CUSTOMER_REF)
        self.assertEqual(self.erase(self.customer)['integration_events'], 1)
        self.assertNotIn(CUSTOMER_REF, event.body)

    def test_the_upgrade_redacts_the_event_of_a_moved_invoice_whose_first_customer_is_erased(self):
        """The erase deleted the announcement, so only the reference tells that the event is not about the later customer."""
        event, other = self.moved_to_another_customer()
        body = event.body
        self.erase(self.customer)
        self.assertFalse(self.announcements(self.invoice_of(event)))
        self.unlink_from_customer(event, body=body)
        self.migrate()
        self.assertEqual(event.partner_ids, other)
        self.assertTrue(event.redacted_at)
        self.assertNotIn(CUSTOMER_REF, event.body)

    def test_the_upgrade_redacts_an_old_event_whose_customer_changed_its_reference(self):
        """By design: without an announcement it looks like the event of another customer."""
        event = self.paid()
        before = json.loads(event.body)
        self.unlink_from_customer(event)
        self.announcements(self.invoice_of(event)).unlink()
        self.customer.ref = 'CUST-NEW'
        self.migrate()
        self.assertEqual(event.partner_ids, self.customer)
        self.assertTrue(event.redacted_at)
        self.assertEqual(json.loads(event.body), {**before, 'data': {**before['data'], 'customer_external_ref': None}})

    def test_the_upgrade_redacts_an_event_whose_invoice_is_gone(self):
        event = self.paid()
        envelope = json.loads(event.body)
        envelope['data']['invoice_id'] = self.env['account.move'].search([], order='id desc', limit=1).id + 1_000_000
        self.unlink_from_customer(event, body=json.dumps(envelope))
        self.migrate()
        self.assertFalse(event.partner_ids)
        self.assertTrue(event.redacted_at)
        self.assertIsNone(self.data_of(event)['customer_external_ref'])

    def test_the_upgrade_redacts_an_event_of_a_customer_already_erased(self):
        event = self.paid()
        body = event.body
        self.erase(self.customer)
        self.assertTrue(is_erased(self.customer))
        self.unlink_from_customer(event, body=body)
        self.migrate()
        self.assertEqual(event.partner_ids, self.customer)
        self.assertTrue(event.redacted_at)
        self.assertNotIn(CUSTOMER_REF, event.body)

    def test_the_upgrade_is_idempotent_and_does_nothing_on_a_new_database(self):
        linked, orphan = self.paid(), self.paid()
        envelope = json.loads(orphan.body)
        envelope['data']['invoice_id'] += 1_000_000
        self.unlink_from_customer(linked)
        self.unlink_from_customer(orphan, body=json.dumps(envelope))
        fields = ['body', 'partner_ids', 'redacted_at', 'write_date']
        untouched = (linked | orphan).read(fields)
        self.run_migration(LINK, version=None)
        self.assertEqual((linked | orphan).read(fields), untouched)
        self.migrate()
        rows = (linked | orphan).read(fields)
        self.assertNotEqual(rows, untouched)
        self.migrate()
        self.assertEqual((linked | orphan).read(fields), rows)
