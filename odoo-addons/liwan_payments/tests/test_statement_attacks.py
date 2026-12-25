# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Attacks on the statement portal: the holder of one link tries to reach what is not the customer's own."""
import requests

from odoo import Command
from odoo.tests import new_test_user, tagged

from .common import company_values
from .test_moyasar import CREDENTIALS
from .test_saved_cards import OTHER_TOKEN_ID, TOKEN_ID
from .test_statement import PUBLIC, STAFF, UNKNOWN_ID, StatementCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_payments.models.statement_service import GATEWAY_LIMIT

THIRD_TOKEN_ID = 'token_1111aaaa2222'
# What differs between two answers to one and the same request.
VOLATILE_HEADERS = frozenset({'date', 'server'})


class StatementAttackCase(StatementCase):
    """The statement fixture with a second customer who has a link, an invoice and a saved card of its own."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.victim_link = cls.statement_link(cls.other_customer)

    def victim(self):
        """The second customer's invoice and saved card."""
        return self.invoice_for(self.other_customer), self.save_card(self.other_customer, token_id=OTHER_TOKEN_ID)

    def answer_with_state(self, state, token_id=TOKEN_ID, **overrides):
        """Let the gateway report ``token_id`` as an active card that carries ``state``."""
        self.gateway.on('GET', '/tokens/', lambda _path, _body: (200, {
            'id': token_id, 'status': 'active', 'brand': 'visa', 'last_four': '4242',
            'metadata': {'liwan_setup': state}, **overrides,
        }))

    def begin_card(self, link=None):
        response = self.send('/card-setups', link, provider_id=self.moyasar.id, consent=True)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['state']

    def finish_card(self, state, link=None, token_id=TOKEN_ID, provider_id=None):
        return self.send('/cards', link, provider_id=provider_id or self.moyasar.id, state=state, token_id=token_id)


