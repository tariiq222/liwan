# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The routes of the terms and the contract: shapes, refusals, features, capabilities, companies and visibility."""
from datetime import timedelta

from odoo import fields
from odoo.tests import tagged

from .common import SALES_AGENT, SALES_FEATURE, SUBSCRIPTIONS_FEATURE, DealCase
from odoo.addons.liwan_sales.tests.common import FAKE_PDF
from odoo.addons.liwan_subscriptions.tests.common import MANAGER_ROLE

EMPTY = {'terms': None, 'problem': None, 'subscription': None}


@tagged('post_install', '-at_install', 'liwan')
class TestDealRoutes(DealCase):

    def plain_draft(self, **values):
        return self.quotation(lines=[self.deal_line(self.seats)], pricelist_id=self.sar_pricelist.id, **values)

    def routes(self, order, subscription):
        """Every route of the bridge as (method, url, body)."""
        return (
            ('GET', self.terms_url(order), None), ('PUT', self.terms_url(order), self.terms_body()),
            ('DELETE', self.terms_url(order), None), ('GET', self.contract_url(subscription), None),
            ('GET', self.contract_url(subscription, '/pdf'), None),
        )

    def test_public_terms_match_the_pdf_without_provisioning_details(self):
        for cycle, label in (('monthly', 'Monthly'), ('quarterly', 'Quarterly'), ('yearly', 'Yearly')):
            order = self.deal(cycle=cycle, liwan_subscription_workspace_slug=f'rowad-{cycle}')
            expected = {'cycle': cycle, 'founding_ends_on': '2025-03-24'}
            with self.subTest(cycle=cycle):
                response = self.public(order)
                self.assertEqual(response.status_code, 200, response.text)
                body = response.json()
                self.assertEqual(body['subscription_terms'], expected)
                html = self.env['ir.actions.report']._render_qweb_html('sale.report_saleorder', order.ids)[0].decode()
                for text in ('Billing Cycle', label, 'First Billing Day', '03/24/2025'):
                    self.assertIn(text, html)
                for private in ('admin_login', 'admin_name', 'workspace_slug', 'sara@rowad.example.sa'):
                    self.assertNotIn(private, str(body))
                accepted = self.accept(order)
                self.assertEqual(accepted.status_code, 200, accepted.text)
                self.assertEqual(accepted.json()['subscription_terms'], expected)
                self.assertEqual((accepted.json()['state'], accepted.json()['answer']), ('confirmed', 'accepted'))
                self.assertEqual(self.opened(order).cycle, cycle)

    def test_public_terms_remain_readable_when_expired_or_subscriptions_are_off(self):
        order = self.deal()
        order.validity_date = fields.Date.today() - timedelta(days=1)
        for enabled in (True, False):
            self.feature(SUBSCRIPTIONS_FEATURE, enabled)
            body = self.public(order).json()
            self.assertEqual(body['subscription_terms'], {'cycle': 'monthly', 'founding_ends_on': '2025-03-24'})
            self.assertTrue(body['expired'])
            self.assertFalse(body['can_accept'])

    def test_public_acceptance_cannot_change_agreed_terms_or_prices(self):
        order = self.deal()
        for field, value in (('subscription_terms', {'cycle': 'yearly'}), ('cycle', 'yearly'), ('founding_ends_on', '2027-01-01'), ('amount_total', 1), ('lines', [])):
            with self.subTest(field=field):
                self.refused(self.accept(order, {field: value}), 422, 'unknown_field', field)
        order.invalidate_recordset()
        self.assertEqual((order.liwan_subscription_cycle, order.liwan_founding_ends_on.isoformat(), order.amount_total), ('monthly', '2025-03-24', 300.0))
        self.assertFalse(order.liwan_answer)

    def test_inconsistent_stored_terms_are_refused_without_acceptance_or_sending(self):
        order = self.deal()
        order.liwan_founding_ends_on = False
        self.assertEqual(order._liwan_subscription_problem()['reason'], 'founding_ends_on_missing')
        self.refused(self.public(order), 422, 'invalid', 'founding_ends_on')
        self.refused(self.api_as(self.seller, 'GET', self.terms_url(order)), 422, 'invalid', 'founding_ends_on')
        self.refused(self.accept(order), 422, 'invalid', 'founding_ends_on')
        order.invalidate_recordset()
        self.assertEqual(order.state, 'sent')
        self.assertFalse(order.liwan_answer or order.liwan_subscription_id)
        draft = self.draft_deal()
        draft.liwan_founding_ends_on = False
        self.refused(self.api_as(self.seller, 'POST', f'/api/v1/sales/orders/{draft.id}/send'), 422, 'invalid', 'founding_ends_on')
        draft.invalidate_recordset()
        self.assertEqual(draft.state, 'draft')

    def test_the_terms_are_saved_read_and_removed(self):
        for mode in ('saas', 'non_saas'):
            with self.subTest(mode=mode):
                self.set_mode(mode)
                order = self.plain_draft()
                self.assertEqual(self.ask(self.seller, 'GET', self.terms_url(order)), EMPTY)
                saved = self.ask(self.seller, 'PUT', self.terms_url(order), self.terms_body(admin_login=' Sara@Rowad.example.sa '))
                self.assertEqual(saved, {
                    'terms': {
                        'cycle': 'monthly', 'founding_ends_on': '2025-03-24', 'admin_name': 'Sara',
                        'admin_login': 'sara@rowad.example.sa', 'workspace_slug': None, 'currency': 'SAR',
                        'lines': [{'product_id': self.seats.id, 'name': 'Seats', 'quantity': 3.0, 'unit_price': 100.0}],
                    },
                    'problem': None, 'subscription': None,
                })
                self.assertEqual(self.ask(self.seller, 'GET', self.terms_url(order)), saved)
                self.assertEqual(self.ask(self.seller, 'DELETE', self.terms_url(order)), EMPTY)
                self.assertFalse(order.liwan_subscription_admin_login)

    def test_an_opened_order_names_its_subscription_and_no_administrator(self):
        order = self.accepted(self.deal())
        subscription = self.opened(order)
        body = self.ask(self.seller, 'GET', self.terms_url(order))
        self.assertEqual((body['terms']['admin_name'], body['terms']['admin_login'], body['problem']), (None, None, None))
        self.assertEqual(body['subscription'], {'id': subscription.id, 'reference': subscription.reference, 'status': 'founding'})

    def test_the_chosen_address_reaches_the_subscription_and_leaves_the_order(self):
        order = self.plain_draft()
        saved = self.ask(self.seller, 'PUT', self.terms_url(order), self.terms_body(workspace_slug=' Rowad '))
        self.assertEqual((saved['terms']['workspace_slug'], saved['problem']), ('rowad', None))
        self.assertFalse(order.copy().liwan_subscription_workspace_slug)
        self.act(self.seller, order.id, 'confirm')
        self.assertEqual(self.opened(order).workspace_slug, 'rowad')
        self.assertIsNone(self.ask(self.seller, 'GET', self.terms_url(order))['terms']['workspace_slug'])
        self.assertFalse(order.liwan_subscription_workspace_slug)

    def test_terms_saved_without_an_address_drop_the_one_chosen_before(self):
        order = self.plain_draft()
        for body in (self.terms_body(), self.terms_body(workspace_slug=None)):
            self.ask(self.seller, 'PUT', self.terms_url(order), self.terms_body(workspace_slug='rowad'))
            self.assertIsNone(self.ask(self.seller, 'PUT', self.terms_url(order), body)['terms']['workspace_slug'])

    def test_a_quotation_with_an_older_login_asks_for_its_terms_again(self):
        order = self.draft_deal()
        order.liwan_subscription_admin_login = 'sara'
        self.assertEqual(self.ask(self.seller, 'GET', self.terms_url(order))['problem'], {
            'reason': 'administrator_missing', 'message': 'the login of the workspace administrator is not an email address of at most 100 characters: save the terms again',
        })
        self.assertIsNone(self.ask(self.seller, 'PUT', self.terms_url(order), self.terms_body())['problem'])

    def test_a_body_is_refused_on_its_field(self):
        order = self.plain_draft()
        yesterday = fields.Date.to_string(self.today - timedelta(days=1))
        for field, value in (
            ('cycle', 'weekly'), ('founding_ends_on', yesterday), ('founding_ends_on', None), ('admin_name', '  '),
            ('admin_login', 'two words'), ('admin_login', 'sara'), ('admin_login', 7), ('workspace_slug', 'a_b'), ('workspace_slug', 7),
            ('customer_id', 5),
        ):
            with self.subTest(field=field, value=value):
                response = self.api_as(self.seller, 'PUT', self.terms_url(order), self.terms_body(**{field: value}))
                self.refused(response, 422, 'invalid', field)
        for field in self.terms_body():
            with self.subTest(missing=field):
                body = {key: value for key, value in self.terms_body().items() if key != field}
                self.refused(self.api_as(self.seller, 'PUT', self.terms_url(order), body), 422, 'invalid', field)
        order.invalidate_recordset()
        self.assertFalse(order.liwan_subscription_cycle)

    def test_terms_that_could_not_open_are_not_saved(self):
        order = self.plain_draft()
        self.live_subscription(order)
        response = self.api_as(self.seller, 'PUT', self.terms_url(order), self.terms_body())
        self.assertEqual(self.refused(response, 422, 'invalid')['details'], {'reason': 'customer_has_live_subscription'})
        order.invalidate_recordset()
        self.assertFalse(order.liwan_subscription_cycle)

    def test_a_quotation_with_no_line_yet_takes_terms_and_says_what_is_missing(self):
        order = self.plain_draft()
        order.order_line.unlink()
        saved = self.ask(self.seller, 'PUT', self.terms_url(order), self.terms_body())
        self.assertEqual((saved['terms']['lines'], saved['problem']['reason']), ([], 'no_product_line'))

    def test_only_an_editable_draft_of_the_caller_changes(self):
        sent = self.deal()
        for method, body in (('PUT', self.terms_body()), ('DELETE', None)):
            with self.subTest(method=method):
                self.refused(self.api_as(self.seller, method, self.terms_url(sent), body), 403, 'transition_forbidden')
        self.set_visibility('all')
        self.refused(self.api_as(self.seller2, 'PUT', self.terms_url(self.plain_draft()), self.terms_body()), 403, 'forbidden')

    def test_the_contract_is_the_signed_quotation(self):
        order = self.deal('percent', 50, answer='accept_and_sign')
        self.accepted(order, self.sign_body())
        self.pay(order, 150.0)
        subscription = self.opened(order)
        body = self.ask(self.seller, 'GET', self.contract_url(subscription))
        self.assertTrue(body.pop('answered_at').endswith('Z') and body.pop('signed_at').endswith('Z'))
        self.assertEqual(body, {
            'order': {'id': order.id, 'number': order.name, 'state': 'confirmed'}, 'cycle': 'monthly',
            'founding_ends_on': '2025-03-24', 'currency': 'SAR', 'amount_total': 300.0, 'prepaid': 150.0,
            'answer': 'accepted', 'signed_by': 'Mona', 'signature_method': 'drawn',
        })

    def test_the_signed_pdf(self):
        for answer, sign, signed in (('accept_and_sign', self.sign_body(), True), ('accept', None, False)):
            subscription = self.opened(self.accepted(self.deal(answer=answer), sign))
            with self.subTest(answer=answer), self.pdf_engine() as render:
                response = self.api_as(self.seller, 'GET', self.contract_url(subscription, '/pdf'))
                self.assertEqual((response.status_code, response.content), (200, FAKE_PDF))
                self.assertEqual(response.headers['Content-Type'], 'application/pdf')
                self.assertEqual(render.call_args.args[0].env.context['sale_include_signature'], signed)

    def test_a_subscription_made_by_hand_has_no_contract(self):
        subscription = self.live_subscription(self.plain_draft())
        for suffix in ('', '/pdf'):
            self.refused(self.api_as(self.seller, 'GET', self.contract_url(subscription, suffix)), 404, 'not_found')

    def test_each_feature_closes_every_route(self):
        draft = self.draft_deal()
        subscription = self.opened(self.accepted(self.deal()))
        for key in (SALES_FEATURE, SUBSCRIPTIONS_FEATURE):
            self.feature(key, False)
            for method, url, body in self.routes(draft, subscription):
                with self.subTest(off=key, method=method, url=url):
                    self.assertEqual(self.api_as(self.seller, method, url, body).status_code, 403)
            self.feature(key, True)

    def test_each_missing_capability_closes_its_routes(self):
        draft = self.draft_deal()
        subscription = self.opened(self.accepted(self.deal()))
        read = {'sales.read', 'subscriptions.read'}
        manage = {'sales.quotations.manage', 'subscriptions.manage'}
        for missing in sorted(read | manage):
            keys = (read if missing in read else read | manage) - {missing}
            user = self.custom_user(f'deal_without_{missing.replace(".", "_")}', keys)
            for method, url, body in self.routes(draft, subscription):
                if (method == 'GET') == (missing in read):
                    with self.subTest(missing=missing, method=method, url=url):
                        self.refused(self.api_as(user, method, url, body), 403, 'forbidden')

    def test_another_company_and_another_sellers_order_are_not_found(self):
        self.set_visibility('own')
        draft = self.draft_deal()
        subscription = self.opened(self.accepted(self.deal()))
        stranger = self.dealer('deal_elsewhere', SALES_AGENT, MANAGER_ROLE, company=self.branch)
        for user in (self.seller2, stranger):
            for method, url, body in self.routes(draft, subscription):
                with self.subTest(user=user.login, method=method, url=url):
                    self.assertEqual(self.api_as(user, method, url, body).status_code, 404)


