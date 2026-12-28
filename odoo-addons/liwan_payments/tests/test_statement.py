# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The statement portal: one secret link per customer, and nothing but that customer's data behind it."""
from datetime import timedelta
from unittest.mock import patch

from psycopg2.errors import SerializationFailure, UniqueViolation

from odoo import SUPERUSER_ID, Command, api, fields
from odoo.exceptions import MissingError, ValidationError
from odoo.tests import new_test_user, tagged
from odoo.tools import mute_logger

from .common import branch_values, company_values
from .test_gateway_callbacks import captured_logs
from .test_moyasar import CHECKOUT_URL, CREDENTIALS, LIVE_KEY, WEBHOOK_SECRET
from .test_payer import CLIENT_SECRET, INVOICE_KEYS
from .test_saved_cards import (
    OTHER_TOKEN_ID,
    TOKEN_ID,
    CommittedChargeCase,
    FakeGateway,
    SavedCardCase,
)
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_payments.models import statement_service
from odoo.addons.liwan_payments.models.payer_service import CheckoutOpen
from odoo.addons.liwan_payments.models.statement_service import (
    GATEWAY_LIMIT,
    GATEWAY_SCOPE,
    STATEMENT_LIMIT,
    STATEMENT_SCOPE,
    StatementConflict,
)

PUBLIC = '/api/v1/public/payments/statements'
STAFF = '/api/v1/payments/statements'
PUBLISHABLE_KEY = 'pk_live_moyasar_public_by_design'
STATEMENT_KEYS = {
    'id', 'merchant', 'company_contact', 'company_vat', 'company_registry', 'customer_name', 'balances', 'cards',
    'card_provider_id',
}
STATEMENT_INVOICE_KEYS = {
    'id', 'number', 'date', 'due_date', 'currency', 'amount_total', 'credit', 'amount_due', 'status', 'overdue',
}
STATEMENT_PAYMENT_KEYS = {'reference', 'date', 'kind', 'amount', 'currency', 'online', 'invoice_numbers'}
LINK_KEYS = {'customer_id', 'issued_at', 'path', 'can_issue'}
LOGGERS = ('odoo.addons.liwan_payments', 'odoo.addons.liwan_api', 'odoo.addons.payment')
UNKNOWN_ID = 999999999


class StatementCase(SavedCardCase):
    """The saved-card fixture plus the customer's statement link and a second customer."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.moyasar.sudo().write({'moyasar_publishable_key': PUBLISHABLE_KEY})
        cls.other_customer = cls.env['res.partner'].create({'name': 'Other customer', 'is_company': True})
        cls.statement, cls.token = cls.statement_link()

    def setUp(self):
        super().setUp()
        self.gateway.on('POST', '/intention/', lambda _path, _body: (
            200, {'intention_order_id': 987654, 'client_secret': CLIENT_SECRET},
        ))

    def portal(self, suffix='', link=None, **query):
        """GET a page of the statement of ``link`` (statement, token), the fixture's by default."""
        statement, token = link or (self.statement, self.token)
        extra = ''.join(f'&{key}={value}' for key, value in query.items())
        return self.api('GET', f'{PUBLIC}/{statement.id}{suffix}?access_token={token}{extra}')

    def send(self, suffix, link=None, **body):
        """POST to the statement of ``link`` with its token in the body."""
        statement, token = link or (self.statement, self.token)
        return self.api('POST', f'{PUBLIC}/{statement.id}{suffix}', json={'access_token': token, **body})

    def start(self, document=None, link=None, **overrides):
        body = {'provider_id': self.paymob.id, 'payment_method_id': self.card.id, **overrides}
        return self.send(f'/invoices/{(document or self.invoice).id}/transactions', link, **body)

    def settle_by_credit(self, document=None, link=None, **body):
        """The customer's word to close an invoice its credit covers."""
        return self.send(f'/invoices/{(document or self.invoice).id}/settlement', link, **body)

    def items(self, suffix, link=None, **query):
        response = self.portal(suffix, link, **query)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['items']

    def set_options(self, **options):
        model = self.env['liwan.payments.settings']
        row = model._liwan_for(self.env.company)
        if row:
            row.write(options)
        else:
            model.create({'company_id': self.env.company.id, **options})

    def assert_error(self, response, status, code):
        self.assertEqual((response.status_code, response.json()['code']), (status, code), response.text)

    def counted(self, scope, reads, statement=None):
        """Set how many requests of the statement's link the current minute has seen in ``scope``."""
        self.env['liwan.api.public.limit'].create({
            'scope': scope, 'res_id': (statement or self.statement).id, 'window_start': fields.Datetime.now(), 'reads': reads,
        })

    def pay_online(self, document, amount=115.0):
        """A Paymob payment of ``document`` by the one it was issued to, settled and recorded."""
        tx = self.paymob_transaction(amount, invoice_ids=[Command.set(document.ids)])
        tx.partner_id = document.partner_id
        tx._set_done()
        tx._post_process()
        return tx.payment_id