@tagged('post_install', '-at_install', 'liwan')
class TestStatementAttacks(StatementAttackCase):

    def test_ids_sent_beside_the_path_never_move_a_request_to_another_customer(self):
        invoice, card = self.victim()
        victim_statement, _token = self.victim_link
        smuggled = {'statement_id': victim_statement.id, 'invoice_id': invoice.id, 'card_id': card.id}
        statement, token = self.statement, self.token

        body = self.portal(statement_id=victim_statement.id, partner_id=self.other_customer.id).json()
        self.assertEqual((body['id'], body['customer_name']), (statement.id, self.customer.name))
        items = self.portal('/invoices', partner_id=self.other_customer.id, company_id=1, statement_id=victim_statement.id).json()
        self.assertEqual([item['id'] for item in items['items']], [self.invoice.id])
        one = self.portal(f'/invoices/{self.invoice.id}', invoice_id=invoice.id).json()
        self.assertEqual(one['id'], self.invoice.id)
        in_body = self.api('GET', f'{PUBLIC}/{statement.id}?access_token={token}', json=smuggled)
        self.assertEqual((in_body.status_code, in_body.json()['id']), (200, statement.id), in_body.text)

        started = self.start(statement_id=victim_statement.id, invoice_id=invoice.id)
        self.assertEqual(started.status_code, 200, started.text)
        self.assertEqual(len(self.invoice.transaction_ids), 1)
        self.assertFalse(invoice.transaction_ids)
        # The path names another customer's record: the body's own ids change nothing.
        self.assertEqual(self.send(f'/cards/{card.id}/remove', card_id=self.save_card().id).status_code, 404)
        self.assertEqual(self.start(invoice, invoice_id=self.invoice.id).status_code, 404)
        self.assertTrue(card.active)
        self.assertFalse(invoice.transaction_ids)

    def test_a_partner_or_amount_field_is_refused_on_every_write_and_changes_nothing(self):
        self.set_options(statement_cards=True)
        card = self.save_card()
        state = self.begin_card()
        writes = (
            (f'/invoices/{self.invoice.id}/transactions', {'provider_id': self.paymob.id, 'payment_method_id': self.card.id}),
            ('/card-setups', {'provider_id': self.moyasar.id, 'consent': True}),
            ('/cards', {'provider_id': self.moyasar.id, 'state': state, 'token_id': OTHER_TOKEN_ID}),
            (f'/cards/{card.id}/remove', {}),
            (f'/invoices/{self.invoice.id}/settlement', {}),
        )
        for extra in ({'partner_id': self.other_customer.id}, {'amount': 1}, {'company_id': self.env.company.id}, {'self': 1}):
            for suffix, body in writes:
                with self.subTest(extra=extra, suffix=suffix):
                    # Posted directly: ``send`` takes a ``self`` of its own.
                    response = self.api(
                        'POST', f'{PUBLIC}/{self.statement.id}{suffix}', json={'access_token': self.token, **body, **extra},
                    )
                    self.assertEqual(response.status_code, 422, response.text)
        self.assertTrue(card.active)
        self.assertFalse(self.invoice.transaction_ids)
        self.assertEqual(self.env['payment.token'].search_count([('partner_id', '=', self.customer.id)]), 1)

    def test_values_of_the_wrong_type_never_answer_a_server_error(self):
        self.set_options(statement_cards=True)
        url = f'{PUBLIC}/{self.statement.id}'
        for token in (None, True, 5, 1.5, [], [self.token], {}, {'$ne': ''}, 'x' * 100000, self.token + '\x00', ' ' + self.token):
            with self.subTest(token=str(token)[:30]):
                for suffix in (f'/invoices/{self.invoice.id}/transactions', f'/invoices/{self.invoice.id}/settlement', '/card-setups', '/cards', '/cards/1/remove'):
                    response = self.api('POST', url + suffix, json={'access_token': token})
                    self.assertEqual((response.status_code, response.json()['code']), (404, 'not_found'), response.text)
        for body in ([], [{'access_token': self.token}], 'text', 7, None):
            with self.subTest(body=body):
                self.assertEqual(self.api('POST', f'{url}/card-setups', json=body).status_code, 404)

    def test_ids_and_texts_of_the_wrong_type_are_refused(self):
        self.set_options(statement_cards=True)
        bad_ids = (None, True, False, 0, -1, 1.5, '1.5', 'abc', [self.moyasar.id], {'id': 1}, 2 ** 63, '9' * 5000)
        for value in bad_ids:
            with self.subTest(value=str(value)[:30]):
                self.env['liwan.api.public.limit'].search([]).unlink()
                responses = [
                    self.start(provider_id=value),
                    self.start(payment_method_id=value),
                    self.send('/card-setups', provider_id=value, consent=True),
                    self.send('/cards', provider_id=value, state='1.2', token_id=TOKEN_ID),
                ]
                for response in responses:
                    self.assertIn(response.status_code, (422,), response.text)
        self.env['liwan.api.public.limit'].search([]).unlink()
        for consent in (None, False, 'true', 1, [True], {'ok': True}):
            with self.subTest(consent=consent):
                response = self.send('/card-setups', provider_id=self.moyasar.id, consent=consent)
                self.assert_error(response, 422, 'consent_required')
        self.env['liwan.api.public.limit'].search([]).unlink()
        state = self.begin_card()
        for token_id in ('', '../payments', 'a/b', 'a%2Fb', 'a?b', 'a#b', TOKEN_ID + '\n', ['x'], {'a': 1}, 5, 'a' * 129, 'ت'):
            with self.subTest(token_id=str(token_id)[:30]):
                self.env['liwan.api.public.limit'].search([]).unlink()
                self.assert_error(self.send('/cards', provider_id=self.moyasar.id, state=state, token_id=token_id), 422, 'invalid')
        self.assertEqual(self.gateway.sent, [])

    def test_every_refusal_has_the_same_status_body_and_headers(self):
        invoice, card = self.victim()
        service = self.env['liwan.payments.service']
        unknown = self.env['liwan.payments.statement'].browse(UNKNOWN_ID)

        def fingerprint(response):
            headers = {key.lower(): value for key, value in response.headers.items() if key.lower() not in VOLATILE_HEADERS}
            return response.status_code, response.content, tuple(sorted(headers.items()))

        reference = fingerprint(self.portal(link=(unknown, self.token)))
        refusals = {
            'wrong token': self.portal(link=(self.statement, 'wrong-token')),
            'token of another link': self.portal(link=(self.statement, self.victim_link[1])),
            'invoice of another customer': self.portal(f'/invoices/{invoice.id}'),
            'missing invoice': self.portal(f'/invoices/{UNKNOWN_ID}'),
        }
        refusals['card of another customer'] = self.send(f'/cards/{card.id}/remove')
        refusals['card of another customer, posted unknown link'] = self.send(f'/cards/{card.id}/remove', (unknown, self.token))
        old = (self.statement, self.token)
        service._liwan_statement_rotate(self.customer, self.env.company)
        refusals['rotated'] = self.portal(link=old)
        fresh = self.statement_link()
        set_probe_feature(self, key='payments.enabled', enabled=False)
        refusals['feature off'] = self.portal(link=fresh)
        set_probe_feature(self, key='payments.enabled')
        service._liwan_statement_revoke(self.customer, self.env.company)
        refusals['revoked'] = self.portal(link=fresh)
        for reason, response in refusals.items():
            with self.subTest(reason=reason):
                status, content, headers = fingerprint(response)
                # A POST and a GET differ only in what the method itself makes werkzeug add, if anything.
                self.assertEqual((status, content), reference[:2])
                self.assertEqual(headers, reference[2])

    def test_a_signed_setup_of_one_customer_never_saves_a_card_on_another(self):
        self.set_options(statement_cards=True)
        mine, theirs = self.begin_card(), self.begin_card(self.victim_link)
        self.answer_with_state(theirs)
        # Their state on my link, and my state for a token that carries theirs.
        self.assert_error(self.finish_card(theirs), 422, 'invalid_state')
        self.assert_error(self.finish_card(mine), 422, 'card_mismatch')
        # My state with their partner written into it.
        parts = mine.split('.')
        parts[0] = str(self.other_customer.id)
        forged = '.'.join(parts)
        self.answer_with_state(forged)
        for link in (None, self.victim_link):
            self.assert_error(self.finish_card(forged, link), 422, 'invalid_state')
        # A far later expiry written into my state.
        parts = mine.split('.')
        parts[4] = '29991231235959'
        stretched = '.'.join(parts)
        self.answer_with_state(stretched)
        self.assert_error(self.finish_card(stretched), 422, 'invalid_state')
        # The gateway answers with another token than the one asked for.
        self.answer_with_state(mine, token_id=THIRD_TOKEN_ID)
        self.assert_error(self.finish_card(mine), 422, 'card_lookup_failed')
        answers = [(None, 'card_lookup_failed'), ([], 'card_lookup_failed'), ('x', 'card_lookup_failed')]
        answers += [(value, 'card_mismatch') for value in ({'liwan_setup': 5}, {'liwan_setup': 'أ'}, {})]
        for metadata, code in answers:
            with self.subTest(metadata=metadata):
                self.env['liwan.api.public.limit'].search([]).unlink()
                self.answer_with_state(mine, metadata=metadata)
                self.assert_error(self.finish_card(mine), 422, code)
        self.assertFalse(self.env['payment.token'].search([('partner_id', 'in', (self.customer | self.other_customer).ids)]))

    def test_the_saved_card_of_another_customer_cannot_be_claimed_by_its_token_id(self):
        self.set_options(statement_cards=True)
        card = self.save_card(self.other_customer)
        state = self.begin_card()
        self.answer_with_state(state)
        response = self.finish_card(state)
        self.assert_error(response, 422, 'card_refused')
        self.assertNotIn(TOKEN_ID, response.text)
        self.assertEqual((card.partner_id, card.active), (self.other_customer, True))
        self.assertEqual(self.portal().json()['cards'], [])

    def test_a_setup_finished_twice_is_one_card_and_a_removed_card_does_not_return(self):
        self.set_options(statement_cards=True)
        state = self.begin_card()
        self.answer_with_state(state)
        first, second = self.finish_card(state), self.finish_card(state)
        self.assertEqual((first.status_code, second.status_code), (200, 200), second.text)
        self.assertEqual(first.json(), second.json())
        card_id = first.json()['card']['id']
        self.assertEqual(self.send(f'/cards/{card_id}/remove').status_code, 200)
        # The gateway no longer knows the token.
        self.gateway.on('GET', '/tokens/', lambda _path, _body: (404, {'message': 'sk_live_secret token not found'}))
        replayed = self.finish_card(state)
        self.assert_error(replayed, 422, 'card_lookup_failed')
        self.assertNotIn('sk_live_secret', replayed.text)
        self.assertEqual(self.portal().json()['cards'], [])

    def test_a_setup_and_a_gateway_of_another_root_company_are_refused(self):
        self.set_options(statement_cards=True)
        second_root = self.env['res.company'].create(company_values('Attack second root'))
        second_gateway = self.env['payment.provider'].search([
            ('code', '=', 'moyasar'), ('company_id', '=', second_root.id),
        ], limit=1)
        second_gateway.sudo().write({**CREDENTIALS, 'state': 'enabled', 'is_published': True, 'moyasar_publishable_key': 'pk_second'})
        self.assert_error(self.send('/card-setups', provider_id=second_gateway.id, consent=True), 422, 'cards_unavailable')
        state = self.begin_card()
        self.answer_with_state(state)
        self.env['liwan.payments.settings'].create({'company_id': second_root.id, 'statement_cards': True})
        other_root_link = self.statement_link(self.customer, second_root)
        self.assert_error(self.finish_card(state, other_root_link, provider_id=second_gateway.id), 422, 'invalid_state')
        self.assert_error(self.finish_card(state, provider_id=second_gateway.id), 422, 'cards_unavailable')
        self.assert_error(self.start(provider_id=second_gateway.id), 422, 'payment_unavailable')
        self.assertEqual(self.portal(f'/invoices/{self.invoice.id}', other_root_link).status_code, 404)
        self.assertFalse(self.env['payment.token'].search([('partner_id', '=', self.customer.id)]))

    def test_the_gateway_budget_is_spent_by_requests_the_link_holder_really_sends(self):
        self.set_options(statement_cards=True)
        card = self.save_card()
        # Successful requests only: in a test transaction the count of a refused one is rolled back with it.
        statuses = [
            self.send('/card-setups', provider_id=self.moyasar.id, consent=True).status_code
            for _request in range(GATEWAY_LIMIT + 1)
        ]
        self.assertEqual(statuses, [200] * GATEWAY_LIMIT + [429])
        for response in (self.start(), self.send(f'/cards/{card.id}/remove')):
            self.assert_error(response, 429, 'rate_limited')
        self.assertFalse(self.invoice.transaction_ids)
        self.assertEqual(self.gateway.count('DELETE', '/tokens/'), 0)

    def test_an_unreachable_gateway_keeps_the_card_and_a_strangers_removal_never_reaches_it(self):
        card = self.save_card()
        contact = self.env['res.partner'].create({'name': 'Contact', 'parent_id': self.customer.id})
        contacts_card = self.save_card(contact, token_id=THIRD_TOKEN_ID)
        _invoice, theirs = self.victim()
        for stranger in (theirs, contacts_card):
            self.assert_error(self.send(f'/cards/{stranger.id}/remove'), 404, 'not_found')
        self.assertEqual(self.gateway.sent, [])

        def unreachable(_path, _body):
            message = 'sk_live_secret unreachable'
            raise requests.exceptions.ConnectionError(message)
        self.gateway.on('DELETE', '/tokens/', unreachable)
        response = self.send(f'/cards/{card.id}/remove')
        self.assert_error(response, 409, 'card_not_removed')
        self.assertNotIn('sk_live_secret', response.text)
        self.assertNotIn(TOKEN_ID, response.text)
        self.assertTrue(card.active and theirs.active and contacts_card.active)
        self.assertEqual(card.provider_ref, TOKEN_ID)

    def test_a_contact_that_moved_keeps_a_later_payment_of_the_old_invoice_with_the_invoiced_customer(self):
        """The contact is invoiced under one customer, moves to another, and the first customer pays from its portal."""
        contact = self.env['res.partner'].create({'name': 'Moving contact', 'parent_id': self.other_customer.id})
        document = self.invoice_for(contact)
        new_customer = self.env['res.partner'].create({'name': 'New customer', 'is_company': True})
        contact.parent_id = new_customer
        payer_link, stranger_link = self.victim_link, self.statement_link(new_customer)

        started = self.start(document, payer_link)
        self.assertEqual(started.status_code, 200, started.text)
        transaction = document.transaction_ids
        transaction._set_done()
        transaction._post_process()
        self.assertEqual(document.payment_state in ('paid', 'in_payment'), True)

        self.assertEqual(self.items('/payments', stranger_link), [], 'another customer sees the payment')
        self.assertEqual([item['amount'] for item in self.items('/payments', payer_link)], [115.0])