@tagged('post_install', '-at_install', 'liwan')
class TestDealDocument(DealCase):

    def rendered(self, order):
        return self.env['ir.actions.report']._render_qweb_html('sale.report_saleorder', order.ids)[0].decode()

    def test_the_terms_are_printed_for_the_customer_to_sign(self):
        for cycle, label in (('monthly', 'Monthly'), ('quarterly', 'Quarterly'), ('yearly', 'Yearly')):
            with self.subTest(cycle=cycle):
                html = self.rendered(self.draft_deal(cycle))
                for text in ('Billing Cycle', label, 'First Billing Day', '03/24/2025', 'Founding period'):
                    self.assertIn(text, html)

    def test_an_ordinary_quotation_prints_none_of_it(self):
        html = self.rendered(self.quotation(lines=[self.deal_line(self.seats)]))
        self.assertNotIn('Billing Cycle', html)
        self.assertNotIn('First Billing Day', html)

    def test_the_terms_are_printed_in_arabic(self):
        self.env['res.lang']._activate_lang('ar_001')
        self.env['ir.module.module'].search([('name', '=', 'liwan_sales_subscriptions')])._update_translations(['ar_001'])
        order = self.draft_deal()
        order.partner_id.lang = 'ar_001'
        html = self.rendered(order)
        for text in ('دورة الفوترة', 'شهري', 'أول يوم فوترة', 'الفترة التأسيسية'):
            self.assertIn(text, html)


@tagged('post_install', '-at_install', 'liwan')
class TestDealExport(DealCase):

    def test_the_tenant_export_carries_the_terms_of_the_orders_that_have_them(self):
        self.quotation()
        draft = self.draft_deal(liwan_subscription_workspace_slug='rowad')
        opened = self.accepted(self.deal())
        dataset = next(
            item for item in self.env['liwan.tenant.export.hooks']._liwan_export_datasets() if item['key'] == 'sales_subscription_terms'
        )
        self.assertEqual(dataset['app'], 'sales')
        rows = {row[0]: row[1:] for row in dataset['rows'](0, 100)[0]}
        day = self.today + timedelta(days=14)
        self.assertEqual(rows[draft.id], ['monthly', day, 'Sara', 'sara@rowad.example.sa', 'rowad', None])
        self.assertEqual(rows[opened.id], ['monthly', day, None, None, None, opened.liwan_subscription_id.id])
        self.assertEqual(set(rows), set(self.env['sale.order'].search([('liwan_subscription_cycle', '!=', False)]).ids))