@tagged('post_install', '-at_install', 'liwan')
class TestStatementAccess(StatementCase):
    """Every refused access is one and the same answer; a valid link is told what is wrong."""

    def assert_same_404(self, responses):
        for response in responses:
            self.assert_error(response, 404, 'not_found')
            self.assertNotIn('set-cookie', {key.lower() for key in response.headers})
        self.assertEqual(len({response.content for response in responses}), 1)

    def every_route(self, link=None):
        """One well-formed request to each of the nine routes."""
        card = self.save_card(token_id=OTHER_TOKEN_ID)
        return [
            self.portal(link=link), self.portal('/invoices', link), self.portal(f'/invoices/{self.invoice.id}', link),
            self.portal('/payments', link), self.start(link=link), self.settle_by_credit(link=link),
            self.send('/card-setups', link, provider_id=self.moyasar.id, consent=True),
            self.send('/cards', link, provider_id=self.moyasar.id, state='1.2', token_id=TOKEN_ID),
            self.send(f'/cards/{card.id}/remove', link),
        ]

    def test_an_unknown_id_and_every_wrong_token_are_the_same_404_on_every_route(self):
        unknown = self.env['liwan.payments.statement'].browse(UNKNOWN_ID)
        other = self.statement_link(self.other_customer)
        responses = self.every_route((unknown, self.token)) + self.every_route((self.statement, 'wrong-token'))
        responses += [
            self.portal(link=(self.statement, other[1])),
            self.portal(link=(other[0], self.token)),
            self.portal(link=(self.statement, '')),
            self.portal(link=(self.statement, 'أ')),
            self.portal(link=(self.statement, 'x' * 129)),
            self.api('GET', f'{PUBLIC}/{self.statement.id}'),
            self.api('GET', f'{PUBLIC}/{2 ** 31}?access_token={self.token}'),
            self.api('GET', f'{PUBLIC}/{10 ** 30}?access_token={self.token}'),
            self.api('GET', f'{PUBLIC}/0?access_token={self.token}'),
            self.send('/card-setups', access_token=['x']),
            self.send('/card-setups', access_token='أ'),
        ]
        self.assert_same_404(responses)

    def test_a_rotated_a_revoked_a_switched_off_and_a_moved_link_are_the_same_404(self):
        service = self.env['liwan.payments.service']
        company = self.env.company
        reference = self.portal(link=(self.statement, 'wrong-token'))
        old = (self.statement, self.token)

        service._liwan_statement_rotate(self.customer, company)
        rotated = self.every_route(old)
        fresh = self.statement_link()
        self.assertEqual((fresh[0], fresh[1] != self.token), (self.statement, True))
        self.assertEqual(self.portal(link=fresh).status_code, 200)

        self.set_options(statement_portal=False)
        switched_off = self.every_route(fresh)
        self.set_options(statement_portal=True)
        set_probe_feature(self, key='payments.enabled', enabled=False)
        no_feature = self.every_route(fresh)
        set_probe_feature(self, key='payments.enabled')
        self.assertEqual(self.portal(link=fresh).status_code, 200)

        with self.join_before_the_refusal():
            self.customer.parent_id = self.other_customer
        moved = self.every_route(fresh)
        self.customer.parent_id = False
        self.assertEqual(self.portal(link=fresh).status_code, 200)

        gone = (self.env['liwan.payments.statement'].browse(self.statement.id), fresh[1])
        service._liwan_statement_revoke(self.customer, company)
        revoked = self.every_route(gone)
        self.assert_same_404([reference, *rotated, *switched_off, *no_feature, *moved, *revoked])

    def test_a_token_that_cannot_be_decrypted_opens_nothing_and_is_not_logged(self):
        self.statement.token_enc = 'k1.not-a-token'
        with captured_logs(*LOGGERS) as lines:
            response = self.portal()
        self.assert_same_404([response, self.portal(link=(self.statement, 'wrong-token'))])
        self.assertTrue(any(f'statement {self.statement.id}' in line for line in lines))
        self.assertFalse(any(self.token in line or 'not-a-token' in line for line in lines))

    def test_the_invoice_and_card_of_another_customer_are_the_404_of_a_missing_one(self):
        foreign_invoice = self.invoice_for(self.other_customer)
        foreign_card = self.save_card(self.other_customer)
        draft = self.customer_invoice(post=False)
        credit = self.customer_invoice(move_type='out_refund')
        responses = [self.portal(link=(self.statement, 'wrong-token'))]
        for document_id in (foreign_invoice.id, draft.id, credit.id, UNKNOWN_ID, 2 ** 31, 10 ** 30):
            document = self.env['account.move'].browse(document_id)
            responses += [self.portal(f'/invoices/{document_id}'), self.start(document), self.settle_by_credit(document)]
        responses += [self.send(f'/cards/{card_id}/remove') for card_id in (foreign_card.id, UNKNOWN_ID, 10 ** 30)]
        self.assert_same_404(responses)
        self.assertTrue(foreign_card.active)
        self.assertFalse((foreign_invoice | draft).transaction_ids)

    def test_a_link_is_counted_and_refused_past_its_budget(self):
        self.counted(STATEMENT_SCOPE, STATEMENT_LIMIT - 1)
        self.assertEqual(self.portal().status_code, 200)
        for response in (self.portal(), self.portal('/invoices'), self.portal('/payments'), self.start()):
            self.assert_error(response, 429, 'rate_limited')
        self.assertFalse(self.invoice.transaction_ids)
        # Another customer's link has its own budget, and a wrong token never reads this one's.
        self.assertEqual(self.portal(link=self.statement_link(self.other_customer)).status_code, 200)
        self.assert_error(self.portal(link=(self.statement, 'wrong-token')), 404, 'not_found')

    def test_the_routes_that_reach_a_gateway_have_a_smaller_budget(self):
        self.counted(GATEWAY_SCOPE, GATEWAY_LIMIT)
        card = self.save_card()
        for response in (
            self.start(), self.send('/card-setups', provider_id=self.moyasar.id, consent=True), self.send('/cards'),
            self.send(f'/cards/{card.id}/remove'),
        ):
            self.assert_error(response, 429, 'rate_limited')
        self.assertTrue(card.active)
        self.assertFalse(self.invoice.transaction_ids)
        self.assertEqual(self.portal().status_code, 200)

    def test_a_wrong_token_spends_nothing(self):
        self.portal(link=(self.statement, 'wrong-token'))
        self.send('/card-setups', link=(self.statement, 'wrong-token'))
        self.assertFalse(self.env['liwan.api.public.limit'].search([
            ('scope', 'in', (STATEMENT_SCOPE, GATEWAY_SCOPE)), ('res_id', '=', self.statement.id),
        ]))

    def test_the_portal_works_the_same_in_both_commercial_modes(self):
        for mode in ('saas', 'non_saas'):
            with self.subTest(mode=mode):
                self.set_commercial_mode(mode)
                self.assertEqual(self.portal().status_code, 200)
                self.assertEqual([item['id'] for item in self.items('/invoices', open='true')], [self.invoice.id])

    def test_no_answer_and_no_log_line_holds_a_gateway_token_a_key_or_the_link(self):
        self.set_options(statement_cards=True)
        card = self.save_card()
        with captured_logs(*LOGGERS) as lines:
            responses = [
                self.portal(), self.portal('/invoices'), self.portal(f'/invoices/{self.invoice.id}'), self.portal('/payments'),
                self.start(self.invoice_for(self.customer)), self.send(f'/cards/{card.id}/remove'),
                self.portal(link=(self.statement, self.token[:-1])),
            ]
        self.assertEqual([response.status_code for response in responses], [200] * 6 + [404], responses[4].text)
        answers = ''.join(response.text for response in responses)
        for secret in (TOKEN_ID, LIVE_KEY, WEBHOOK_SECRET, self.token, self.statement.token_enc, self.invoice.access_token):
            self.assertNotIn(secret, answers)
        logged = '\n'.join(lines)
        for secret in (TOKEN_ID, LIVE_KEY, WEBHOOK_SECRET, self.token, self.token[:-1], CLIENT_SECRET):
            self.assertNotIn(secret, logged)
        for response in responses:
            self.assertNotIn('set-cookie', {key.lower() for key in response.headers})