@tagged('post_install', '-at_install', 'liwan')
class TestStatementStaffAttacks(StatementAttackCase):
    """The staff routes of the link against callers without the right to them."""

    def requests(self, customer):
        return [
            self.api(method, f'{STAFF}/{customer.id}{suffix}', json=None if method == 'GET' else {})
            for method, suffix in (('GET', ''), ('POST', ''), ('POST', '/rotate'), ('DELETE', ''))
        ]

    def sign_in(self, login, groups, company=None, role=None):
        password = f'{login}_pass_123'
        company = company or self.env.company
        user = new_test_user(
            self.env, login=login, password=password, groups=groups, company_id=company.id,
            company_ids=[Command.set([company.id])],
        )
        if role:
            self.env['liwan.access.assignment'].create({'user_id': user.id, 'role_id': role.id, 'company_id': company.id})
        self.authenticate(login, password)
        return user

    def assert_link_untouched(self, responses, statuses):
        for response in responses:
            self.assertIn(response.status_code, statuses, response.text)
            self.assertNotIn('access_token', response.text)
        statement, token = self.victim_link
        self.assertEqual(statement.exists(), statement)
        self.assertEqual(self.portal(link=(statement, token)).status_code, 200)

    def test_a_visitor_a_portal_user_and_a_plain_employee_reach_no_link(self):
        self.assert_link_untouched(self.requests(self.other_customer), {401, 403, 404})
        self.sign_in('attack_portal', 'base.group_portal')
        self.assert_link_untouched(self.requests(self.other_customer), {401, 403, 404})
        self.sign_in('attack_employee', 'liwan_core.group_employee', role=self.env.ref('liwan_core.role_employee'))
        self.assert_link_untouched(self.requests(self.other_customer), {403})

    def test_an_administrator_of_another_root_company_reaches_no_link_of_this_one(self):
        second_root = self.env['res.company'].create(company_values('Staff attack root'))
        self.sign_in(
            'attack_other_root', 'liwan_core.group_employee', company=second_root,
            role=self.env.ref('liwan_core.role_system_admin'),
        )
        shared = self.requests(self.other_customer)
        self.assert_link_untouched(shared, {403})
