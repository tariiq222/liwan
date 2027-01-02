# Part of Odoo. See LICENSE file for full copyright and licensing details.
import json
import os
import re
from datetime import timedelta
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from psycopg2.errors import SerializationFailure

from odoo import SUPERUSER_ID, Command, api, fields
from odoo.exceptions import AccessError, MissingError, ValidationError
from odoo.tests import tagged

from .common import LiwanOrderCase
from .test_saved_cards import CommittedChargeCase
from odoo.addons.liwan_api.models.tenant_export_hooks import REASON_CREDENTIALS
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_payments.models.buy_link import BuyLinkConflict, token_digest
from odoo.addons.liwan_payments.models.buy_product_policy import (
    POLICY_ENV,
    public_product,
)
from odoo.addons.liwan_payments.models.buy_verification import BuyVerificationRefused
from odoo.addons.liwan_payments.models.order_service import InvoicingRefused
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

REFUSED_REASON = 'tax_setup'
SETUP_TEXT = 'Set up invoicing and a live payment gateway before issuing buy links.'


@tagged('post_install', '-at_install', 'liwan')
class TestBuyLinks(LiwanOrderCase):
    def setUp(self):
        super().setUp()
        set_probe_feature(self, key='payments.buy_links')
        self.Link = self.env['liwan.payments.buy.link']
        self.Quotes = self.env['liwan.payments.buy.quote']
        # These are the external bridge contract, tested concretely in each bridge.
        self.patch(type(self.env['liwan.payments.service']), '_liwan_buy_product_eligible', lambda service, company, product: product.active and product.type == 'service')
        self.patch(type(self.Link), '_liwan_buyer_eligible', lambda link, partner: partner == self.customer and partner.active)
        self.actual_proof = type(self.env['liwan.payments.buy.verification'])._liwan_proof
        self.patch(type(self.env['liwan.payments.buy.verification']), '_liwan_proof', lambda service, link, token: SimpleNamespace(partner_id=self.customer))
        self.token = 'a' * 43
        self.link = self.Link.create({
            'company_id': self.env.company.id, 'product_id': self.service.id,
            'min_quantity': 1, 'max_quantity': 3, 'expires_at': fields.Datetime.now() + timedelta(days=1),
            'token_digest': token_digest(self.token),
        })

    def quote(self, quantity=1):
        return self.link._liwan_quote('buyer', quantity)

    def order(self, quote, quantity=1):
        return self.link._liwan_order('buyer', quote['quote_token'], quantity)

    def test_committed_price_acquires_primary_cursor_without_replica_routing(self):
        original_cursor = self.registry.cursor

        def primary_only(*args, **kwargs):
            self.assertFalse(kwargs.get('readonly', args[0] if args else False), 'readonly=True may route to a lagging replica')
            return original_cursor(*args, **kwargs)

        with patch.object(self.registry, 'cursor', side_effect=primary_only) as acquire:
            terms = self.link._liwan_committed_terms(self.customer, 1)
        acquire.assert_called_once_with()
        self.assertEqual(terms, self.link._liwan_terms(self.link._liwan_priced_order(self.customer, 1)))

    def test_quote_uses_stock_price_and_does_not_create_an_order(self):
        before = self.env['sale.order'].search_count([])
        quote = self.quote(2)
        self.assertEqual((quote['total'], quote['currency'], quote['quantity']), (230.0, 'SAR', 2))
        self.assertEqual(self.env['sale.order'].search_count([]), before)
        stored = self.Quotes.search([('link_id', '=', self.link.id)])
        self.assertEqual(len(stored.terms), 64)
        self.assertNotIn(quote['quote_token'], stored.token_digest)

    def test_order_and_confirmed_replay_share_one_order_and_invoice(self):
        quote = self.quote()
        first = self.order(quote)
        row = self.Quotes.search([('link_id', '=', self.link.id)])
        self.assertEqual(self.order(quote), first)
        order = row.order_id
        self.assertEqual(order.order_line.product_id, self.service)
        self.pay(order, 115.0)
        self.assertEqual(self.order(quote), first)
        self.assertEqual(len(order.invoice_ids.filtered(lambda invoice: invoice.move_type == 'out_invoice')), 1)
        self.assertEqual(self.Quotes.search([('link_id', '=', self.link.id)]).order_id, order)

    def test_open_order_freezes_price_and_quantity_until_its_deadline(self):
        quote = self.quote()
        path = self.order(quote)
        # The fixed customer pricelist changes, while an already open order keeps its accepted price.
        self.customer.property_product_pricelist.item_ids.fixed_price = 150
        fresh = self.quote()
        self.assertEqual(fresh['total'], 115.0)
        self.assertEqual(self.order(fresh), path)
        with self.assertRaises(BuyLinkConflict):
            self.quote(2)

    def test_stale_price_burns_confirmation_without_creating_any_order(self):
        quote = self.quote()
        self.customer.property_product_pricelist.item_ids.fixed_price = 150
        outcome = self.order(quote)
        self.assertIsInstance(outcome, BuyLinkConflict)
        self.assertEqual(outcome.reason, 'price_changed')
        stored = self.Quotes.search([('link_id', '=', self.link.id)])
        self.assertTrue(stored.invalidated)
        self.assertFalse(stored.order_id)
        self.customer.property_product_pricelist.item_ids.fixed_price = 115
        self.assertIsInstance(self.order(quote), BuyLinkConflict)
        fresh = self.quote()
        self.assertIn('/pay/order/', self.order(fresh)['path'])

    def test_two_quotes_spanning_price_change_cannot_silently_accept_new_order(self):
        old = self.quote()
        self.customer.property_product_pricelist.item_ids.fixed_price = 150
        fresh = self.quote()
        self.order(fresh)
        outcome = self.order(old)
        self.assertIsInstance(outcome, BuyLinkConflict)
        self.assertEqual(outcome.reason, 'price_changed')

    def test_quantity_buyer_target_and_expiry_are_server_bound(self):
        for quantity in (True, 0, 4, 1.5):
            with self.assertRaises(ValidationError):
                self.quote(quantity)
        quote = self.quote()
        with self.assertRaises(MissingError):
            self.order(quote, 2)
        self.link.revoked_at = fields.Datetime.now()
        with self.assertRaises(MissingError):
            self.Link._liwan_open(self.token)
        with self.assertRaises(MissingError):
            self.Link._liwan_open('x' * 43)

    def test_seller_authority_is_checked_before_elevation(self):
        with self.assertRaises(AccessError):
            self.Link.with_user(self.employee)._liwan_merchant()
        self.assertTrue(self.Link.with_user(self.admin)._liwan_merchant().env.su)

    def test_buy_links_feature_closes_internal_and_all_public_actions(self):
        set_probe_feature(self, key='payments.buy_links', enabled=False)
        with self.assertRaises(LiwanAccessRule):
            self.Link.with_user(self.admin)._liwan_merchant()
        with self.assertRaises(LiwanAccessRule):
            self.Link._liwan_open(self.token)
        for action in ('preview', 'challenge', 'verify', 'quote', 'order'):
            response = self.api('POST', '/api/v1/public/payments/buy-links/' + action, json={'access_token': self.token})
            self.assertEqual(response.status_code, 403, response.text)
        self.env['liwan.entitlement.service'].require('payments.enabled')

    def test_readiness_reuses_only_the_sanctioned_test_checkout_switch(self):
        self.env['payment.provider'].search([('company_id', '=', self.env.company.id)]).write({'state': 'disabled'})
        self.paymob.write({'state': 'test', 'is_published': False})
        with patch.dict(os.environ, {'LIWAN_PAYMENTS_TEST_CHECKOUT': '0'}), self.assertRaises(ValidationError):
            self.link._liwan_commercial_ready()
        with patch.dict(os.environ, {'LIWAN_PAYMENTS_TEST_CHECKOUT': '1'}):
            self.link._liwan_commercial_ready()
            self.paymob.state = 'disabled'
            with self.assertRaises(ValidationError):
                self.link._liwan_commercial_ready()

    def test_manual_invoicing_preserves_the_existing_payments_setting(self):
        self.env['account.journal'].search([('company_id', '=', self.env.company.id), ('type', '=', 'sale')]).active = False
        self.env['ir.config_parameter'].set_param('sale.automatic_invoice', 'True')
        with self.assertRaises(ValidationError):
            self.link._liwan_commercial_ready()
        self.env['ir.config_parameter'].set_param('sale.automatic_invoice', 'False')
        self.link._liwan_commercial_ready()
        self.assertIn('/pay/order/', self.order(self.quote())['path'])

    def refuse_orders(self, asked_with_buyer=False):
        """Refuse new orders from now on, or only once the buyer is known."""
        def refuse(_service, _company, partner):
            if partner or not asked_with_buyer:
                raise InvoicingRefused(REFUSED_REASON, 'no tax invoicing')
        self.patch(type(self.env['liwan.payments.service']), '_liwan_require_order_invoicing', refuse)

    def step(self, action, **body):
        return self.api('POST', f'/api/v1/public/payments/buy-links/{action}', json={'access_token': self.token, **body})

    def assert_generic(self, answer):
        """The whole answer a buyer gets: nothing in it tells the reason, which only staff read."""
        self.assertEqual((answer.status_code, answer.json()), (422, {
            'code': 'invalid', 'message': 'This product is not available for purchase.', 'details': {'reason': 'buy_link_unavailable'},
        }))

    def test_a_company_that_cannot_invoice_an_order_sells_through_no_link(self):
        """What an addon refuses in ``_liwan_require_order_invoicing`` closes the link and every new order, before anything is made.
        Staff read the reason; a buyer reads that the product is unavailable, on every step, also of a link opened before."""
        quote = self.quote()
        self.assertEqual(self.step('preview').status_code, 200)
        counted = ('sale.order', 'liwan.payments.buy.quote', 'liwan.payments.buy.verification')
        before = [self.env[model].search_count([]) for model in counted]
        self.refuse_orders()
        for sell in (self.link._liwan_eligible, self.online_order, lambda: self.order(quote)):
            with self.assertRaises(InvoicingRefused) as caught:
                sell()
            self.assertEqual(caught.exception.details, {'reason': REFUSED_REASON})
        purchase = {'buyer_token': 'buyer', 'quantity': 1}
        for action, body in (
            ('preview', {}), ('challenge', {'email': 'payer@example.test'}), ('verify', {'challenge_id': 'c', 'code': '000000'}),
            ('quote', purchase), ('order', {**purchase, 'quote_token': quote['quote_token']}),
        ):
            with self.subTest(action=action):
                self.assert_generic(self.step(action, **body))
        self.assertEqual([self.env[model].search_count([]) for model in counted], before)

    def test_the_known_buyer_is_the_one_whose_order_must_be_invoiceable(self):
        asked = []
        self.patch(
            type(self.env['liwan.payments.service']), '_liwan_require_order_invoicing',
            lambda _service, _company, partner: asked.append(partner),
        )
        self.link._liwan_eligible()
        self.link._liwan_eligible(self.customer)
        self.link.partner_id = self.customer
        self.link._liwan_eligible()
        self.assertEqual(asked, [self.env['res.partner'], self.customer, self.customer])

    def test_a_refusal_of_the_known_buyer_alone_is_as_generic(self):
        quote = self.quote()
        purchase = {'buyer_token': 'buyer', 'quantity': 1}
        self.refuse_orders(asked_with_buyer=True)
        self.assertEqual(self.step('preview').status_code, 200)
        self.assert_generic(self.step('quote', **purchase))
        self.assert_generic(self.step('order', **purchase, quote_token=quote['quote_token']))

    def test_the_link_leads_back_to_an_order_that_may_still_be_paid(self):
        path = self.order(self.quote())['path']
        self.refuse_orders()
        self.assertEqual(self.step('preview').status_code, 200)
        again = self.step('quote', buyer_token='buyer', quantity=1)
        self.assertEqual(again.status_code, 200, again.text)
        answer = self.step('order', buyer_token='buyer', quantity=1, quote_token=again.json()['quote_token'])
        self.assertEqual((answer.status_code, answer.json()), (200, {'path': path}))
        other = self.env['res.partner'].create({'name': 'Other buyer'})
        with self.assertRaises(InvoicingRefused):
            self.link._liwan_eligible(other)
        self.Quotes.search([('link_id', '=', self.link.id)]).order_id.liwan_payment_deadline = fields.Datetime.now() - timedelta(minutes=1)
        self.assert_generic(self.step('preview'))

    def test_a_paid_purchase_confirmed_again_answers_its_order_and_sells_nothing_new(self):
        quote, unused = self.quote(), self.quote()
        purchase = {'buyer_token': 'buyer', 'quantity': 1}
        path = self.order(quote)['path']
        order = self.Quotes.search([('link_id', '=', self.link.id), ('order_id', '!=', False)]).order_id
        self.pay(order, 115.0)
        self.assertEqual(order.state, 'sale')
        orders = self.env['sale.order'].search_count([])
        self.refuse_orders()
        again = self.step('order', **purchase, quote_token=quote['quote_token'])
        self.assertEqual((again.status_code, again.json()), (200, {'path': path}))
        for action, body in (
            ('preview', {}), ('quote', purchase), ('order', {**purchase, 'quote_token': unused['quote_token']}),
            ('order', {**purchase, 'quote_token': 'x' * 43}),
        ):
            with self.subTest(action=action):
                self.assert_generic(self.step(action, **body))
        other = self.env['res.partner'].create({'name': 'Other buyer'})
        self.patch(type(self.Link), '_liwan_buyer_eligible', lambda _link, _partner: True)
        self.patch(type(self.env['liwan.payments.buy.verification']), '_liwan_proof', lambda _service, _link, _token: SimpleNamespace(partner_id=other))
        self.assert_generic(self.step('order', **purchase, quote_token=quote['quote_token']))
        self.assertEqual(self.env['sale.order'].search_count([]), orders)

    def test_a_tenant_that_can_take_no_payment_any_more_closes_an_opened_link_without_saying_why(self):
        """The gateway switched off, or the only sales journal archived while orders are invoiced when paid, after the link opened."""
        quote, unused = self.quote(), self.quote()
        purchase = {'buyer_token': 'buyer', 'quantity': 1}
        path = self.order(quote)['path']
        self.pay(self.Quotes.search([('link_id', '=', self.link.id), ('order_id', '!=', False)]).order_id, 115.0)
        self.assertEqual(self.step('preview').status_code, 200)
        self.env['ir.config_parameter'].set_param('sale.automatic_invoice', 'True')
        orders = self.env['sale.order'].search_count([])
        gateways = self.env['payment.provider'].search([('company_id', '=', self.env.company.id), ('state', '!=', 'disabled')])
        journals = self.env['account.journal'].search([('company_id', '=', self.env.company.id), ('type', '=', 'sale')])
        for closed, switch_off, switch_on in (
            ('gateway', lambda: gateways.write({'state': 'disabled'}), lambda: self.paymob.write({'state': 'enabled', 'is_published': True})),
            ('journal', lambda: journals.write({'active': False}), lambda: journals.write({'active': True})),
        ):
            switch_off()
            for action, body in (
                ('preview', {}), ('challenge', {'email': 'payer@example.test'}), ('verify', {'challenge_id': 'c', 'code': '000000'}),
                ('quote', purchase), ('order', {**purchase, 'quote_token': unused['quote_token']}),
            ):
                with self.subTest(closed=closed, action=action):
                    self.assert_generic(self.step(action, **body))
            with self.subTest(closed=closed, action='paid purchase confirmed again'):
                again = self.step('order', **purchase, quote_token=quote['quote_token'])
                self.assertEqual((again.status_code, again.json()), (200, {'path': path}))
            switch_on()
            self.assertEqual(self.step('preview').status_code, 200)
        self.assertEqual(self.env['sale.order'].search_count([]), orders)

    def test_an_order_no_gateway_or_journal_can_take_is_refused_as_generically(self):
        purchase = {'buyer_token': 'buyer', 'quantity': 1, 'quote_token': self.quote()['quote_token']}
        orders = self.env['sale.order'].search_count([])
        for model, method, answer in (
            ('liwan.payments.payer', '_liwan_options', []), ('sale.order', '_liwan_payment_recordable', False),
        ):
            with self.subTest(method=method), patch.object(self.registry[model], method, lambda *_args, answer=answer, **_kwargs: answer):
                self.assert_generic(self.step('order', **purchase))
        self.assertEqual(self.env['sale.order'].search_count([]), orders)
        self.assertEqual(self.step('order', **purchase).status_code, 200)

    def test_staff_who_issue_a_link_read_what_to_set_up(self):
        self.patch(type(self.env['liwan.payments.service']), '_liwan_buy_product', lambda _service, _template_id: self.service)
        self.env['payment.provider'].search([('company_id', '=', self.env.company.id)]).write({'state': 'disabled'})
        self.login_admin()
        answer = self.api('POST', '/api/v1/payments/buy-links', json={
            'product_id': self.service.product_tmpl_id.id, 'customer_id': None, 'min_quantity': 1, 'max_quantity': 3,
            'expires_at': (fields.Datetime.now() + timedelta(days=1)).isoformat() + 'Z',
        })
        self.assertEqual((answer.status_code, answer.json()), (422, {'code': 'invalid', 'message': SETUP_TEXT}))

    def test_a_refusal_the_buyer_can_act_on_says_what_to_change(self):
        for action, body, message in (
            ('verify', {'challenge_id': 'c', 'code': '000000'}, 'The verification code is invalid or has expired.'),
            ('quote', {'buyer_token': 'buyer', 'quantity': 9}, "The quantity is outside this link's limits."),
        ):
            with self.subTest(action=action):
                answer = self.step(action, **body)
                self.assertEqual((answer.status_code, answer.json()), (422, {'code': 'invalid', 'message': message}))

    def test_export_classifies_credentials_without_removing_business_records(self):
        technical = self.env['liwan.tenant.export.hooks']._liwan_export_technical_models()
        for model in ('liwan.payments.buy.link', 'liwan.payments.buy.quote', 'liwan.payments.buy.verification'):
            self.assertEqual(technical[model], REASON_CREDENTIALS)
        self.assertNotIn('sale.order', technical)
        self.assertNotIn('account.move', technical)

    def test_catalogue_policy_is_fail_closed_for_coded_products(self):
        with TemporaryDirectory() as folder:
            path = folder + '/products.json'
            with patch.dict(os.environ, {POLICY_ENV: path}):
                self.assertFalse(public_product('CODE'))
                self.assertTrue(public_product(False))
                for mapping, allowed in (
                    ({'products': {'CODE': {'kind': 'ignored'}}}, True),
                    ({'products': {'CODE': {'kind': 'ordinary'}}}, True),
                    ({'products': {'CODE': {'kind': 'ai_pack', 'units_per_unit': 1}}}, False),
                    ({'products': {'CODE': {'kind': 'storage_pack', 'mb_per_unit': 1}}}, False),
                    ({'products': {'CODE': {'kind': 'unknown'}}}, False),
                    ({'products': {'CODE': {'kind': 'ordinary', 'extra': True}}}, False),
                ):
                    with open(path, 'w', encoding='utf-8') as policy_file:
                        json.dump(mapping, policy_file)
                    self.assertEqual(public_product('CODE'), allowed)
                with open(path, 'w', encoding='utf-8') as policy_file:
                    policy_file.write('{"products":{"CODE":{"kind":"ignored"},"CODE":{"kind":"ignored"}}}')
                self.assertFalse(public_product('CODE'))

    def test_http_public_body_privacy_unknown_fields_and_handled_verify(self):
        self.authenticate(None, None)
        preview = self.api('POST', '/api/v1/public/payments/buy-links/preview', json={'access_token': self.token})
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.headers['Cache-Control'], 'no-store')
        self.assertNotIn('customer', preview.json())
        denied = self.api('POST', '/api/v1/public/payments/buy-links/preview', json={'access_token': self.token, 'product_id': self.service.id})
        self.assertEqual(denied.status_code, 422)
        self.patch(type(self.env['liwan.payments.buy.verification']), '_liwan_verify', lambda service, link, challenge_id, code: BuyVerificationRefused(422, 'invalid', 'Verification failed.'))
        response = self.api('POST', '/api/v1/public/payments/buy-links/verify', json={'access_token': self.token, 'challenge_id': 'bad', 'code': '000000'})
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')

    def test_http_email_challenge_verify_and_stale_confirmation_order_body(self):
        self.authenticate(None, None)
        self.env['ir.config_parameter'].set_param('mail.default.from', 'no-reply@example.test')
        messages = []
        self.patch(type(self.Link), '_liwan_buyer_candidates', lambda link, email: self.customer if email == 'payer@example.test' else self.env['res.partner'].browse())
        self.patch(type(self.env['liwan.outbound.mail']), '_liwan_send_after_commit', lambda service, label, uid, build: messages.append(build(self.env)))
        prefix = '/api/v1/public/payments/buy-links/'
        with patch.object(type(self.env['liwan.payments.buy.verification']), '_liwan_proof', self.actual_proof):
            challenge = self.api('POST', prefix + 'challenge', json={'access_token': self.token, 'email': 'PAYER@example.test'})
            self.assertEqual(challenge.status_code, 200, challenge.text)
            self.assertEqual(set(challenge.json()), {'challenge_id', 'resend_after'})
            self.assertEqual(len(messages), 1)
            self.assertEqual(messages[0]['To'], self.customer.email)
            code = re.search(r'(?<!\d)\d{6}(?!\d)', messages[0].get_body(preferencelist=('plain',)).get_content()).group()
            body = {'access_token': self.token, 'challenge_id': challenge.json()['challenge_id']}
            wrong = self.api('POST', prefix + 'verify', json={**body, 'code': '000000' if code != '000000' else '111111'})
            self.assertEqual(wrong.status_code, 422, wrong.text)
            record = self.env['liwan.payments.buy.verification'].search([('challenge_id', '=', body['challenge_id'])])
            record.invalidate_recordset()
            self.assertEqual(record.attempt_count, 1, 'a handled HTTP refusal retains its attempt')
            verified = self.api('POST', prefix + 'verify', json={**body, 'code': code})
            self.assertEqual(verified.status_code, 200, verified.text)
            buyer = verified.json()['buyer_token']
            purchase = {'access_token': self.token, 'buyer_token': buyer, 'quantity': 1}
            quoted = self.api('POST', prefix + 'quote', json=purchase)
            self.assertEqual(quoted.status_code, 200, quoted.text)
            self.assertEqual(quoted.json()['total'], 115.0)
            order_body = {**purchase, 'quote_token': quoted.json()['quote_token']}
            rejected_target = self.api('POST', prefix + 'order', json={**order_body, 'customer_id': self.customer.id})
            self.assertEqual(rejected_target.status_code, 422, rejected_target.text)
            self.customer.property_product_pricelist.item_ids.fixed_price = 150
            stale = self.api('POST', prefix + 'order', json=order_body)
            self.assertEqual(stale.status_code, 409, stale.text)
            self.assertEqual(stale.json()['details'], {'reason': 'price_changed'})
            self.assertEqual(stale.headers['Cache-Control'], 'no-store')
            self.customer.property_product_pricelist.item_ids.fixed_price = 115
            burned = self.api('POST', prefix + 'order', json=order_body)
            self.assertEqual(burned.status_code, 409, burned.text)
            fresh = self.api('POST', prefix + 'quote', json=purchase)
            confirmed = self.api('POST', prefix + 'order', json={**purchase, 'quote_token': fresh.json()['quote_token']})
            self.assertEqual(confirmed.status_code, 200, confirmed.text)
            self.assertRegex(confirmed.json()['path'], r'^/pay/order/[1-9][0-9]*\?access_token=')

    def test_expired_unused_quotes_purge_keeps_order_replay(self):
        unused = self.quote()
        confirmed = self.quote()
        self.order(confirmed)
        self.Quotes.search([('link_id', '=', self.link.id)]).expires_at = fields.Datetime.now() - timedelta(days=1)
        self.Quotes._liwan_purge_expired()
        self.assertFalse(self.Quotes.search([('token_digest', '=', token_digest(unused['quote_token']))]))
        self.assertIn('/pay/order/', self.order(confirmed)['path'])