class StatementBooksCase(StatementCase):
    """The statement fixture with a branch and a second root company that keep their own books."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.root = cls.env.company
        cls.branch = cls.env['res.company'].create(branch_values('Statement branch', cls.root))
        cls.second_root = cls.env['res.company'].create(company_values('Statement second root'))
        cls.books = {company: cls.open_books(company) for company in (cls.branch, cls.second_root)}

    @classmethod
    def open_books(cls, company, chart_of=None, series='49'):
        """The accounts and journals an invoice and a payment of ``company`` need.

        The accounts are ``chart_of``'s, or its own; ``series`` starts their codes, which are unique in an establishment, and
        ends the code of the sales journal, which is unique there too.
        """
        env = cls.env['res.company'].with_company(company).env
        chart = chart_of or company
        accounts = {
            kind: env['account.account'].with_company(chart).create({
                'name': f'Statement {kind}', 'code': f'{series}{code}', 'account_type': kind, 'reconcile': kind == 'asset_receivable',
                'company_ids': [Command.set(chart.ids)],
            })
            for kind, code in (('income', '0100'), ('asset_receivable', '0200'), ('asset_cash', '0300'), ('asset_current', '0400'))
        }
        env['account.journal'].create({'name': 'Statement sales', 'code': f'SS{series}', 'type': 'sale', 'company_id': company.id})
        bank = env['account.journal'].create({
            'name': 'Statement bank', 'code': 'BSTM', 'type': 'bank', 'company_id': company.id,
            'default_account_id': accounts['asset_cash'].id,
        })
        (bank.inbound_payment_method_line_ids | bank.outbound_payment_method_line_ids).payment_account_id = accounts['asset_current']
        return {**accounts, 'bank': bank}

    def invoice_in(self, company, partner):
        books = self.books[company]
        partner.with_company(company).property_account_receivable_id = books['asset_receivable']
        document = self.env['account.move'].with_company(company).create({
            'move_type': 'out_invoice', 'partner_id': partner.id, 'currency_id': self.env.ref('base.SAR').id,
            'invoice_date': '2026-10-28', 'invoice_date_due': '2026-11-27',
            'invoice_line_ids': [Command.create({
                'name': 'Service', 'quantity': 1, 'price_unit': 115.0, 'account_id': books['income'].id, 'tax_ids': [],
            })],
        })
        document.action_post()
        return document

    def payment_in(self, company, partner, payment_type='inbound', date='2026-11-01', **values):
        journal = self.books[company]['bank'] if company in self.books else self.env['account.journal'].search([
            ('company_id', '=', company.id), ('type', 'in', ('bank', 'cash')),
        ], limit=1)
        payment = self.env['account.payment'].with_company(company).create({
            'payment_type': payment_type, 'partner_type': 'customer', 'partner_id': partner.id, 'amount': 50.0, 'date': date,
            'currency_id': self.env.ref('base.SAR').id, 'journal_id': journal.id, **values,
        })
        payment.action_post()
        self.assertIn(payment.state, ('in_process', 'paid'))
        return payment

    def moving_contact(self):
        """A contact of the second customer, and the customer it will move to."""
        return self.env['res.partner'].create([
            {'name': 'Moving contact', 'parent_id': self.other_customer.id}, {'name': 'New customer', 'is_company': True},
        ])

    def allocate(self, payment, document):
        """Match ``payment`` with ``document`` in the ledger, as Finance does: ``invoice_ids`` is not filled."""
        (payment.move_id.line_ids | document.line_ids).filtered(
            lambda line: line.account_id.account_type == 'asset_receivable',
        ).reconcile()
        self.assertEqual((payment.invoice_ids, payment.reconciled_invoice_ids), (self.env['account.move'], document))


@tagged('post_install', '-at_install', 'liwan')
class TestStatementContents(StatementBooksCase):
    """What the holder of a link reads: the customer's own invoices, payments and cards of the company tree."""

    def test_the_first_screen_shows_the_merchant_the_balance_and_the_cards(self):
        self.root.write({'phone': '+966114445555', 'email': 'billing@liwan.test', 'company_registry': '1010999999'})
        second = self.invoice_for(self.customer)
        self.pay_online(second, 40.0)
        self.pay_online(self.invoice_for(self.customer))
        card = self.save_card()
        body = self.portal().json()
        self.assertEqual(set(body), STATEMENT_KEYS)
        self.assertEqual(
            (body['id'], body['merchant'], body['customer_name']), (self.statement.id, self.root.name, self.customer.name),
        )
        self.assertEqual(body['company_contact'], {'phone': '+966114445555', 'email': 'billing@liwan.test'})
        self.assertEqual(body['company_registry'], '1010999999')
        self.assertEqual(body['balances'], [{'currency': 'SAR', 'credit': 0.0, 'amount_due': 190.0}])
        self.assertEqual(body['cards'], [{'id': card.id, 'brand': 'card', 'last_four': '1111'}])
        self.assertNotIn(self.customer.email, self.portal().text)

    def test_a_customer_with_nothing_sees_an_empty_statement(self):
        link = self.statement_link(self.other_customer)
        body = self.portal(link=link).json()
        self.assertEqual((body['balances'], body['cards']), ([], []))
        for suffix in ('/invoices', '/payments'):
            self.assertEqual(self.portal(suffix, link).json(), {'items': [], 'total': 0})

    def test_a_new_card_is_offered_only_where_the_company_allows_it_and_a_gateway_can_keep_it(self):
        self.assertIsNone(self.portal().json()['card_provider_id'], 'saving a card is off by default')
        self.set_options(statement_cards=True)
        self.assertEqual(self.portal().json()['card_provider_id'], self.moyasar.id)
        self.moyasar.sudo().moyasar_publishable_key = False
        self.assertIsNone(self.portal().json()['card_provider_id'])
        self.moyasar.sudo().write({'moyasar_publishable_key': PUBLISHABLE_KEY, 'state': 'disabled'})
        self.assertIsNone(self.portal().json()['card_provider_id'])

    def test_open_invoices_come_by_due_date_and_all_of_them_newest_first(self):
        today = fields.Date.today()
        late = self.invoice_for(self.customer)
        self.invoice.invoice_date_due = today + timedelta(days=20)
        late.invoice_date_due = today - timedelta(days=1)
        paid = self.customer_invoice()
        self.pay_online(paid)
        open_items = self.items('/invoices', open='true')
        self.assertEqual([item['id'] for item in open_items], [late.id, self.invoice.id])
        self.assertEqual(set(open_items[0]), STATEMENT_INVOICE_KEYS)
        self.assertEqual([item['overdue'] for item in open_items], [True, False])
        self.assertEqual(
            (open_items[0]['number'], open_items[0]['amount_total'], open_items[0]['amount_due'], open_items[0]['status']),
            (late.name, 115.0, 115.0, 'payable'),
        )
        everything = self.items('/invoices')
        self.assertEqual([item['id'] for item in everything], [paid.id, late.id, self.invoice.id])
        self.assertEqual((everything[0]['status'], everything[0]['amount_due'], everything[0]['overdue']), ('paid', 0.0, False))
        page = self.portal('/invoices', limit=1, offset=1).json()
        self.assertEqual(([item['id'] for item in page['items']], page['total']), ([late.id], 3))
        self.assertEqual(self.portal('/invoices', offset=10 ** 30).json()['items'], [])
        self.assert_error(self.portal('/invoices', open='maybe'), 422, 'invalid')
        self.assert_error(self.portal('/invoices', limit='x'), 422, 'invalid')

    def test_an_invoice_whose_payment_is_on_its_way_is_not_overdue(self):
        self.invoice.invoice_date_due = fields.Date.today() - timedelta(days=1)
        self.paymob_transaction(115.0, invoice_ids=[Command.set(self.invoice.ids)])._set_pending()
        item = self.items('/invoices', open='true')[0]
        self.assertEqual((item['status'], item['overdue'], item['amount_due']), ('processing', False, 115.0))

    def test_an_invoice_opens_as_on_its_own_pay_page(self):
        body = self.portal(f'/invoices/{self.invoice.id}').json()
        self.assertEqual(set(body), INVOICE_KEYS | {'credit', 'settleable'})
        self.assertEqual(body, {**self.api('GET', self.summary_url()).json(), 'credit': 0.0, 'settleable': False})

    def test_payments_and_refunds_come_newest_first_with_the_invoices_they_paid(self):
        paid = self.pay_online(self.invoice)
        paid.date = '2026-11-10'
        refund = self.payment_in(self.root, self.customer, 'outbound', '2026-11-12')
        draft = self.env['account.payment'].create({
            'payment_type': 'inbound', 'partner_type': 'customer', 'partner_id': self.customer.id, 'amount': 5.0,
        })
        body = self.portal('/payments').json()
        self.assertEqual(body['total'], 2)
        self.assertEqual([set(item) for item in body['items']], [STATEMENT_PAYMENT_KEYS] * 2)
        self.assertEqual(
            [(item['kind'], item['amount'], item['online'], item['invoice_numbers'], item['date']) for item in body['items']],
            [('refund', 50.0, False, [], '2026-11-12'), ('payment', 115.0, True, [self.invoice.name], '2026-11-10')],
        )
        self.assertEqual([item['reference'] for item in body['items']], [refund.name, paid.name])
        self.assertNotEqual(draft.state, 'paid')
        self.assertEqual(self.portal('/payments', limit=1, offset=1).json()['items'], body['items'][1:])

    def test_a_link_shows_its_customer_in_its_root_company_and_branches_and_nothing_else(self):
        """Two customers, two root companies and a branch: each link sees its own cell of the matrix."""
        customers = (self.customer, self.other_customer)
        invoices, payments, cards = {}, {}, {}
        for customer in customers:
            invoices[customer, self.root] = self.invoice if customer == self.customer else self.invoice_for(customer)
            payments[customer, self.root] = self.payment_in(self.root, customer)
            for company in (self.branch, self.second_root):
                invoices[customer, company] = self.invoice_in(company, customer)
                payments[customer, company] = self.payment_in(company, customer)
        second_gateway = self.env['payment.provider'].search([
            ('code', '=', 'moyasar'), ('company_id', '=', self.second_root.id),
        ], limit=1)
        second_gateway.sudo().write({**CREDENTIALS, 'state': 'enabled', 'is_published': True})
        for index, customer in enumerate(customers):
            cards[customer, self.root] = self.save_card(customer, token_id=f'token_root_{index}')
            cards[customer, self.second_root] = self.save_card(customer, second_gateway, token_id=f'token_second_{index}')
        for customer in customers:
            for root, companies in ((self.root, (self.root, self.branch)), (self.second_root, (self.second_root,))):
                with self.subTest(customer=customer.name, root=root.name):
                    link = self.statement_link(customer, root)
                    own = [invoices[customer, company] for company in companies]
                    self.assertEqual({item['id'] for item in self.items('/invoices', link)}, {document.id for document in own})
                    self.assertEqual({item['id'] for item in self.items('/invoices', link, open='true')}, {document.id for document in own})
                    listed = [item['reference'] for item in self.items('/payments', link)]
                    self.assertEqual(sorted(listed), sorted(payments[customer, company].name for company in companies))
                    body = self.portal(link=link).json()
                    self.assertEqual([card['id'] for card in body['cards']], [cards[customer, root].id])
                    self.assertEqual(body['merchant'], root.name)
                    # Each company holds a 115 invoice and an unallocated receipt of 50.
                    self.assertEqual(body['balances'], [
                        {'currency': 'SAR', 'credit': 50.0 * len(companies), 'amount_due': 65.0 * len(companies)},
                    ])
                    for cell, document in invoices.items():
                        expected = 200 if cell[0] == customer and cell[1] in companies else 404
                        self.assertEqual(self.portal(f'/invoices/{document.id}', link).status_code, expected, cell)
                    for cell, card in cards.items():
                        if cell != (customer, root):
                            self.assert_error(self.send(f'/cards/{card.id}/remove', link), 404, 'not_found')
        self.assertTrue(all(card.active for card in cards.values()))

    def test_the_rows_of_an_archived_branch_leave_the_statement(self):
        invoice, payment = self.invoice_in(self.branch, self.customer), self.payment_in(self.branch, self.customer)
        invoice._portal_ensure_token()
        self.assertEqual({item['id'] for item in self.items('/invoices')}, {self.invoice.id, invoice.id})
        self.assertIn(payment.name, [item['reference'] for item in self.items('/payments')])
        self.assertEqual(self.portal().json()['balances'], [{'currency': 'SAR', 'credit': 50.0, 'amount_due': 180.0}])
        self.branch.active = False
        for query in ({}, {'open': 'true'}):
            self.assertEqual({item['id'] for item in self.items('/invoices', **query)}, {self.invoice.id})
        self.assertEqual(self.items('/payments'), [])
        # The credit is one net of the whole establishment: only the archived branch's invoice is no longer asked for.
        self.assertEqual(self.portal().json()['balances'], [{'currency': 'SAR', 'credit': 50.0, 'amount_due': 65.0}])
        for response in (self.portal(f'/invoices/{invoice.id}'), self.start(invoice), self.settle_by_credit(invoice)):
            self.assert_error(response, 404, 'not_found')
        self.assertFalse(invoice.transaction_ids)
        own_link = self.api('GET', self.summary_url(invoice))
        self.assertEqual((own_link.status_code, own_link.json()['amount_due']), (200, 115.0), own_link.text)

    def test_a_debt_in_an_archived_branch_still_reduces_the_credit(self):
        self.payment_in(self.root, self.customer)
        self.customer.with_company(self.branch).property_account_receivable_id = self.books[self.branch]['asset_receivable']
        self.payment_in(self.branch, self.customer, payment_type='outbound', amount=20.0)
        self.branch.active = False
        self.assertEqual(self.portal().json()['balances'], [{'currency': 'SAR', 'credit': 30.0, 'amount_due': 85.0}])

    def test_a_contact_that_moved_takes_no_invoice_payment_or_card_to_its_new_customer(self):
        contact = self.env['res.partner'].create({'name': 'Moving contact', 'parent_id': self.other_customer.id})
        document = self.invoice_for(contact)
        payment = self.pay_online(document)
        card = self.save_card(contact)
        new_customer = self.env['res.partner'].create({'name': 'New customer', 'is_company': True})
        contact.parent_id = new_customer
        old, new = self.statement_link(self.other_customer), self.statement_link(new_customer)
        self.assertEqual([item['id'] for item in self.items('/invoices', old)], [document.id])
        self.assertEqual([item['reference'] for item in self.items('/payments', old)], [payment.name])
        self.assertEqual((self.items('/invoices', new), self.items('/payments', new)), ([], []))
        self.assertEqual(self.portal(f'/invoices/{document.id}', new).status_code, 404)
        self.assertEqual(self.portal(link=new).json()['cards'], [])
        self.assert_error(self.send(f'/cards/{card.id}/remove', new), 404, 'not_found')

    def references(self, link):
        return [item['reference'] for item in self.items('/payments', link)]

    def test_a_payment_made_after_the_contact_moved_stays_with_the_customer_of_the_invoice(self):
        """The payment is booked on the customer of the invoice it settles, not on the contact's present one."""
        contact = self.env['res.partner'].create({'name': 'Moving contact', 'parent_id': self.other_customer.id})
        document = self.invoice_for(contact)
        new_customer = self.env['res.partner'].create({'name': 'New customer', 'is_company': True})
        contact.parent_id = new_customer
        payment = self.pay_online(document)
        self.assertEqual((payment.partner_id, payment.invoice_ids), (self.other_customer, document))
        self.assertEqual(self.references(self.statement_link(new_customer)), [])
        old = self.items('/payments', self.statement_link(self.other_customer))
        self.assertEqual([(item['reference'], item['invoice_numbers']) for item in old], [(payment.name, [document.name])])

    def invoice_ids(self, link):
        return {item['id'] for item in self.items('/invoices', link)}

    def test_the_statement_follows_the_books_when_a_contact_becomes_independent(self):
        """Stock books a contact's invoice on its customer and a receipt made on the contact on the contact itself.

        So once the contact leaves, or is made a company under its parent, the receipt is its own; the invoice stays.
        """
        customer, stranger = self.statement_link(self.other_customer), (self.statement, self.token)
        documents = self.env['account.move']
        for change in ({'parent_id': False}, {'is_company': True}):
            with self.subTest(change=change):
                contact = self.env['res.partner'].create({'name': 'Leaving contact', 'parent_id': self.other_customer.id})
                document = self.invoice_for(contact)
                documents |= document
                receipt = self.payment_in(self.root, contact)
                self.assertEqual((self.invoice_ids(customer), self.references(customer)), (set(documents.ids), [receipt.name]))

                contact.write(change)
                own = self.statement_link(contact)
                self.assertEqual((self.invoice_ids(customer), self.references(customer)), (set(documents.ids), []))
                self.assertEqual((self.invoice_ids(own), self.references(own)), (set(), [receipt.name]))
                self.assertEqual((self.invoice_ids(stranger), self.references(stranger)), ({self.invoice.id}, []))
                self.assertEqual(self.portal(f'/invoices/{document.id}', own).status_code, 404)
                self.assertEqual(self.portal(f'/invoices/{document.id}', stranger).status_code, 404)

    def assert_booked_on_the_invoiced_customer(self, note):
        """The draft and the posted ``note`` have every item on the second customer."""
        for _state in ('draft', 'posted'):
            self.assertEqual(note.partner_id, self.other_customer)
            self.assertEqual([line.partner_id for line in note.line_ids], [self.other_customer] * len(note.line_ids))
            if note.state == 'draft':
                note.action_post()

    def test_a_note_made_after_the_contact_moved_is_booked_on_the_invoiced_customer(self):
        contact, new_customer = self.moving_contact()
        document = self.invoice_for(contact)
        early = document._reverse_moves([document._liwan_reversal_values()])
        self.assertEqual(early.partner_id, contact, 'a contact that still belongs to the customer stays addressed')
        early.unlink()
        contact.parent_id = new_customer
        note = document._reverse_moves([document._liwan_reversal_values()])
        self.assert_booked_on_the_invoiced_customer(note)
        invoice = note._reverse_moves()
        self.assert_booked_on_the_invoiced_customer(invoice)
        old, new = self.statement_link(self.other_customer), self.statement_link(new_customer)
        self.assertEqual((self.invoice_ids(old), self.invoice_ids(new)), ({document.id, invoice.id}, set()))
        self.assertEqual(self.portal(f'/invoices/{invoice.id}', new).status_code, 404)

    def test_a_debit_note_made_after_the_contact_moved_is_booked_on_the_invoiced_customer(self):
        if 'debit_origin_id' not in self.env['account.move']._fields:
            self.skipTest('stock account_debit_note is not installed')
        contact, new_customer = self.moving_contact()
        document = self.invoice_for(contact)
        contact.parent_id = new_customer
        # The copy stock's debit note wizard makes.
        note = document.copy({
            **document._liwan_reversal_values(), 'debit_origin_id': document.id, 'invoice_date': document.invoice_date,
        })
        self.assert_booked_on_the_invoiced_customer(note)
        old, new = self.statement_link(self.other_customer), self.statement_link(new_customer)
        self.assertEqual((self.invoice_ids(old), self.invoice_ids(new)), ({document.id, note.id}, set()))

    def test_a_contacts_receipt_that_settled_the_old_customers_invoice_is_shown_to_neither(self):
        contact, new_customer = self.moving_contact()
        document = self.invoice_for(self.other_customer)
        receipt = self.payment_in(self.root, contact, amount=500.0)
        self.allocate(receipt, document)
        old, new = self.statement_link(self.other_customer), self.statement_link(new_customer)
        self.assertEqual(
            [(item['reference'], item['invoice_numbers']) for item in self.items('/payments', old)], [(receipt.name, [document.name])],
        )
        contact.parent_id = new_customer
        self.assertEqual((self.references(old), self.references(new)), ([], []))
        self.assertEqual([item['amount_due'] for item in self.items('/invoices', old)], [0.0])
        self.other_customer.active = False
        self.assertEqual(self.references(new), [], 'the invoiced customer still counts once archived')
        contact.parent_id = False
        self.assertEqual(self.references(self.statement_link(contact)), [])

    def test_a_customer_that_becomes_a_contact_takes_its_contacts_invoices_along(self):
        customer = self.env['res.partner'].create({'name': 'Joining customer'})
        contact = self.env['res.partner'].create({'name': 'Its contact', 'parent_id': customer.id})
        documents = self.invoice_for(customer) | self.invoice_for(contact)
        payment = self.pay_online(documents[1])
        old, new = self.statement_link(customer), self.statement_link(self.other_customer)
        self.assertEqual((self.invoice_ids(old), self.references(old)), (set(documents.ids), [payment.name]))
        with self.join_before_the_refusal():
            customer.parent_id = self.other_customer
        self.assertEqual((self.invoice_ids(new), self.references(new)), (set(documents.ids), [payment.name]))
        self.assertEqual(self.portal(link=old).status_code, 404)
        customer.parent_id = False
        self.assertEqual((self.invoice_ids(old), self.references(old)), (set(), []), 're-booked entries do not come back')

    def test_an_archived_customer_keeps_its_link_and_its_rows(self):
        payment = self.pay_online(self.invoice)
        self.customer.active = False
        link = (self.statement, self.token)
        self.assertEqual((self.invoice_ids(link), self.references(link)), ({self.invoice.id}, [payment.name]))

    def test_a_payment_of_two_customers_invoices_is_shown_to_neither(self):
        payment = self.payment_in(self.root, self.customer)
        payment.invoice_ids = self.invoice_for(self.customer) | self.invoice_for(self.other_customer)
        self.assertEqual(self.references((self.statement, self.token)), [])
        self.assertEqual(self.references(self.statement_link(self.other_customer)), [])

    def test_a_payment_names_no_invoice_of_another_customer(self):
        foreign = self.invoice_for(self.other_customer)
        payment = self.payment_in(self.root, self.customer)
        self.allocate(payment, foreign)
        self.assertEqual(self.references((self.statement, self.token)), [])
        self.assertEqual(self.references(self.statement_link(self.other_customer)), [])


