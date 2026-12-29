# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests

from odoo import fields
from odoo.exceptions import AccessError, LockError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .catalog_common import BASE_URL, CATALOG_ID, LiwanCatalogCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_inbox.models.constants import WHATSAPP_FEATURE
from odoo.addons.liwan_inbox.models.order import OrderLocked
from odoo.addons.liwan_inbox.models.privacy_hooks import ERASED_CONTACT
from odoo.addons.liwan_inbox.serializers.order import dump_order
from odoo.addons.liwan_inbox.tests import whatsapp_payloads as wa
from odoo.addons.liwan_inbox.tests.test_outbox import response as provider_response
from odoo.addons.liwan_payments.models.order_service import NotPayable
from odoo.addons.liwan_payments.tests.common import TAX_INCLUDED
from odoo.addons.liwan_payments.tests.receipt_common import RECEIPT_LOGGER, ReceiptMoves


def cart_line(retailer_id, quantity=1, price=1.0, currency='SAR'):
    return {'product_retailer_id': retailer_id, 'quantity': quantity, 'item_price': price, 'currency': currency}


class OrderCase(LiwanCatalogCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.catalog = cls.make_catalog()
        cls.item = cls.synced(cls.make_item(cls.catalog))
        cls.item2 = cls.synced(cls.make_item(cls.catalog, cls.product2))
        cls.conversation = cls.make_conversation()
        # The customer exists already as a party: it carries the SAR price list the gateway needs.
        cls.customer.liwan_party = True
        cls.conversation.contact_id.partner_id = cls.customer
        cls.counter_cart = 0

    def setUp(self):
        super().setUp()
        self.login_user(self.agent)

    def deliver_cart(self, items, catalog_id=CATALOG_ID, conversation=None):
        conversation = conversation or self.conversation
        type(self).counter_cart += 1
        data = wa.inbound_message(
            'order', {'catalog_id': catalog_id, 'text': 'please', 'product_items': items},
            provider_id=f'wamid.CART{self.counter_cart}', wa_id=conversation.identity_id.address,
        )
        self.store_event(conversation.channel_id, data)
        self.env['liwan.inbox.event']._liwan_run_events()
        return self.env['liwan.inbox.order'].search([('message_id.provider_message_id', '=', f'wamid.CART{self.counter_cart}')])

    def order_path(self, order, suffix=''):
        return f'/api/v1/inbox/orders/{order.id}{suffix}'

    def checkout(self, order, payload=None):
        return self.api('POST', self.order_path(order, '/checkout'), payload or {})

    def run_outbox(self):
        mocked = MagicMock(return_value=provider_response(200, {'messages': [{'id': 'wamid.OUT'}]}))
        with patch.object(requests, 'request', mocked):
            self.env['liwan.inbox.message']._liwan_run_outbox()
        return mocked


@tagged('post_install', '-at_install', 'liwan')
class TestOrderIngest(OrderCase):

    def test_a_cart_becomes_an_order_with_resolved_lines(self):
        order = self.deliver_cart([cart_line('SHIRT-1', 2, 99.0), cart_line('ghost', 1)])
        self.assertEqual((order.state, order.catalog_id, order.cart_total, order.cart_currency), ('cart', self.catalog, 199.0, 'SAR'))
        resolved, unknown = order.line_ids
        self.assertEqual((resolved.catalog_item_id, resolved.product_id, resolved.quantity), (self.item, self.product, 2))
        self.assertEqual((unknown.catalog_item_id.id, unknown.product_id.id), (False, False))

    def test_an_order_says_whether_its_contact_was_erased(self):
        order = self.deliver_cart([cart_line('SHIRT-1')])
        contact = self.conversation.contact_id
        self.assertEqual(dump_order(order)['contact'], {'id': contact.id, 'name': contact.name, 'erased': False})
        contact.name = ERASED_CONTACT % contact.id
        self.assertTrue(dump_order(order)['contact']['erased'])

    def test_an_unlisted_or_rejected_item_is_flagged_not_matched(self):
        self.item2.review_status = 'rejected'
        self.item.listed = False
        order = self.deliver_cart([cart_line('SHIRT-1'), cart_line(self.item2.retailer_id)])
        self.assertEqual(order.line_ids.mapped('catalog_item_id').ids, [])
        self.item.listed = True
        self.item2.review_status = 'approved'
        path = f'/api/v1/inbox/conversations/{self.conversation.id}/orders'
        built = self.api('POST', path, {'lines': [{'catalog_item_id': self.item.id, 'quantity': 1}]})
        self.assertEqual(built.status_code, 201)
        self.item.listed = False
        self.assertError(self.api('POST', path, {'lines': [{'catalog_item_id': self.item.id, 'quantity': 1}]}), 422, 'invalid')
        self.assertError(self.checkout(self.env['liwan.inbox.order'].browse(built.json()['id'])), 422, 'invalid')

    def test_without_the_catalog_feature_a_cart_stays_a_message_with_no_order(self):
        data = wa.inbound_message('order', {
            'catalog_id': CATALOG_ID, 'text': 'x', 'product_items': [cart_line('SHIRT-1')],
        }, provider_id='wamid.NOFEATURE', wa_id=self.conversation.identity_id.address)
        self.store_event(self.channel, data)
        with self.without_catalog():
            self.env['liwan.inbox.event']._liwan_run_events()
        message = self.env['liwan.inbox.message'].search([('provider_message_id', '=', 'wamid.NOFEATURE')])
        self.assertEqual((message.kind, len(message.order_line_ids)), ('order', 1))
        self.assertFalse(self.env['liwan.inbox.order'].search([('message_id', '=', message.id)]))

    def test_a_cart_of_another_catalog_resolves_nothing(self):
        order = self.deliver_cart([cart_line('SHIRT-1')], catalog_id='399999999999')
        self.assertFalse(order.catalog_id)
        self.assertFalse(order.line_ids.catalog_item_id)

    def test_a_replayed_webhook_makes_one_order(self):
        order = self.deliver_cart([cart_line('SHIRT-1')])
        event = self.env['liwan.inbox.event'].search([], order='id desc', limit=1)
        # The same delivery again is not stored at all, so its side effects cannot run twice.
        self.assertFalse(self.store_event(event.channel_id, event.payload))
        self.env['liwan.inbox.event']._liwan_run_events()
        self.assertEqual(self.env['liwan.inbox.order'].search_count([('message_id', '=', order.message_id.id)]), 1)

    def test_the_thread_and_the_order_api_show_the_cart(self):
        order = self.deliver_cart([cart_line('SHIRT-1', 2, 90.0)])
        data = self.get(self.order_path(order)).json()
        self.assertEqual((data['state'], data['cart_total'], data['total'], data['price_changed']), ('cart', 180.0, 200.0, True))
        line = data['lines'][0]
        self.assertEqual((line['unit_price'], line['cart_price'], line['name']), (100.0, 90.0, 'Shirt'))
        thread = self.get(f'/api/v1/inbox/conversations/{self.conversation.id}/messages').json()
        cart = next(message for message in thread['items'] if message['kind'] == 'order')
        self.assertEqual(cart['commerce']['order'], {'id': order.id, 'state': 'cart', 'reference': None, 'payment_status': None})
        self.assertEqual(cart['commerce']['lines'][0]['product']['name'], 'Shirt')

    def test_edit_a_cart_replaces_its_lines(self):
        order = self.deliver_cart([cart_line('SHIRT-1', 1), cart_line('ghost', 1)])
        keep = order.line_ids[0]
        response = self.api('PATCH', self.order_path(order), {'lines': [
            {'id': keep.id, 'quantity': 3}, {'catalog_item_id': self.item2.id, 'quantity': 2},
        ]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([(line['product_retailer_id'], line['quantity']) for line in response.json()['lines']], [('SHIRT-1', 3), (self.item2.retailer_id, 2)])
        self.assertError(self.api('PATCH', self.order_path(order), {'lines': [{'id': 99999, 'quantity': 1}]}), 422, 'invalid')

    def test_a_cart_edit_that_adds_nothing_changes_a_quantity_or_drops_a_line(self):
        order = self.deliver_cart([cart_line('SHIRT-1', 1), cart_line('ghost', 1)])
        keep, drop = order.line_ids
        changed = self.api('PATCH', self.order_path(order), {'lines': [{'id': keep.id, 'quantity': 4}, {'id': drop.id, 'quantity': 1}]})
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual([(line['id'], line['quantity']) for line in changed.json()['lines']], [(keep.id, 4), (drop.id, 1)])
        removed = self.api('PATCH', self.order_path(order), {'lines': [{'id': keep.id, 'quantity': 4}]})
        self.assertEqual(removed.status_code, 200, removed.text)
        self.assertEqual(order.line_ids, keep)
        self.assertError(self.api('PATCH', self.order_path(order), {'lines': []}), 422, 'invalid')
        self.assertEqual(order.line_ids, keep)

    def test_an_agent_builds_an_order(self):
        response = self.api('POST', f'/api/v1/inbox/conversations/{self.conversation.id}/orders', {
            'lines': [{'catalog_item_id': self.item.id, 'quantity': 2}],
        })
        self.assertEqual(response.status_code, 201, response.text)
        data = response.json()
        self.assertEqual((data['message_id'], data['cart_total'], data['total'], data['created_by']['id']), (None, None, 200.0, self.agent.id))
        self.assertIsNone(data['lines'][0]['cart_price'])
        self.assertError(self.api('POST', f'/api/v1/inbox/conversations/{self.conversation.id}/orders', {
            'lines': [{'catalog_item_id': 999999, 'quantity': 1}],
        }), 422, 'invalid')

    def test_dismissing_locks_the_cart(self):
        order = self.deliver_cart([cart_line('SHIRT-1')])
        self.assertEqual(self.api('POST', self.order_path(order, '/cancel')).json()['state'], 'dismissed')
        self.assertError(self.api('PATCH', self.order_path(order), {'lines': [{'id': order.line_ids.id, 'quantity': 2}]}), 409, 'order_locked')
        self.assertError(self.checkout(order), 409, 'order_locked')
        self.assertError(self.api('POST', self.order_path(order, '/cancel')), 409, 'order_locked')


@tagged('post_install', '-at_install', 'liwan')
class TestCheckout(OrderCase):

    def test_checkout_makes_the_online_order_at_odoo_prices_and_sends_the_pay_link(self):
        order = self.deliver_cart([cart_line('SHIRT-1', 2, 1.0)])
        response = self.checkout(order)
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual((data['order']['state'], data['order']['total'], data['order']['payment']['status']), ('ordered', 200.0, 'payable'))
        self.assertTrue(data['order']['reference'].startswith('S'))
        sale_order = order._liwan_sale_orders().sudo()
        self.assertEqual((sale_order.amount_total, sale_order.order_line.product_uom_qty), (200.0, 2.0))
        message = self.env['liwan.inbox.message'].browse(data['message_id'])
        self.assertEqual((message.interactive_type, message.cta_display_text), ('cta_url', 'ادفع الآن'))
        self.assertTrue(message.cta_url.startswith(f'{BASE_URL}/pay/order/{sale_order.id}?access_token='))
        sent = self.run_outbox().call_args.kwargs['json']['interactive']
        self.assertEqual((sent['type'], sent['action']['parameters']['url']), ('cta_url', message.cta_url))

    def test_a_second_checkout_sends_a_new_link_for_the_same_order(self):
        order = self.deliver_cart([cart_line('SHIRT-1')])
        first = self.checkout(order).json()
        second = self.checkout(order).json()
        self.assertEqual(second['order']['reference'], first['order']['reference'])
        self.assertNotEqual(second['message_id'], first['message_id'])
        self.assertEqual(self.env['sale.order'].sudo().search_count([('name', '=', first['order']['reference'])]), 1)

    def test_a_checkout_while_whatsapp_is_off_places_nothing(self):
        order = self.deliver_cart([cart_line('SHIRT-1')])
        before = self.env['sale.order'].sudo().search_count([])
        set_probe_feature(self, key=WHATSAPP_FEATURE, enabled=False, retained=True)
        response = self.checkout(order)
        self.assertError(response, 403, 'feature_not_included')
        self.assertEqual(response.json()['details']['feature'], WHATSAPP_FEATURE)
        self.assertEqual((self.reload(order).state, self.env['sale.order'].sudo().search_count([])), ('cart', before))

    def test_a_checkout_the_row_lock_refuses_places_nothing(self):
        order = self.deliver_cart([cart_line('SHIRT-1')])
        before = self.env['sale.order'].sudo().search_count([])
        with patch.object(type(order), 'lock_for_update', side_effect=LockError('busy')):
            self.assertError(self.checkout(order), 409, 'order_busy')
        self.assertEqual((order.state, self.env['sale.order'].sudo().search_count([])), ('cart', before))
        self.assertEqual(self.checkout(order).status_code, 200)

    def test_an_order_placed_meanwhile_is_not_placed_again(self):
        order = self.deliver_cart([cart_line('SHIRT-1')])
        stale = self.env['liwan.inbox.order'].browse(order.id)
        self.assertEqual(stale.state, 'cart')  # cached before the other request places it
        self.checkout(order)
        before = self.env['sale.order'].sudo().search_count([])
        stale._liwan_checkout(template=None, body='again')
        self.assertEqual(self.env['sale.order'].sudo().search_count([]), before)
        self.assertEqual(len(stale._liwan_sale_orders()), 1)

    def test_a_cancel_or_a_line_edit_the_row_lock_refuses_changes_nothing(self):
        order = self.deliver_cart([cart_line('SHIRT-1')])
        line = order.line_ids
        edit = {'lines': [{'id': line.id, 'quantity': 5}]}
        with patch.object(type(order), 'lock_for_update', side_effect=LockError('busy')):
            self.assertError(self.api('POST', self.order_path(order, '/cancel')), 409, 'order_busy')
            self.assertError(self.api('PATCH', self.order_path(order), edit), 409, 'order_busy')
        self.assertEqual((order.state, line.quantity), ('cart', 1))
        self.assertEqual(self.api('PATCH', self.order_path(order), edit).status_code, 200)
        self.assertEqual(line.quantity, 5)

    def test_an_order_placed_meanwhile_is_neither_dismissed_nor_rewritten(self):
        order = self.deliver_cart([cart_line('SHIRT-1')])
        stale = self.env['liwan.inbox.order'].browse(order.id)
        self.assertEqual(stale.state, 'cart')  # cached before the other request places it
        self.checkout(order)
        with self.assertRaises(OrderLocked):
            stale._liwan_set_lines({stale.line_ids.id: 9}, [])
        self.assertEqual(stale.line_ids.quantity, 1)
        stale._liwan_cancel()
        self.assertNotEqual(stale.state, 'dismissed')
        self.assertTrue(stale._liwan_sale_orders())

    def test_an_unknown_line_blocks_the_checkout_and_nothing_is_left_behind(self):
        order = self.deliver_cart([cart_line('SHIRT-1'), cart_line('ghost')])
        before = self.env['sale.order'].sudo().search_count([])
        response = self.checkout(order)
        self.assertError(response, 422, 'invalid')
        self.assertEqual(response.json()['field'], 'lines')
        self.assertEqual((order.state, self.env['sale.order'].sudo().search_count([])), ('cart', before))

    def test_a_closed_window_needs_an_approved_template_with_the_pay_link_button(self):
        late = self.make_conversation(minutes_ago=25 * 60)
        late.contact_id.partner_id = self.customer
        order = self.deliver_cart([cart_line('SHIRT-1')], conversation=late)
        late.message_ids.write({'date': fields.Datetime.now() - timedelta(hours=26)})
        self.assertError(self.checkout(order), 409, 'window_closed')
        wrong = self.make_template(button_ids=[{'kind': 'url', 'text': 'Pay', 'url': 'https://other.test/pay/{{1}}', 'example': 'https://other.test/pay/1'}])
        response = self.checkout(order, {'template_id': wrong.id})
        self.assertError(response, 422, 'invalid')
        self.assertEqual(response.json()['field'], 'template_id')
        template = self.make_template(button_ids=[{
            'kind': 'url', 'text': 'Pay', 'url': f'{BASE_URL}/pay/order/{{{{1}}}}', 'example': f'{BASE_URL}/pay/order/1',
        }])
        response = self.checkout(order, {'template_id': template.id})
        self.assertEqual(response.status_code, 200, response.text)
        message = self.env['liwan.inbox.message'].browse(response.json()['message_id'])
        self.assertEqual(message.template_id, template)
        self.assertTrue(message.template_button_ids.value.startswith(f"{order._liwan_sale_orders().id}?access_token="))

    def test_service_refusals_are_mapped(self):
        order = self.deliver_cart([cart_line('SHIRT-1')])
        service = type(self.env['liwan.payments.service'])
        with patch.object(service, '_liwan_payment_path', side_effect=NotPayable('x')):
            self.assertError(self.checkout(order), 409, 'not_payable')
        self.assertEqual(order.state, 'cart')  # the order made inside the failed request was undone
        self.paymob.sudo().state = 'disabled'
        self.assertError(self.checkout(order), 422, 'no_gateway')

    def test_checkout_needs_the_orders_capability(self):
        order = self.deliver_cart([cart_line('SHIRT-1')])
        self.login_user(self.reader_only)
        self.assertError(self.checkout(order), 403, 'forbidden')
        self.assertEqual(self.get(self.order_path(order)).status_code, 200)


@tagged('post_install', '-at_install', 'liwan')
class TestCheckoutCustomer(OrderCase):
    """Placing an order resolves the contact's customer through liwan.customers.service, as the agent."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # A new customer takes the company's first price list: make it the SAR one the gateway needs, as a Saudi
        # tenant's is (a run without the Saudi chart would otherwise price in the base currency).
        pricelists = cls.env['product.pricelist'].search([])
        cls.customer.property_product_pricelist.sequence = min(pricelists.mapped('sequence')) - 1

    def unlinked_order(self):
        """A cart of a new conversation whose contact has no customer yet."""
        conversation = self.make_conversation()
        return conversation.contact_id, self.deliver_cart([cart_line('SHIRT-1')], conversation=conversation)

    def party(self, name, phone, **values):
        """An existing customer, with the SAR price list the gateway needs."""
        return self.env['res.partner'].create({
            'name': name, 'phone': phone, 'liwan_party': True,
            'property_product_pricelist': self.customer.property_product_pricelist.id, **values,
        })

    def parties(self):
        return self.env['res.partner'].with_context(active_test=False).search([('liwan_party', '=', True)])

    def test_an_unlinked_contact_without_a_match_gets_one_new_customer_that_is_reused(self):
        contact, order = self.unlinked_order()
        before = self.parties()
        response = self.checkout(order)
        self.assertEqual(response.status_code, 200, response.text)
        created = self.parties() - before
        self.assertEqual(len(created), 1)
        self.assertEqual(contact.partner_id, created)
        self.assertEqual((created.name, created.phone), (contact.name, contact.phone))
        again = self.deliver_cart([cart_line('SHIRT-1')], conversation=order.conversation_id)
        self.assertEqual(self.checkout(again).status_code, 200)
        self.assertEqual((contact.partner_id, self.parties() - before), (created, created))

    def test_matching_customers_answer_conflict_and_nothing_is_made_or_linked(self):
        for count in (1, 2):
            with self.subTest(count=count):
                contact, order = self.unlinked_order()
                known = self.env['res.partner']
                for index in range(count):
                    known |= self.party(f'Known {count}-{index}', contact.phone)
                before = self.parties()
                response = self.checkout(order)
                self.assertError(response, 409, 'conflict')
                self.assertEqual(response.json()['details'], {'candidates': [
                    {'id': partner.id, 'name': partner.name, 'phone_last4': contact.phone[-4:]}
                    for partner in known.sorted(lambda partner: (partner.name, partner.id))
                ]})
                self.assertEqual(self.parties(), before)
                self.assertFalse(self.reload(contact).partner_id)
                self.assertEqual(self.reload(order).state, 'cart')

    def test_the_agent_names_the_customer_or_asks_for_a_new_one(self):
        contact, order = self.unlinked_order()
        known = self.party('Known', contact.phone)
        self.assertError(self.checkout(order), 409, 'conflict')
        response = self.checkout(order, {'customer_id': known.id})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.reload(contact).partner_id, known)
        other, second = self.unlinked_order()
        twin = self.party('Twin', other.phone)
        before = self.parties()
        response = self.checkout(second, {'create_new': True})
        self.assertEqual(response.status_code, 200, response.text)
        created = self.parties() - before
        self.assertEqual(len(created), 1)
        self.assertNotEqual(created, twin)
        self.assertEqual((self.reload(other).partner_id, created.phone), (created, other.phone))

    def test_the_customer_keys_are_validated(self):
        contact, order = self.unlinked_order()
        elsewhere = self.catalog_company('Elsewhere', price_mode=TAX_INCLUDED)
        hidden = self.party('Hidden', '+966511112222', company_id=elsewhere.id)
        for payload in (
            {'customer_id': 'x'}, {'customer_id': 0}, {'customer_id': True}, {'create_new': 'yes'}, {'create_new': 1},
            {'customer_id': hidden.id, 'create_new': True}, {'customer_id': None},
        ):
            with self.subTest(payload=payload):
                self.assertError(self.checkout(order, payload), 422, 'invalid')
        plain = self.env['res.partner'].create({'name': 'Not a party'})
        for customer in (plain, hidden, self.agent.partner_id):
            with self.subTest(customer=customer.name):
                self.assertError(self.checkout(order, {'customer_id': customer.id}), 404, 'not_found')
        self.assertFalse(self.reload(contact).partner_id)
        self.assertEqual(self.reload(order).state, 'cart')

    def test_the_new_customer_company_follows_the_sharing_setting(self):
        contact, order = self.unlinked_order()
        self.assertTrue(contact.company_id)
        self.assertEqual(self.checkout(order).status_code, 200)
        self.assertFalse(contact.partner_id.company_id)
        self.env['liwan.customers.settings']._liwan_current().sharing = 'branch'
        other, second = self.unlinked_order()
        self.assertEqual(self.checkout(second).status_code, 200)
        self.assertEqual(self.reload(other).partner_id.company_id, self.env.company)

    def test_a_contact_without_a_phone_gets_a_customer_from_its_name(self):
        contact, order = self.unlinked_order()
        contact.phone = False
        self.assertEqual(self.checkout(order).status_code, 200)
        self.assertEqual((contact.partner_id.name, contact.partner_id.phone, contact.partner_id.liwan_party), (contact.name, False, True))

    def test_a_contact_linked_to_a_partner_that_is_no_active_party_is_resolved_again(self):
        archived = self.party('Archived customer', '+966522223333', active=False)
        for linked in (self.env['res.partner'].create({'name': 'Not a party'}), archived):
            with self.subTest(linked=linked.name):
                contact, order = self.unlinked_order()
                contact.partner_id = linked
                before = self.parties()
                response = self.checkout(order)
                self.assertEqual(response.status_code, 200, response.text)
                created = self.parties() - before
                self.assertEqual((len(created), self.reload(contact).partner_id), (1, created))
                self.assertEqual(self.env['sale.order'].search([('partner_id', '=', linked.id)]).ids, [])

    def test_a_relinked_contact_honours_the_customer_conflict_answer(self):
        contact, order = self.unlinked_order()
        contact.partner_id = self.env['res.partner'].create({'name': 'Not a party'})
        known = self.party('Known again', contact.phone)
        self.assertError(self.checkout(order), 409, 'conflict')
        response = self.checkout(order, {'customer_id': known.id})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.reload(contact).partner_id, known)

    def test_a_checkout_for_a_party_with_a_contact_leaves_its_identity_alone(self):
        contact, order = self.unlinked_order()
        family = self.party('Family Co', '+966544445555', is_company=True, email='family@example.test')
        self.party('Family contact', '+966544446666', parent_id=family.id, email='member@example.test')
        contact.partner_id = family
        response = self.checkout(order)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.reload(order)._liwan_sale_orders().partner_id, family)
        self.assertEqual((family.name, family.phone, family.email), ('Family Co', '+966544445555', 'family@example.test'))

    def test_an_orders_holder_who_is_not_an_administrator_writes_parties_only(self):
        agent = self.agent
        self.assertFalse(agent.has_group('base.group_system') or agent.has_group('base.group_erp_manager'))
        self.assertFalse(self.env['liwan.access.service']._liwan_has_capability(agent, 'customers.read'))
        self.assertTrue(agent.has_group('liwan_customers.group_customers_party_writer'))
        partners = self.env['res.partner'].with_user(agent)
        with self.assertRaises(AccessError):
            partners.browse(self.customer.id).write({'name': 'Renamed'})
        with self.assertRaises(AccessError):
            partners.create({'name': 'Plain partner'})
        with self.assertRaises(AccessError):
            partners.browse(self.party('Known', '+966533334444').id).write({'name': 'Around the service'})

    def test_no_elevated_partner_create_remains(self):
        self.assertFalse(hasattr(type(self.env['liwan.inbox.contact']), '_liwan_partner'))
        self.assertEqual(self.env['liwan.inbox.contact']._fields['partner_id']._module, 'liwan_inbox')
        source = Path(__file__).parents[1] / 'models' / 'contact.py'
        self.assertNotIn('sudo(', source.read_text())


@tagged('post_install', '-at_install', 'liwan')
class TestOrderStatus(ReceiptMoves, OrderCase):

    def ordered(self):
        order = self.deliver_cart([cart_line('SHIRT-1')])
        self.checkout(order)
        self.run_outbox()
        return order

    def notes(self):
        return self.conversation.message_ids.filtered(lambda m: m.direction == 'note').mapped('body')

    def test_payment_notes_notifies_and_thanks_the_customer_inside_the_window(self):
        order = self.ordered()
        self.pay(order._liwan_sale_orders(), 200.0)
        self.assertIn(f'تم دفع الطلب {order.reference}', self.notes())
        notice = self.conversation.message_ids.filtered(lambda m: m.automated and m.direction == 'out')
        self.assertEqual(notice.body, f'تم استلام دفعتك لطلب {order.reference}. شكرًا لك')
        self.assertEqual(order._liwan_payment_status(), 'paid')
        self.assertEqual(self.get(self.order_path(order)).json()['payment']['status'], 'paid')

    def test_the_notice_can_be_switched_off_and_a_closed_window_gets_only_the_note(self):
        order = self.ordered()
        self.channel.paid_notice_enabled = False
        self.pay(order._liwan_sale_orders(), 200.0)
        self.assertFalse(self.conversation.message_ids.filtered(lambda m: m.automated and m.direction == 'out'))
        self.assertTrue(self.notes())
        self.channel.paid_notice_enabled = True
        closed = self.make_conversation(minutes_ago=25 * 60)
        closed.contact_id.partner_id = self.customer
        other = self.deliver_cart([cart_line('SHIRT-1')], conversation=closed)
        closed.message_ids.write({'date': fields.Datetime.now() - timedelta(hours=26)})
        template = self.make_template(button_ids=[{
            'kind': 'url', 'text': 'Pay', 'url': f'{BASE_URL}/pay/order/{{{{1}}}}', 'example': f'{BASE_URL}/pay/order/1',
        }])
        self.checkout(other, {'template_id': template.id})
        self.pay(other._liwan_sale_orders(), 200.0)
        self.assertFalse(closed.message_ids.filtered(lambda m: m.automated and m.direction == 'out'))
        self.assertTrue(closed.message_ids.filtered(lambda m: m.direction == 'note' and other.reference in m.body))

    def test_a_notice_that_fails_leaves_the_payment_recorded_and_the_order_confirmed(self):
        order = self.ordered()
        sale_order = order._liwan_sale_orders().sudo()

        def failing(_order):
            message = 'the conversation is closed'
            raise ValueError(message)
        self.patch(type(order), '_liwan_on_paid', failing)
        with mute_logger('odoo.addons.liwan_payments.models.payment_transaction'):
            self.pay(sale_order, 200.0)
        tx = sale_order.transaction_ids
        self.assertEqual((sale_order.state, tx.is_post_processed, tx.payment_id.amount), ('sale', True, 200.0))
        self.assertIn(sale_order.invoice_ids.payment_state, ('paid', 'in_payment'))

    def test_a_notice_whose_first_try_failed_is_sent_once_by_a_later_run(self):
        order = self.ordered()
        sale_order = order._liwan_sale_orders().sudo()
        refusal = self.refuse('liwan.inbox.order', '_liwan_on_paid')
        with mute_logger(RECEIPT_LOGGER):
            self.pay(sale_order, 200.0)
        self.assertEqual((sale_order.transaction_ids.liwan_invoice_cause, sale_order.invoice_ids.payment_state in ('paid', 'in_payment')), ('follow_up', True))
        refusal['on'] = False
        self.finish_due()
        self.finish_due()
        self.assertFalse(sale_order.transaction_ids.liwan_invoice_cause)
        self.assertEqual(self.notes().count(f'تم دفع الطلب {order.reference}'), 1)
        self.assertEqual(len(self.conversation.message_ids.filtered(lambda m: m.automated and m.direction == 'out')), 1)

    def test_a_second_payment_of_a_paid_order_says_nothing_again(self):
        order = self.ordered()
        for _payment in range(2):
            self.pay(order._liwan_sale_orders(), 200.0)
        self.assertEqual(self.notes().count(f'تم دفع الطلب {order.reference}'), 1)

    def test_the_expiry_cancels_the_order_with_a_note(self):
        order = self.ordered()
        sale_order = order._liwan_sale_orders().sudo()
        sale_order.liwan_payment_deadline = fields.Datetime.now() - timedelta(minutes=1)
        self.expire()
        self.assertEqual(sale_order.state, 'cancel')
        self.assertIn(f'أُلغي الطلب {order.reference}: انتهت مهلة الدفع', self.notes())
        self.assertEqual(self.get(self.order_path(order)).json()['payment']['status'], 'cancelled')

    def test_an_agent_cancels_an_ordered_order(self):
        order = self.ordered()
        self.assertEqual(self.api('POST', self.order_path(order, '/cancel')).json()['payment']['status'], 'cancelled')
        self.assertIn(f'أُلغي الطلب {order.reference}', self.notes())

    def test_the_orders_list_filters_and_follows_visibility(self):
        paid = self.ordered()
        self.pay(paid._liwan_sale_orders(), 200.0)
        cart = self.deliver_cart([cart_line('SHIRT-1')])
        listing = self.get('/api/v1/inbox/orders').json()
        self.assertEqual({item['id'] for item in listing['items']} >= {paid.id, cart.id}, True)
        self.assertEqual([item['id'] for item in self.get('/api/v1/inbox/orders?payment_status=paid').json()['items']], [paid.id])
        self.assertEqual([item['id'] for item in self.get('/api/v1/inbox/orders?state=cart').json()['items']][:1], [cart.id])
        self.assertError(self.get('/api/v1/inbox/orders?state=x'), 422, 'invalid')
        self.settings.visibility_policy = 'assigned_only'
        self.assertEqual(self.get('/api/v1/inbox/orders').json()['total'], 0)
        self.assertError(self.get(self.order_path(cart)), 404, 'not_found')
        self.assertEqual(self.get(f'/api/v1/inbox/conversations/{self.conversation.id}/orders').status_code, 404)
        self.settings.visibility_policy = 'all'