@tagged('post_install', '-at_install', 'liwan')
class TestBuyLinkConcurrency(CommittedChargeCase):
    def _buy_committed_world(self):
        world = self.committed_world()
        try:
            with self.registry.cursor() as cursor:
                env = api.Environment(cursor, SUPERUSER_ID, world.context)
                profile = env.ref('liwan_platform.tenant_profile')
                profile._liwan_initialize_legacy_policy(env['liwan.feature.registry']._liwan_installed_module_ids())
                profile.with_context(**{OPERATOR_CONTEXT: True}).write({'features': {
                    **profile.features, 'payments.enabled': True, 'payments.buy_links': True,
                }})
                cursor.commit()
            return world
        except BaseException:
            self.discard(world)
            raise

    def test_distinct_quote_tokens_retry_a_stale_snapshot_and_share_one_order(self):
        world = self._buy_committed_world()
        try:
            with self.registry.cursor() as cursor:
                env = api.Environment(cursor, SUPERUSER_ID, world.context)
                product = env['product.product'].create({'name': world.label, 'type': 'service', 'list_price': 115, 'taxes_id': [Command.clear()]})
                link = env['liwan.payments.buy.link'].create({
                    'company_id': env.company.id, 'product_id': product.id, 'min_quantity': 1, 'max_quantity': 3,
                    'expires_at': fields.Datetime.now() + timedelta(days=1), 'token_digest': token_digest('c' * 43),
                })
                link_id, product_id = link.id, product.id
                cursor.commit()
            Service = type(self.env['liwan.payments.service'])
            Link = type(self.env['liwan.payments.buy.link'])
            Proof = type(self.env['liwan.payments.buy.verification'])
            with (
                patch.object(Service, '_liwan_buy_product_eligible', lambda service, company, product: True),
                patch.object(Link, '_liwan_buyer_eligible', lambda link, partner: partner.id == world.partner_id),
                patch.object(Proof, '_liwan_proof', lambda service, link, token: SimpleNamespace(partner_id=service.env['res.partner'].browse(world.partner_id))),
            ):
                with self.registry.cursor() as cursor:
                    link = api.Environment(cursor, SUPERUSER_ID, world.context)['liwan.payments.buy.link'].browse(link_id)
                    one, two = link._liwan_quote('one', 1), link._liwan_quote('two', 1)
                    cursor.commit()
                with self.registry.cursor() as first, self.registry.cursor() as second:
                    link_one = api.Environment(first, SUPERUSER_ID, world.context)['liwan.payments.buy.link'].browse(link_id)
                    link_two = api.Environment(second, SUPERUSER_ID, world.context)['liwan.payments.buy.link'].browse(link_id)
                    self.assertFalse(link_two._liwan_existing_order(link_two.env['res.partner'].browse(world.partner_id)))
                    path = link_one._liwan_order('one', one['quote_token'], 1)
                    first.commit()
                    with self.assertRaises(SerializationFailure):
                        link_two._liwan_order('two', two['quote_token'], 1)
                    second.rollback()
                    self.assertEqual(link_two._liwan_order('two', two['quote_token'], 1), path)
                    second.commit()
                with self.registry.cursor() as cursor:
                    env = api.Environment(cursor, SUPERUSER_ID, world.context)
                    orders = env['sale.order'].search([('partner_id', '=', world.partner_id), ('liwan_payment_deadline', '!=', False)])
                    self.assertEqual(len(orders), 1)
        finally:
            if 'link_id' in locals():
                with self.registry.cursor() as cursor:
                    env = api.Environment(cursor, SUPERUSER_ID, world.context)
                    env['liwan.payments.buy.quote'].search([('link_id', '=', link_id)]).unlink()
                    env['liwan.payments.buy.link'].browse(link_id).unlink()
                    orders = env['sale.order'].search([('partner_id', '=', world.partner_id), ('liwan_payment_deadline', '!=', False)])
                    orders._action_cancel()
                    orders.unlink()
                    env['product.product'].browse(product_id).product_tmpl_id.unlink()
                    cursor.commit()
            self.discard(world)

    def test_fresh_committed_price_rejects_inserted_and_recursive_rules_from_stale_snapshot(self):
        for recursive in (False, True):
            world = self._buy_committed_world()
            link_id = product_id = root_id = base_id = None
            try:
                with self.registry.cursor() as cursor:
                    env = api.Environment(cursor, SUPERUSER_ID, world.context)
                    product = env['product.product'].create({'name': world.label, 'type': 'service', 'list_price': 115, 'taxes_id': [Command.clear()]})
                    base = env['product.pricelist'].create({'name': world.label + ' base', 'currency_id': env.company.currency_id.id})
                    base_rule = env['product.pricelist.item'].create({'pricelist_id': base.id, 'applied_on': '3_global', 'compute_price': 'fixed', 'fixed_price': 115})
                    root = env['product.pricelist'].create({'name': world.label + ' root', 'currency_id': env.company.currency_id.id})
                    env['product.pricelist.item'].create({'pricelist_id': root.id, 'applied_on': '3_global', 'compute_price': 'formula', 'base': 'pricelist', 'base_pricelist_id': base.id})
                    env['res.partner'].browse(world.partner_id).property_product_pricelist = root
                    link = env['liwan.payments.buy.link'].create({
                        'company_id': env.company.id, 'product_id': product.id, 'min_quantity': 1, 'max_quantity': 3,
                        'expires_at': fields.Datetime.now() + timedelta(days=1), 'token_digest': token_digest('p' * 42 + str(int(recursive))),
                    })
                    link_id, product_id, root_id, base_id, rule_id = link.id, product.id, root.id, base.id, base_rule.id
                    cursor.commit()
                with (
                    patch.object(type(self.env['liwan.payments.service']), '_liwan_buy_product_eligible', lambda service, company, product: True),
                    patch.object(type(self.env['liwan.payments.buy.link']), '_liwan_buyer_eligible', lambda link, partner: partner.id == world.partner_id),
                    patch.object(type(self.env['liwan.payments.buy.verification']), '_liwan_proof', lambda service, link, token: SimpleNamespace(partner_id=service.env['res.partner'].browse(world.partner_id))),
                ):
                    with self.registry.cursor() as cursor:
                        link = api.Environment(cursor, SUPERUSER_ID, world.context)['liwan.payments.buy.link'].browse(link_id)
                        quote = link._liwan_quote('buyer', 1)
                        cursor.commit()
                    with self.registry.cursor() as stale:
                        old_env = api.Environment(stale, SUPERUSER_ID, world.context)
                        old_link = old_env['liwan.payments.buy.link'].browse(link_id)
                        buyer = old_env['res.partner'].browse(world.partner_id)
                        original_terms = old_link._liwan_terms(old_link._liwan_priced_order(buyer, 1))
                        with self.registry.cursor() as editor:
                            env = api.Environment(editor, SUPERUSER_ID, world.context)
                            if recursive:
                                env['product.pricelist.item'].browse(rule_id).fixed_price = 150
                            else:
                                env['product.pricelist.item'].create({'pricelist_id': root_id, 'applied_on': '0_product_variant', 'product_id': product_id, 'compute_price': 'fixed', 'fixed_price': 150})
                            editor.commit()
                        self.assertEqual(old_link._liwan_terms(old_link._liwan_priced_order(buyer, 1)), original_terms)
                        self.assertNotEqual(old_link._liwan_committed_terms(buyer, 1), original_terms, 'fresh ORM cursor must see committed rules outside the stale snapshot')
                        outcome = old_link._liwan_order('buyer', quote['quote_token'], 1)
                        self.assertIsInstance(outcome, BuyLinkConflict)
                        self.assertEqual(outcome.reason, 'price_changed')
                        self.assertFalse(old_env['liwan.payments.buy.quote'].search([('link_id', '=', link_id)]).order_id)
                        stale.commit()
            finally:
                if link_id:
                    with self.registry.cursor() as cursor:
                        env = api.Environment(cursor, SUPERUSER_ID, world.context)
                        env['liwan.payments.buy.quote'].search([('link_id', '=', link_id)]).unlink()
                        env['liwan.payments.buy.link'].browse(link_id).unlink()
                        env['res.partner'].browse(world.partner_id).property_product_pricelist = False
                        env['product.pricelist'].browse(root_id).unlink()
                        env['product.pricelist'].browse(base_id).unlink()
                        env['product.product'].browse(product_id).product_tmpl_id.unlink()
                        cursor.commit()
                self.discard(world)