@tagged('post_install', '-at_install', 'liwan')
class TestStatementActions(StatementCase):
    """Paying an invoice and managing cards from the portal."""

    def test_an_invoice_is_paid_through_the_same_start_as_its_own_link(self):
        response = self.start()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(set(response.json()), {'redirect'})
        self.assertNotIn('set-cookie', {key.lower() for key in response.headers})
        tx = self.invoice.transaction_ids
        self.assertEqual((len(tx), tx.amount, tx.partner_id, tx.provider_id), (1, 115.0, self.customer, self.paymob))
        self.assert_error(self.start(), 409, 'payment_in_progress')

    def test_the_portal_and_the_invoice_link_never_open_two_checkouts(self):
        self.invoice._portal_ensure_token()
        self.assertEqual(self.start().status_code, 200)
        by_link = self.api('POST', self.start_url(), json={
            'access_token': self.invoice.access_token, 'provider_id': self.paymob.id, 'payment_method_id': self.card.id,
        })
        self.assert_error(by_link, 409, 'payment_in_progress')
        self.assertEqual(len(self.invoice.transaction_ids), 1)

    def test_a_start_that_cannot_run_says_why(self):
        self.assert_error(self.start(amount=1), 422, 'unknown_field')
        self.assert_error(self.start(provider_id='x'), 422, 'invalid')
        self.assert_error(self.start(payment_method_id=UNKNOWN_ID), 422, 'payment_unavailable')
        self.assertEqual(self.api('POST', f'{PUBLIC}/{self.statement.id}/card-setups', json={'self': 1}).status_code, 422)
        paid = self.invoice_for(self.customer)
        self.pay_online(paid)
        self.assert_error(self.start(paid), 409, 'not_payable')
        self.assertFalse(self.invoice.transaction_ids)

    def test_a_read_only_company_takes_no_payment_and_keeps_the_card(self):
        card = self.save_card()
        self.env['liwan.tenant.branch'].create({
            'branch_uid': 'statement-ro', 'company_id': self.env.company.id, 'operation_id': 'op-statement', 'read_only': True,
        })
        self.assertEqual(self.portal().status_code, 200)
        self.assert_error(self.start(), 422, 'payment_unavailable')
        self.assert_error(self.send(f'/cards/{card.id}/remove'), 409, 'card_not_removed')
        self.assertTrue(card.active)
        self.assertEqual(self.gateway.count('DELETE', '/tokens/'), 0)

    def test_a_card_is_removed_at_the_gateway_first(self):
        card = self.save_card()
        response = self.send(f'/cards/{card.id}/remove')
        self.assertEqual((response.status_code, response.json()), (200, {'removed': True}))
        self.assertEqual(self.gateway.count('DELETE', f'/tokens/{TOKEN_ID}'), 1)
        self.assertFalse(card.active)
        self.assertEqual(self.portal().json()['cards'], [])
        self.assert_error(self.send(f'/cards/{card.id}/remove'), 404, 'not_found')
        self.assert_error(self.send(f'/cards/{self.save_card(token_id=OTHER_TOKEN_ID).id}/remove', card=1), 422, 'unknown_field')

    def test_a_card_the_gateway_keeps_stays_here(self):
        card = self.save_card()
        self.gateway.on('DELETE', '/tokens/', lambda _path, _body: (500, {}))
        self.assert_error(self.send(f'/cards/{card.id}/remove'), 409, 'card_not_removed')
        self.assertEqual((card.active, card.provider_ref), (True, TOKEN_ID))
        self.assertEqual([item['id'] for item in self.portal().json()['cards']], [card.id])

    def test_a_card_is_saved_for_the_customer_and_pays_the_invoice_of_its_contact(self):
        self.set_options(statement_cards=True)
        state = self.send('/card-setups', provider_id=self.moyasar.id, consent=True).json()['state']
        self.gateway.on('GET', '/tokens/', lambda _path, _body: (200, {
            'id': TOKEN_ID, 'status': 'active', 'brand': 'visa', 'last_four': '1111', 'metadata': {'liwan_setup': state},
        }))
        saved = self.send('/cards', provider_id=self.moyasar.id, state=state, token_id=TOKEN_ID)
        self.assertEqual(saved.status_code, 200, saved.text)
        card = self.env['payment.token'].browse(saved.json()['card']['id'])
        self.assertEqual((card.partner_id, card.company_id), (self.customer, self.env.company))
        contact = self.env['res.partner'].create({'name': 'Contact', 'parent_id': self.customer.id})
        self.assertEqual(self.charge(self.invoice_for(contact))['state'], 'paid')


@tagged('post_install', '-at_install', 'liwan')
class TestStatementLinks(StatementCase):
    """Staff manage the link with their right in the root company and, where the answer tells its address, in every branch."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.root = cls.env.company
        cls.branch = cls.env['res.company'].create(branch_values('Links branch', cls.root))
        cls.links_role = cls.role('statement_links', 'payments.links.manage', 'finance.invoices.read')
        cls.only_links_role = cls.role('statement_only_links', 'payments.links.manage')

    def everywhere(self, role):
        return {self.root: role, self.branch: role}

    def set_policy(self, mode, company=None, inherits=None, role=None):
        """Set the branch policy of ``company`` (the root), where the branch ``inherits`` takes ``role`` (the links role) from it."""
        company = company or self.root
        company.liwan_branch_access_mode = mode
        self.env['liwan.access.branch.rule'].search([('company_id', '=', company.id)]).unlink()
        if inherits:
            self.env['liwan.access.branch.rule'].create({
                'company_id': company.id, 'branch_id': inherits.id, 'inherit': True, 'role_ids': [Command.set((role or self.links_role).ids)],
            })

    def assert_told(self, told, in_root=True):
        """Whether every route that tells the link's address answers it, or none does.

        ``in_root``: whether the caller holds the right in the root, and so reads that a link is issued without its address.
        """
        for method, suffix in (('POST', ''), ('GET', ''), ('POST', '/rotate')):
            response = self.link(method, self.customer, suffix)
            if told:
                self.assertEqual(response.status_code, 200, response.text)
                self.assertTrue(response.json()['path'])
                self.assertIs(response.json()['can_issue'], True)
            elif method == 'GET' and in_root:
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(set(response.json()), LINK_KEYS)
                self.assertTrue(response.json()['issued_at'])
                self.assertEqual((response.json()['path'], response.json()['can_issue']), (None, False))
            else:
                self.assert_error(response, 403, 'link_access_required')
                self.assertEqual(response.json()['details'], {'capability': 'finance.invoices.read'})
                self.assertNotIn(self.branch.name, response.text)

    def staff(self, login, roles, home=None):
        """Sign in a new user who holds ``roles`` (company to role), working in ``home`` (the root by default)."""
        home = home or self.root
        password = f'{login}_pass_123'
        user = new_test_user(
            self.env, login=login, password=password, groups='liwan_core.group_employee', company_id=home.id,
            company_ids=[Command.set([home.id, *(company.id for company in roles)])],
        )
        self.env['liwan.access.assignment'].create([
            {'user_id': user.id, 'role_id': role.id, 'company_id': company.id} for company, role in roles.items()
        ])
        self.authenticate(login, password)
        return user

    def link(self, method='GET', customer=None, suffix='', **body):
        customer = customer or self.other_customer
        return self.api(method, f'{STAFF}/{customer.id}{suffix}', json=body if method != 'GET' else None)

    def test_a_link_is_issued_once_replaced_and_revoked(self):
        self.staff('statement_staff', self.everywhere(self.links_role))
        empty = {'customer_id': self.other_customer.id, 'issued_at': None, 'path': None, 'can_issue': True}
        self.assertEqual(self.link().json(), empty)
        issued = self.link('POST')
        self.assertEqual(issued.status_code, 200, issued.text)
        body = issued.json()
        self.assertEqual(set(body), LINK_KEYS)
        self.assertRegex(body['path'], r'^/pay/statement/\d+\?access_token=[\w-]+$')
        self.assertRegex(body['issued_at'], r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')
        self.assertEqual((self.link('POST').json(), self.link().json()), (body, body), 'issuing again returns the same link')

        def opens(path):
            return self.api('GET', path.replace('/pay/statement', PUBLIC)).status_code
        self.assertEqual(opens(body['path']), 200)
        rotated = self.link('POST', suffix='/rotate').json()
        self.assertNotEqual(rotated['path'], body['path'])
        self.assertEqual((opens(body['path']), opens(rotated['path'])), (404, 200))
        self.assertEqual(self.link('DELETE').json(), empty)
        self.assertEqual((opens(rotated['path']), self.link().json(), self.link('DELETE').json()), (404, empty, empty))
        self.assertEqual(self.link('POST', suffix='/rotate').status_code, 200, 'rotating issues a first link')

    def test_the_right_in_a_branch_alone_gives_no_link(self):
        self.staff('statement_branch', {self.branch: self.links_role}, home=self.branch)
        refused = [self.link(), self.link('POST'), self.link('POST', suffix='/rotate'), self.link('DELETE')]
        self.staff('statement_member', {self.branch: self.links_role, self.root: self.env.ref('liwan_core.role_employee')}, home=self.branch)
        refused.append(self.link('POST'))
        self.staff('statement_no_invoices', self.everywhere(self.only_links_role))
        refused.append(self.link('POST'))
        for response in refused:
            self.assert_error(response, 403, 'link_access_required')
            self.assertEqual(response.json()['details'], {'capability': 'finance.invoices.read'})
        self.assertFalse(self.env['liwan.payments.statement'].search([('partner_id', '=', self.other_customer.id)]))
        self.authenticate('api_emp', 'api_emp_pass_123')
        self.assert_error(self.link(), 403, 'forbidden')

    def test_a_link_issued_while_working_in_a_branch_belongs_to_the_root(self):
        self.staff('statement_both', {self.branch: self.links_role, self.root: self.links_role}, home=self.branch)
        issued = self.link('POST')
        self.assertEqual(issued.status_code, 200, issued.text)
        statement = self.env['liwan.payments.statement'].search([('partner_id', '=', self.other_customer.id)])
        self.assertEqual(statement.company_id, self.root)
        self.assertEqual(self.link().json(), issued.json())

    def test_the_address_is_told_to_who_holds_the_right_in_the_root_and_in_every_branch(self):
        employee = self.env.ref('liwan_core.role_employee')
        people = {
            'statement_outsider': {self.root: self.links_role},
            'statement_member': {self.root: self.links_role, self.branch: employee},
            'statement_granted': self.everywhere(self.links_role),
            'statement_branch_only': {self.root: employee, self.branch: self.links_role},
        }
        for login, roles in people.items():
            self.staff(login, roles, home=self.branch if login == 'statement_branch_only' else self.root)
        for mode, inherits, told in (
            ('isolated', None, {'statement_granted'}),
            ('delegated', None, {'statement_granted'}),
            ('inherited', self.branch, {'statement_granted', 'statement_member'}),
            # The branch opted out of the inheritance.
            ('inherited', None, {'statement_granted'}),
        ):
            self.set_policy(mode, inherits=inherits)
            for login in people:
                with self.subTest(mode=mode, inherits=bool(inherits), login=login):
                    self.authenticate(login, f'{login}_pass_123')
                    self.assert_told(login in told, in_root=login != 'statement_branch_only')

    def test_a_scope_kept_out_of_the_inheritance_refuses(self):
        self.staff('statement_strict', {self.root: self.links_role, self.branch: self.env.ref('liwan_core.role_employee')})
        self.set_policy('inherited', inherits=self.branch)
        self.assert_told(True)
        # The scope of liwan_finance, which a standalone install lacks.
        service = type(self.env['liwan.access.service'])
        definitions = service._liwan_branch_strict_definitions
        self.patch(service, '_liwan_branch_strict_definitions', lambda model: {**definitions(model), 'finance': ('finance.', ())})
        self.env['liwan.access.branch.strict'].create({'company_id': self.root.id, 'scope': 'finance'})
        self.assert_told(False)

    def test_the_right_in_one_of_two_branches_is_not_enough(self):
        sibling = self.env['res.company'].create(branch_values('Links sibling branch', self.root))
        employee = self.env.ref('liwan_core.role_employee')
        self.staff('statement_one_branch', {**self.everywhere(self.links_role), sibling: employee})
        self.assert_told(False)
        self.set_policy('inherited', inherits=self.branch)
        self.assert_told(False)
        self.staff('statement_both_branches', {**self.everywhere(self.links_role), sibling: self.links_role})
        self.assert_told(True)

    def test_a_branch_of_a_branch_counts_by_the_policy_of_the_branch_above_it(self):
        lower = self.env['res.company'].create(branch_values('Links lower branch', self.branch))
        self.staff('statement_upper', self.everywhere(self.links_role))
        self.assert_told(False)
        self.staff('statement_lower', {**self.everywhere(self.links_role), lower: self.env.ref('liwan_core.role_employee')})
        self.assert_told(False)
        self.set_policy('inherited', self.branch, inherits=lower)
        self.assert_told(True)

    def test_an_archived_branch_does_not_count(self):
        self.staff('statement_archived', {self.root: self.links_role})
        self.assert_told(False)
        self.branch.active = False
        self.assert_told(True)

    def test_the_right_in_the_root_alone_revokes_a_link(self):
        self.set_policy('isolated')
        self.staff('statement_revoker', {self.root: self.links_role})
        response = self.link('DELETE', self.customer)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {'customer_id': self.customer.id, 'issued_at': None, 'path': None, 'can_issue': False})
        self.assertEqual(self.link(customer=self.customer).json(), response.json())
        self.assertFalse(self.statement.exists())

    def test_a_system_administrator_is_told_the_address_only_where_every_company_allows_it(self):
        admin = self.env.ref('liwan_core.role_system_admin')
        self.staff('statement_root_admin', {self.root: admin})
        self.staff('statement_admin', self.everywhere(admin))
        self.assert_told(False, in_root=False)
        self.set_options(system_admin_links=True)
        self.assert_told(False)
        self.env['liwan.payments.settings'].create({'company_id': self.branch.id, 'system_admin_links': True})
        for mode in ('delegated', 'isolated'):
            self.set_policy(mode)
            for login, told in (('statement_admin', True), ('statement_root_admin', False)):
                with self.subTest(mode=mode, login=login):
                    self.authenticate(login, f'{login}_pass_123')
                    self.assert_told(told)

    def test_a_system_administrator_role_a_branch_inherits_counts_with_the_setting_of_the_branch(self):
        admin = self.env.ref('liwan_core.role_system_admin')
        self.staff('statement_central_admin', {self.root: admin, self.branch: self.env.ref('liwan_core.role_employee')})
        self.set_options(system_admin_links=True)
        self.set_policy('inherited', inherits=self.branch, role=admin)
        self.assert_told(False)
        self.env['liwan.payments.settings'].create({'company_id': self.branch.id, 'system_admin_links': True})
        self.assert_told(True)

    def test_each_administrator_right_is_needed_in_every_branch_even_when_the_root_grants_both(self):
        links, roles, settings = 'payments.links.manage', 'access.roles.manage', 'payments.settings.manage'
        administrator = self.role('statement_all_admin_rights', links, roles, settings)
        self.set_options(system_admin_links=True)
        self.env['liwan.payments.settings'].create({'company_id': self.branch.id, 'system_admin_links': True})
        for missing, held in (('roles', settings), ('settings', roles)):
            with self.subTest(missing=missing):
                partial = self.role(f'statement_without_{missing}', links, held)
                user = self.staff(f'statement_without_{missing}', {self.root: administrator, self.branch: partial})
                access = self.env['liwan.access.service'].with_user(user)
                for key in (roles, settings):
                    self.assertTrue(access._liwan_has_capability(user, key, company=self.root), key)
                    self.assertEqual(access._liwan_has_capability(user, key, company=self.branch), key == held, key)
                # GET redacts the existing root link; issue and rotate cannot reveal or replace it.
                before = (self.statement.token_enc, self.statement.issued_at)
                self.assert_told(False)
                self.env.invalidate_all()
                self.assertEqual((self.statement.token_enc, self.statement.issued_at), before)

    def test_an_administrator_of_only_a_branch_is_refused_from_a_root_session_with_no_link_authority(self):
        admin = self.env.ref('liwan_core.role_system_admin')
        user = self.staff('statement_admin_only_there', {self.root: self.env.ref('liwan_core.role_employee'), self.branch: admin})
        self.set_options(system_admin_links=True)
        self.env['liwan.payments.settings'].create({'company_id': self.branch.id, 'system_admin_links': True})
        access = self.env['liwan.access.service'].with_user(user)
        self.assertEqual(access.env.company, self.root)
        for key in ('payments.links.manage', 'access.roles.manage', 'payments.settings.manage'):
            self.assertFalse(access._liwan_has_capability(user, key, company=self.root), key)
            self.assertTrue(access._liwan_has_capability(user, key, company=self.branch), key)
        self.assert_told(False, in_root=False)

    def test_a_contact_a_missing_customer_and_another_companys_customer_get_no_link(self):
        self.staff('statement_refusals', self.everywhere(self.links_role))
        contact = self.env['res.partner'].create({'name': 'Contact', 'parent_id': self.other_customer.id})
        foreign_company = self.env['res.company'].create(company_values('Links other root'))
        foreign = self.env['res.partner'].create({'name': 'Foreign', 'company_id': foreign_company.id})
        for method, suffix in (('GET', ''), ('POST', ''), ('POST', '/rotate'), ('DELETE', '')):
            with self.subTest(method=method, suffix=suffix):
                self.assert_error(self.link(method, contact, suffix), 422, 'contact_has_no_statement')
                for customer_id in (foreign.id, UNKNOWN_ID, 10 ** 30):
                    self.assert_error(self.link(method, self.env['res.partner'].browse(customer_id), suffix), 404, 'not_found')
        self.assert_error(self.link('POST', None, '', token='x'), 422, 'unknown_field')

    def test_no_link_is_issued_while_the_portal_is_off_and_an_issued_one_can_be_revoked(self):
        self.staff('statement_off', self.everywhere(self.links_role))
        self.set_options(statement_portal=False)
        self.assert_error(self.link('POST'), 409, 'statement_off')
        self.assert_error(self.link('POST', self.customer, '/rotate'), 409, 'statement_off')
        self.assertEqual(self.link('DELETE', self.customer).status_code, 200)
        self.assertFalse(self.statement.exists())

    def test_two_issues_at_the_same_moment_are_a_conflict(self):
        self.staff('statement_race', self.everywhere(self.links_role))
        statement_model = type(self.env['liwan.payments.statement'])

        def lost(_records, _vals_list):
            raise UniqueViolation
        self.patch(statement_model, 'create', lost)
        self.assert_error(self.link('POST'), 409, 'conflict')

    def test_a_statement_is_of_a_customer_in_a_root_company_and_its_token_is_stored_encrypted(self):
        contact = self.env['res.partner'].create({'name': 'Contact', 'parent_id': self.other_customer.id})
        values = {'token_enc': 'k1.x', 'issued_at': fields.Datetime.now()}
        for owner in ({'partner_id': contact.id, 'company_id': self.root.id},
                      {'partner_id': self.other_customer.id, 'company_id': self.branch.id}):
            with self.subTest(owner=owner), self.assertRaises(ValidationError), self.env.cr.savepoint():
                self.env['liwan.payments.statement'].create({**owner, **values})
        self.env.flush_all()
        self.env.cr.execute('SELECT token_enc FROM liwan_payments_statement WHERE id = %s', [self.statement.id])
        self.assertNotIn(self.token, self.env.cr.fetchone()[0])

    def test_the_settings_of_the_portal_are_the_root_companys(self):
        settings = '/api/v1/payments/settings'
        admin = self.env.ref('liwan_core.role_system_admin')
        self.staff('statement_settings', {self.branch: admin}, home=self.branch)
        self.set_options(statement_portal=False, statement_cards=True)
        body = self.api('GET', settings).json()
        self.assertEqual((body['statement_portal'], body['statement_cards'], body['revision']), (False, True, 0))
        for field in ('statement_portal', 'statement_cards'):
            refused = self.api('PATCH', settings, json={'revision': 0, field: True})
            self.assert_error(refused, 422, 'root_company_required')
            self.assertEqual(refused.json()['field'], field)
        own = self.api('PATCH', settings, json={'revision': 0, 'refund_policy': 'none'}).json()
        self.assertEqual((own['refund_policy'], own['statement_portal'], own['statement_cards']), ('none', False, True))
        self.login_admin()
        saved = self.api('PATCH', settings, json={'revision': 1, 'statement_portal': True, 'statement_cards': False}).json()
        self.assertEqual((saved['statement_portal'], saved['statement_cards'], saved['revision']), (True, False, 2))
        self.assert_error(self.api('PATCH', settings, json={'revision': 2, 'statement_portal': 'yes'}), 422, 'invalid')

    def test_the_link_is_never_part_of_the_tenant_export(self):
        self.assertIn('liwan.payments.statement', self.env['liwan.tenant.export.hooks']._liwan_export_technical_models())


@tagged('post_install', '-at_install', 'liwan')
class TestStatementOnRealCursors(CommittedChargeCase):
    """What only separate transactions show: the budget survives a refusal, and two starts open one checkout."""

    def statement_world(self):
        """The committed world of the charge tests with a statement link of its customer."""
        world = self.committed_world()
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, world.context)
            env['payment.provider'].browse(world.provider_id).redirect_form_view_id = env.ref('liwan_payments.moyasar_redirect_form')
            invoice = env['account.move'].browse(world.move_id)
            service = env['liwan.payments.service']
            statement = service._liwan_statement_issue(invoice.partner_id, invoice.company_id)
            world.statement_id = statement.id
            world.token = service._liwan_statement_path(statement).rpartition('=')[2]
        return world

    def discard(self, world):
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, world.context)
            env['liwan.api.public.limit'].search([
                ('scope', 'in', (STATEMENT_SCOPE, GATEWAY_SCOPE)), ('res_id', '=', world.statement_id),
            ]).unlink()
        super().discard(world)

    def open_in(self, cursor, world):
        service = api.Environment(cursor, SUPERUSER_ID, world.context)['liwan.payments.service']
        return service, service._liwan_statement_open(world.statement_id, world.token)

    def count_and_fail(self, world, gateway):
        """One counted request that is refused afterwards, so its own transaction rolls back."""
        with self.registry.cursor() as cursor:
            service, statement = self.open_in(cursor, world)
            within = service._liwan_statement_count(statement, gateway=gateway)
            cursor.rollback()
        return within

    def test_a_refused_request_still_spends_the_budget(self):
        world = self.statement_world()
        try:
            with patch.object(statement_service, 'STATEMENT_LIMIT', GATEWAY_LIMIT + 2):
                answers = [self.count_and_fail(world, True) for _request in range(GATEWAY_LIMIT + 1)]
                self.assertEqual(answers, [True] * GATEWAY_LIMIT + [False])
                self.assertTrue(self.count_and_fail(world, False), 'a read has only the wider budget')
                self.assertFalse(self.count_and_fail(world, False))
        finally:
            self.discard(world)

    def begin_payment(self, cursor, world, by_statement):
        """Start the invoice's payment on ``cursor``, from the portal or from the invoice's own link."""
        service, statement = self.open_in(cursor, world)
        document = (
            service._liwan_statement_invoice(statement, world.move_id) if by_statement
            else service.env['account.move'].browse(world.move_id)
        )
        method = service.env.ref('payment.payment_method_card')
        return service.env['liwan.payments.payer']._liwan_start(document, world.provider_id, method.id)

    def test_two_starts_open_one_checkout_even_on_an_older_snapshot(self):
        for first, second in ((True, True), (True, False), (False, True)):
            with self.subTest(first=first, second=second):
                world = self.statement_world()
                gateway = FakeGateway()
                gateway.on('POST', '/invoices', lambda _path, _body: (201, {'id': 'inv-statement', 'url': CHECKOUT_URL}))
                try:
                    with patch('odoo.addons.payment.models.payment_provider.requests.request', side_effect=gateway):
                        with self.registry.cursor() as older:
                            # The first statement takes the snapshot the second start runs on.
                            self.assertFalse(api.Environment(older, SUPERUSER_ID, world.context)['account.move'].browse(world.move_id).transaction_ids)
                            with self.registry.cursor() as cursor:
                                self.assertEqual(self.begin_payment(cursor, world, first)['url'], CHECKOUT_URL)
                            with self.assertRaises(SerializationFailure), mute_logger('odoo.sql_db'):
                                self.begin_payment(older, world, second)
                            older.rollback()
                        # Odoo replays the refused request on a new snapshot, where it finds the open checkout.
                        with self.registry.cursor() as replay:
                            with self.assertRaises(CheckoutOpen):
                                self.begin_payment(replay, world, second)
                            replay.rollback()
                    self.assertEqual(gateway.count('POST', '/invoices'), 1)
                finally:
                    self.discard(world)

    def credit_entry(self, world, amount):
        """A committed, posted entry that leaves ``amount`` SAR open to the customer's credit; its id."""
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, world.context)
            invoice = env['account.move'].browse(world.move_id)
            receivable = invoice.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable')
            common = {'currency_id': invoice.currency_id.id, 'partner_id': invoice.partner_id.id}
            entry = env['account.move'].create({'move_type': 'entry', 'date': '2026-11-01', 'line_ids': [
                Command.create({**common, 'account_id': receivable.account_id.id, 'amount_currency': -amount}),
                Command.create({**common, 'account_id': invoice.invoice_line_ids.account_id.id, 'amount_currency': amount}),
            ]})
            entry.action_post()
            return entry.id

    def match_credit(self, cursor, world, entry_id):
        """Match the entry with the invoice as Finance does; the receivable items of both."""
        moves = api.Environment(cursor, SUPERUSER_ID, world.context)['account.move'].browse([world.move_id, entry_id])
        items = moves.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable')
        items.reconcile()
        return items

    def test_a_credit_applied_to_the_invoice_makes_an_older_start_replay(self):
        world = self.statement_world()
        entry_id = self.credit_entry(world, 50.0)
        gateway = FakeGateway()
        gateway.on('POST', '/invoices', lambda _path, _body: (201, {'id': 'inv-credit', 'url': CHECKOUT_URL}))

        def account_of(cursor):
            service, statement = self.open_in(cursor, world)
            return [(due, credit) for _currency, due, credit in service._liwan_statement_account(statement).balances]
        try:
            with patch('odoo.addons.payment.models.payment_provider.requests.request', side_effect=gateway):
                with self.registry.cursor() as older:
                    self.assertEqual(account_of(older), [(65.0, 50.0)])
                    with self.registry.cursor() as cursor:
                        self.match_credit(cursor, world, entry_id)
                    with self.assertRaises(SerializationFailure), mute_logger('odoo.sql_db'):
                        self.begin_payment(older, world, True)
                    older.rollback()
                with self.registry.cursor() as replay:
                    self.assertEqual(account_of(replay), [(65.0, 0.0)])
                    self.begin_payment(replay, world, True)
                    amounts = api.Environment(replay, SUPERUSER_ID, {})['account.move'].browse(world.move_id).transaction_ids.mapped('amount')
                    self.assertEqual(amounts, [65.0])
            self.assertEqual(gateway.count('POST', '/invoices'), 1)
        finally:
            with self.registry.cursor() as cursor:
                entry = api.Environment(cursor, SUPERUSER_ID, world.context)['account.move'].browse(entry_id)
                entry.line_ids.remove_move_reconcile()
                entry.with_context(force_delete=True).unlink()
            self.discard(world)

    def net_payment(self, world, invoice_id, reference, amount=65.0, credit=50.0):
        """A committed net checkout of the statement that the gateway has captured, not recorded yet; its id."""
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, world.context)
            transaction = env['payment.transaction'].create({
                'provider_id': world.provider_id, 'payment_method_id': env.ref('payment.payment_method_card').id,
                'reference': f'{world.label} {reference}', 'amount': amount, 'currency_id': env.ref('base.SAR').id,
                'partner_id': world.partner_id, 'operation': 'online_redirect', 'liwan_statement_credit': credit,
                'invoice_ids': [Command.set([invoice_id])],
            })
            transaction._set_done()
            return transaction.id

    def undo_books(self, world):
        """Take back what the payments of the world's customer booked, so that its documents can be discarded."""
        with self.registry.cursor() as cursor:
            env = api.Environment(cursor, SUPERUSER_ID, world.context)
            env['account.move.line'].search([('partner_id', '=', world.partner_id)]).remove_move_reconcile()
            payments = env['payment.transaction'].search([('partner_id', '=', world.partner_id)]).payment_id
            payments.action_draft()
            payments.move_id.with_context(force_delete=True).unlink()
            payments.exists().unlink()
            env['account.move'].search([
                ('line_ids.partner_id', '=', world.partner_id), ('id', '!=', world.move_id),
            ]).with_context(force_delete=True).unlink()

    def residual_of(self, world, invoice_id):
        with self.registry.cursor() as cursor:
            return api.Environment(cursor, SUPERUSER_ID, world.context)['account.move'].browse(invoice_id).amount_residual

    def test_a_webhook_and_a_return_that_settle_together_apply_the_credit_once(self):
        world = self.statement_world()
        self.credit_entry(world, 50.0)
        transaction_id = self.net_payment(world, world.move_id, 'both')
        try:
            with self.registry.cursor() as older:
                late = api.Environment(older, SUPERUSER_ID, world.context)['payment.transaction'].browse(transaction_id)
                self.assertFalse(late.is_post_processed)
                with self.registry.cursor() as cursor:
                    api.Environment(cursor, SUPERUSER_ID, world.context)['payment.transaction'].browse(transaction_id)._liwan_post_process_now()
                with mute_logger('odoo.sql_db', 'odoo.addons.liwan_payments.models.payment_transaction'):
                    late._liwan_post_process_now()
                older.rollback()
                self.assertTrue(late.is_post_processed)
                late._liwan_post_process_now()
            self.assertEqual(self.residual_of(world, world.move_id), 0.0)
            with self.registry.cursor() as cursor:
                env = api.Environment(cursor, SUPERUSER_ID, world.context)
                self.assertEqual(env['account.payment'].search_count([('payment_transaction_id', '=', transaction_id)]), 1)
        finally:
            self.undo_books(world)
            self.discard(world)

    def test_two_payments_recorded_together_never_spend_one_credit_twice(self):
        world = self.statement_world()
        self.credit_entry(world, 50.0)
        with self.registry.cursor() as cursor:
            invoice = api.Environment(cursor, SUPERUSER_ID, world.context)['account.move'].browse(world.move_id)
            second = invoice.copy({'invoice_date': invoice.invoice_date})
            second.action_post()
            second_id = second.id
        first_tx, second_tx = self.net_payment(world, world.move_id, 'one'), self.net_payment(world, second_id, 'two')
        try:
            with self.registry.cursor() as older:
                late = api.Environment(older, SUPERUSER_ID, world.context)['payment.transaction'].browse(second_tx)
                self.assertFalse(late.is_post_processed)
                with self.registry.cursor() as cursor:
                    api.Environment(cursor, SUPERUSER_ID, world.context)['payment.transaction'].browse(first_tx)._post_process()
                with self.assertRaises(SerializationFailure), mute_logger('odoo.sql_db'):
                    late._post_process()
                older.rollback()
                late._post_process()
            self.assertEqual((self.residual_of(world, world.move_id), self.residual_of(world, second_id)), (0.0, 50.0))
        finally:
            self.undo_books(world)
            self.discard(world)

    def test_two_first_links_issued_together_are_a_conflict(self):
        world = self.statement_world()
        try:
            with self.registry.cursor() as cursor:
                service, statement = self.open_in(cursor, world)
                service._liwan_statement_revoke(statement.partner_id, statement.company_id)
            with self.registry.cursor() as older:
                env = api.Environment(older, SUPERUSER_ID, world.context)
                partner, company = env['res.partner'].browse(world.partner_id), env['account.move'].browse(world.move_id).company_id
                self.assertFalse(env['liwan.payments.service']._liwan_statement_of(partner, company))
                with self.registry.cursor() as cursor:
                    winner = api.Environment(cursor, SUPERUSER_ID, world.context)
                    winner['liwan.payments.service']._liwan_statement_issue(
                        winner['res.partner'].browse(partner.id), winner['res.company'].browse(company.id),
                    )
                with self.assertRaises(StatementConflict), mute_logger('odoo.sql_db'):
                    env['liwan.payments.service']._liwan_statement_issue(partner, company)
                older.rollback()
            with self.registry.cursor() as cursor, self.assertRaises(MissingError):
                self.open_in(cursor, world)
        finally:
            self.discard(world)
