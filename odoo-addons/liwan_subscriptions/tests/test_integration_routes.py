# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The machine routes of Subscriptions (/api/v1/integration/subscriptions), by integration key alone."""
import json
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import SubscriptionEventsCase
from .logo_images import SVG, damage, opened, picture, stored
from .test_founding_execution_wire import binding
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_integrations_sa.models.constants import INTEGRATION_USER
from odoo.addons.liwan_subscriptions.models.subscription_workspace import LOGO_MAX_BYTES

BASE = '/api/v1/integration/subscriptions'
SCOPE_READ = 'subscriptions.read'
SCOPE_DELIVERY = 'subscriptions.delivery.write'
SCOPE_USAGE = 'subscriptions.usage.write'
WRONG_VALUE = 'liwan_sk_' + 'A' * 43
EPOCH = '2000-01-01T00:00:00Z'
WORKSPACE = 'https://acme.workspace.example.sa'
MACHINE_GROUP = 'liwan_integrations_sa.group_integration_key'


def stamp(moment):
    """A UTC ``Z`` timestamp of a naive UTC datetime, as a caller writes it."""
    return moment.strftime('%Y-%m-%dT%H:%M:%SZ')


@tagged('post_install', '-at_install', 'liwan')
class TestSubscriptionsIntegrationRoutes(SubscriptionEventsCase):

    def setUp(self):
        super().setUp()
        self.other_company = self.env['res.company'].create({'name': 'Subscriptions machine company B'})

    # ---- fixtures ----

    def machine_key(self, *scopes, company=None):
        """``(key, value)`` of a secret key of ``company`` holding ``scopes`` (all three by default)."""
        Key = self.env['liwan.integration.key'].with_company(company or self.company)
        return Key._liwan_create_key({
            'name': 'Billing bridge', 'kind': 'secret', 'scopes': list(scopes or (SCOPE_READ, SCOPE_DELIVERY, SCOPE_USAGE)),
        })

    def key_call(self, path, value=None, *, method='GET', body=None):
        headers = {'Content-Type': 'application/json'}
        if value is not None:
            headers['Authorization'] = f'Bearer {value}'
        return self.url_open(path, json=body if method != 'GET' else None, headers=headers, method=method)

    def put_delivery(self, subscription, value, **body):
        return self.key_call(f'{BASE}/{subscription.id}/delivery', value, method='PUT', body=body)

    def put_usage(self, subscription, value, **body):
        return self.key_call(f'{BASE}/{subscription.id}/usage', value, method='PUT', body=body)

    def pull(self, value, **query):
        query = {'updated_since': EPOCH, **query}
        text = '&'.join(f'{name}={item}' for name, item in query.items())
        return self.key_call(f'{BASE}?{text}', value)

    def at(self, seconds=0):
        return stamp(fields.Datetime.now() + timedelta(seconds=seconds))

    def answer(self, response):
        """Everything a caller can compare between two answers but the date."""
        headers = {name: value for name, value in response.headers.items() if name.lower() != 'date'}
        return response.status_code, response.content, headers

    def new_events(self, subscription, before):
        """The events of ``subscription`` stored after the first ``before`` ones."""
        return self.events(subscription)[before:]

    def reload(self, subscription):
        subscription.invalidate_recordset()
        subscription.line_ids.invalidate_recordset()
        return subscription

    def line_of(self, subscription, product):
        return subscription.line_ids.filtered(lambda line: line.product_id.product_tmpl_id == product)

    def assertInvalid(self, response, field):
        self.assertEqual((response.status_code, response.json().get('code'), response.json().get('field')), (422, 'invalid', field), response.text)

    def subscribe(self, name, company, owner=None):
        """A subscription of ``company`` whose customer is shared, or of ``owner`` when given."""
        customer = self.env['res.partner'].create({'name': name, 'is_company': True, 'company_id': owner and owner.id})
        return self.env['liwan.subscription'].create({
            'company_id': company.id, 'partner_id': customer.id, 'currency_id': company.currency_id.id,
            'admin_name': 'Sara', 'admin_login': 'sara@rowad.example.sa', 'founding_ends_on': self.day(14),
        })

    # ---- the delivery write ----

    def test_delivery_write_bumps_the_revision_and_emits_one_event(self):
        _key, value = self.machine_key()
        subscription = self.make()
        revision = subscription.revision
        before = len(self.events(subscription))
        response = self.put_delivery(subscription, value, state='delivered', workspace_url=WORKSPACE, reported_at=self.at(-60))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {'applied': True, 'revision': revision + 1})
        self.reload(subscription)
        self.assertEqual((subscription.delivery_state, subscription.workspace_url), ('delivered', WORKSPACE))
        self.assertEqual(subscription.revision, revision + 1)
        events = self.new_events(subscription, before)
        self.assertEqual([event['type'] for event in events], ['subscription.updated'])
        self.assertEqual((events[0]['data']['revision'], events[0]['data']['delivery_state']), (revision + 1, 'delivered'))

    def test_a_failed_delivery_keeps_its_reason(self):
        _key, value = self.machine_key()
        subscription = self.make()
        response = self.put_delivery(subscription, value, state='failed', reason='no capacity', reported_at=self.at(-60))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()['applied'])
        self.reload(subscription)
        self.assertEqual((subscription.delivery_state, subscription.delivery_reason), ('failed', 'no capacity'))
        self.assertTrue(subscription.delivery_failed_at, 'the refund clock starts at the first failed report')

    def test_a_stale_or_equal_delivery_report_is_ignored(self):
        _key, value = self.machine_key()
        subscription = self.make()
        first = self.at(-60)
        self.assertTrue(self.put_delivery(subscription, value, state='delivered', workspace_url=WORKSPACE, reported_at=first).json()['applied'])
        self.reload(subscription)
        revision = subscription.revision
        before = len(self.events(subscription))
        for name, reported_at in (('equal', first), ('older', self.at(-120))):
            with self.subTest(name):
                response = self.put_delivery(subscription, value, state='failed', reason='late', reported_at=reported_at)
                self.assertEqual((response.status_code, response.json()), (200, {'applied': False}), response.text)
                self.reload(subscription)
                self.assertEqual((subscription.delivery_state, subscription.revision), ('delivered', revision))
                self.assertFalse(self.new_events(subscription, before))

    def test_a_delivery_replay_is_idempotent(self):
        _key, value = self.machine_key()
        subscription = self.make()
        reported_at = self.at(-60)
        first = self.put_delivery(subscription, value, state='delivered', workspace_url=WORKSPACE, reported_at=reported_at)
        before = len(self.events(subscription))
        replay = self.put_delivery(subscription, value, state='delivered', workspace_url=WORKSPACE, reported_at=reported_at)
        self.assertTrue(first.json()['applied'])
        self.assertEqual(replay.json(), {'applied': False})
        self.assertFalse(self.new_events(subscription, before))
        self.assertEqual(self.reload(subscription).revision, first.json()['revision'])

    def test_a_newer_report_of_the_same_state_changes_no_revision(self):
        _key, value = self.machine_key()
        subscription = self.make()
        first = self.put_delivery(subscription, value, state='delivered', workspace_url=WORKSPACE, reported_at=self.at(-120)).json()
        before = len(self.events(subscription))
        again = self.put_delivery(subscription, value, state='delivered', workspace_url=WORKSPACE, reported_at=self.at(-60))
        self.assertEqual(again.json(), {'applied': True, 'revision': first['revision']})
        self.assertFalse(self.new_events(subscription, before))

    def test_an_ended_subscription_accepts_a_delivery_report_unwritten_and_keeps_its_usage(self):
        _key, value = self.machine_key()
        subscription = self.make()
        subscription._liwan_transition('ended', 'seller', 'closed for the test')
        before = len(self.events(subscription))
        delivery = self.put_delivery(subscription, value, state='delivered', workspace_url=WORKSPACE, reported_at=self.at(-60))
        self.assertEqual(
            (delivery.status_code, delivery.json()), (200, {'applied': True, 'revision': self.reload(subscription).revision}), delivery.text,
        )
        self.assertEqual(self.reload(subscription).delivery_state, 'pending')
        usage = self.put_usage(subscription, value, reported_at=self.at(-60), lines=[{'product_code': 'APP-CRM', 'used': 2}])
        self.assertTrue(usage.json()['applied'], usage.text)
        self.assertEqual(self.line_of(self.reload(subscription), self.crm).usage_used, 2)
        self.assertFalse(self.new_events(subscription, before))

    # ---- the usage write ----

    def test_usage_write_stores_the_numbers_and_emits_nothing(self):
        _key, value = self.machine_key()
        subscription = self.make()
        revision = subscription.revision
        before = len(self.events())
        response = self.put_usage(
            subscription, value, reported_at=self.at(-60),
            lines=[{'product_code': 'APP-CRM', 'used': 3, 'limit': 10}, {'product_code': 'APP-HELPDESK', 'used': 1.5}],
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {'applied': True, 'revision': revision})
        self.reload(subscription)
        crm = self.line_of(subscription, self.crm)
        self.assertEqual((crm.usage_used, crm.usage_limit), (3, 10))
        self.assertEqual(self.line_of(subscription, self.desk).usage_used, 1.5)
        self.assertEqual(subscription.revision, revision)
        self.assertEqual(len(self.events()), before)

    def test_a_stale_or_equal_usage_report_is_ignored(self):
        _key, value = self.machine_key()
        subscription = self.make()
        first = self.at(-60)
        self.assertTrue(self.put_usage(subscription, value, reported_at=first, lines=[{'product_code': 'APP-CRM', 'used': 3}]).json()['applied'])
        for name, reported_at in (('equal', first), ('older', self.at(-120))):
            with self.subTest(name):
                response = self.put_usage(subscription, value, reported_at=reported_at, lines=[{'product_code': 'APP-CRM', 'used': 9}])
                self.assertEqual((response.status_code, response.json()), (200, {'applied': False}), response.text)
                self.assertEqual(self.line_of(self.reload(subscription), self.crm).usage_used, 3)

    def test_a_usage_replay_is_idempotent(self):
        _key, value = self.machine_key()
        subscription = self.make()
        body = {'reported_at': self.at(-60), 'lines': [{'product_code': 'APP-CRM', 'used': 4, 'limit': 8}]}
        self.assertTrue(self.put_usage(subscription, value, **body).json()['applied'])
        self.assertEqual(self.put_usage(subscription, value, **body).json(), {'applied': False})
        crm = self.line_of(self.reload(subscription), self.crm)
        self.assertEqual((crm.usage_used, crm.usage_limit), (4, 8))

    # ---- the pull ----

    def test_pull_filters_pages_and_counts_with_ended_included(self):
        _key, value = self.machine_key()
        first, second, third = self.make(), self.make(), self.make()
        ended = self.make()
        ended._liwan_transition('ended', 'seller', 'closed for the test')
        subscriptions = first | second | third | ended
        stamps = {first.id: '2030-01-01 10:00:00', second.id: '2030-01-01 11:00:00', third.id: '2030-01-01 12:00:00', ended.id: '2030-01-01 12:00:00'}
        for subscription_id, written in stamps.items():
            self.env.cr.execute('UPDATE liwan_subscription SET revised_at = %s WHERE id = %s', (written, subscription_id))
        subscriptions.invalidate_recordset()
        expected = sorted(subscriptions.ids, key=lambda subscription_id: (stamps[subscription_id], subscription_id))
        everything = self.pull(value, updated_since='2029-12-31T00:00:00Z')
        self.assertEqual(everything.status_code, 200, everything.text)
        body = everything.json()
        self.assertEqual([item['id'] for item in body['items']], expected)
        self.assertEqual(body['total'], 4)
        self.assertIn('ended', {item['status'] for item in body['items']})
        # The filter: only rows after the instant.
        later = self.pull(value, updated_since='2030-01-01T10:30:00Z').json()
        self.assertEqual([item['id'] for item in later['items']], expected[1:])
        self.assertEqual(later['total'], 3)
        # The keyset: equal instants continue after the id of the last row.
        tied = sorted((third.id, ended.id))
        cursor = self.pull(value, updated_since='2030-01-01T12:00:00Z', after_id=tied[0]).json()
        self.assertEqual([item['id'] for item in cursor['items']], tied[1:])
        # The pages cover everything once, and the total counts what remains from the cursor.
        seen, since, after, totals = [], '2029-12-31T00:00:00Z', 0, []
        for _page in range(4):
            page = self.pull(value, updated_since=since, after_id=after, limit=2).json()
            totals.append(page['total'])
            seen += [item['id'] for item in page['items']]
            if len(page['items']) < 2:
                break
            since, after = page['items'][-1]['updated_at'], page['items'][-1]['id']
        self.assertEqual((seen, totals), (expected, [4, 2, 0][:len(totals)]))

    def test_pull_never_returns_another_company(self):
        _key, value = self.machine_key()
        _other_key, other_value = self.machine_key(company=self.other_company)
        mine = self.make()
        mine_ids = [item['id'] for item in self.pull(value).json()['items']]
        self.assertIn(mine.id, mine_ids)
        foreign = self.pull(other_value)
        self.assertEqual((foreign.status_code, foreign.json()), (200, {'items': [], 'total': 0}), foreign.text)

    def test_a_pulled_snapshot_is_what_the_event_carried(self):
        _key, value = self.machine_key()
        subscription = self.make()
        self.dress(subscription.partner_id)
        before = len(self.events(subscription))
        self.assertTrue(self.put_delivery(subscription, value, state='delivered', workspace_url=WORKSPACE, reported_at=self.at(-60)).json()['applied'])
        events = self.new_events(subscription, before)
        self.assertEqual(len(events), 1)
        items = {item['id']: item for item in self.pull(value).json()['items']}
        self.assertEqual(items[subscription.id], events[0]['data'])
        self.assertEqual(items[subscription.id]['company_profile']['address']['country_code'], 'SA')

    def test_a_subscription_without_a_choice_of_modules_has_exactly_this_body(self):
        """Byte for byte what the snapshot was before a line had ``options``: a receiver refuses another body under a revision it
        already holds."""
        _key, value = self.machine_key(SCOPE_READ)
        party = self.dress(self.new_party('Rowad Trading'))
        subscription = self.make(party=party, cycle='yearly', external_ref='SUB-41', workspace_slug='rowad')
        expected = (
            f'{{"id":{subscription.id},"revision":1,"external_ref":"SUB-41","customer":{{"id":{party.id},"external_ref":"CUST-0318"}},'
            '"company_profile":{"name":"Rowad Trading","legal_name":null,"tax_number":"300000000000003",'
            '"commercial_registration":"1010000000","address":{"street":"King Fahd Road 100","city":"Riyadh","postal_code":"12211",'
            f'"country_code":"SA"}},"phone":"+966500000001","email":"{party.email}","logo_url":null}},'
            '"admin":{"name":"Sara","login":"sara@rowad.example.sa"},"workspace_slug":"rowad",'
            '"lines":[{"product_code":"APP-CRM","quantity":5,"free_until":null},'
            '{"product_code":"APP-HELPDESK","quantity":5,"free_until":null}],'
            '"cycle":"yearly","status":"founding","founding_ends_on":"2027-01-24","renewal_date":"2027-01-24","covered_until":null,'
            '"delivery_state":"pending","customer_portal_url":null,"updated_at":"2027-01-10T09:00:00Z"}'
        )
        pulled = next(item for item in self.pull(value).json()['items'] if item['id'] == subscription.id)
        for name, body in {'event': self.events(subscription)[0]['data'], 'pull': pulled}.items():
            with self.subTest(name):
                self.assertEqual(json.dumps(body, separators=(',', ':')), expected)

    def test_pull_serves_shared_and_company_customers_alike(self):
        """The pull reads its customers by the rule of this addon, whichever other application narrows or widens the
        partners of the machine identity."""
        _key, value = self.machine_key()
        shared = self.subscribe('Shared customer', self.company)
        owned = self.subscribe('Customer of the company', self.company, owner=self.company)
        archived = self.subscribe('Archived customer', self.company)
        archived.partner_id.active = False
        response = self.pull(value)
        self.assertEqual(response.status_code, 200, response.text)
        names = {item['id']: item['company_profile']['name'] for item in response.json()['items']}
        for subscription in (shared, owned, archived):
            self.assertEqual(names.get(subscription.id), subscription.partner_id.name)

    # ---- the logo ----

    def logo(self, subscription, value, method='GET'):
        return self.key_call(f'{BASE}/{subscription.id}/logo', value, method=method, body={})

    def branded(self, content=None, company=None):
        subscription = self.subscribe('Customer with a logo', company or self.company)
        subscription.partner_id.image_1920 = stored(content or picture())
        return subscription

    def test_the_logo_is_a_png_or_a_jpeg_of_at_most_512_kib(self):
        _key, value = self.machine_key(SCOPE_READ)
        for image_format, size, noise in (('PNG', (40, 20), False), ('JPEG', (40, 20), False), ('PNG', (1500, 1200), True), ('JPEG', (1500, 1200), True)):
            with self.subTest(image_format=image_format, size=size):
                subscription = self.branded(picture(image_format, size, noise=noise))
                response = self.logo(subscription, value)
                self.assertEqual(response.status_code, 200, response.text[:200])
                self.assertEqual(response.headers['Content-Type'], f'image/{image_format.lower()}')
                self.assertEqual(int(response.headers['Content-Length']), len(response.content))
                self.assertEqual((response.headers['X-Content-Type-Options'], response.headers['Cache-Control']), ('nosniff', 'no-store'))
                self.assertNotIn('Set-Cookie', response.headers)
                self.assertLessEqual(len(response.content), LOGO_MAX_BYTES)
                self.assertEqual(opened(response.content).format, image_format)

    def test_the_address_a_snapshot_names_is_the_one_that_answers(self):
        _key, value = self.machine_key(SCOPE_READ)
        subscription = self.branded()
        self.env['ir.config_parameter'].set_param('web.base.url', self.base_url())
        named = {item['id']: item['company_profile']['logo_url'] for item in self.pull(value).json()['items']}
        self.assertEqual(named[subscription.id], f'{self.base_url()}{BASE}/{subscription.id}/logo')
        self.assertEqual(self.key_call(named[subscription.id].removeprefix(self.base_url()), value).status_code, 200)

    def test_every_refusal_of_the_logo_is_the_same_404(self):
        subscription = self.branded()
        _key, value = self.machine_key()
        _other_scope, other_scope = self.machine_key(SCOPE_DELIVERY, SCOPE_USAGE)
        _foreign, foreign = self.machine_key(company=self.other_company)
        bound, bound_value = self.machine_key(SCOPE_READ)
        self.env.cr.execute(
            "UPDATE liwan_integration_key SET bound_model = 'liwan.subscription', bound_res_id = %s WHERE id = %s",
            (subscription.id, bound.id),
        )
        bound.invalidate_recordset()
        plain = self.subscribe('Customer without a logo', self.company)
        vector, broken = self.branded(SVG), self.branded()
        damage(broken.partner_id)
        baseline = self.answer(self.put_delivery(subscription, None, state='delivered', reported_at=self.at(-60)))
        self.assertEqual(baseline[0], 404)
        missing = self.env['liwan.subscription'].browse(999999999)
        for name, request_it in {
            'no key': lambda: self.logo(subscription, None), 'wrong value': lambda: self.logo(subscription, WRONG_VALUE),
            'without the scope': lambda: self.logo(subscription, other_scope), 'bound key': lambda: self.logo(subscription, bound_value),
            'another company': lambda: self.logo(subscription, foreign), 'missing subscription': lambda: self.logo(missing, value),
            'no image': lambda: self.logo(plain, value), 'svg': lambda: self.logo(vector, value), 'broken image': lambda: self.logo(broken, value),
        }.items():
            with self.subTest(name):
                self.assertEqual(self.answer(request_it()), baseline)
        self.assertEqual(self.logo(subscription, value).status_code, 200)
        set_probe_feature(self, key='subscriptions.enabled', enabled=False)
        self.assertEqual(self.answer(self.logo(subscription, value)), baseline)

    # ---- refusals: the one 404 ----

    def test_every_refusal_is_the_same_404(self):
        subscription = self.make()
        _key, value = self.machine_key()
        _read_only, read_value = self.machine_key(SCOPE_READ)
        _delivery_only, delivery_value = self.machine_key(SCOPE_DELIVERY)
        rotated, rotated_value = self.machine_key()
        rotated._liwan_rotate()
        disabled, disabled_value = self.machine_key()
        disabled.active = False
        bound, bound_value = self.machine_key()
        # Created unbound (the scopes take no binding) and then bound by SQL, as no API can: the route still refuses it.
        self.env.cr.execute(
            "UPDATE liwan_integration_key SET bound_model = 'liwan.subscription', bound_res_id = %s WHERE id = %s",
            (self.make().id, bound.id),
        )
        bound.invalidate_recordset()
        events_before = len(self.events(subscription))
        delivery = {'state': 'delivered', 'reported_at': self.at(-60)}
        baseline = self.answer(self.put_delivery(subscription, None, **delivery))
        self.assertEqual(baseline[0], 404)
        cases = {
            'wrong value': lambda: self.put_delivery(subscription, WRONG_VALUE, **delivery),
            'rotated-out value': lambda: self.put_delivery(subscription, rotated_value, **delivery),
            'disabled key': lambda: self.put_delivery(subscription, disabled_value, **delivery),
            'read scope only': lambda: self.put_delivery(subscription, read_value, **delivery),
            'delivery scope on usage': lambda: self.put_usage(subscription, delivery_value, lines=[], reported_at=self.at(-60)),
            'delivery scope on pull': lambda: self.pull(delivery_value),
            'key bound to another subscription (delivery)': lambda: self.put_delivery(subscription, bound_value, **delivery),
            'key bound to another subscription (usage)': lambda: self.put_usage(subscription, bound_value, lines=[], reported_at=self.at(-60)),
            'key bound to another subscription (pull)': lambda: self.pull(bound_value),
            'missing subscription': lambda: self.put_delivery(self.env['liwan.subscription'].browse(999999999), value, **delivery),
            'no key on pull': lambda: self.pull(None),
        }
        for name, request_it in cases.items():
            with self.subTest(name):
                self.assertEqual(self.answer(request_it()), baseline)
        self.assertEqual(self.reload(subscription).delivery_state, 'pending')
        self.assertEqual(len(self.events(subscription)), events_before)
        set_probe_feature(self, key='subscriptions.enabled', enabled=False)
        for name, request_it in (
            ('feature off (delivery)', lambda: self.put_delivery(subscription, value, **delivery)),
            ('feature off (pull)', lambda: self.pull(value)),
        ):
            with self.subTest(name):
                self.assertEqual(self.answer(request_it()), baseline)

    def test_a_key_of_another_company_cannot_write_this_one(self):
        subscription = self.make()
        _key, other_value = self.machine_key(company=self.other_company)
        baseline = self.answer(self.put_delivery(subscription, None, state='delivered', reported_at=self.at(-60)))
        self.assertEqual(self.answer(self.put_delivery(
            subscription, other_value, state='delivered', reported_at=self.at(-60),
        )), baseline)
        self.assertEqual(self.answer(self.put_usage(
            subscription, other_value, lines=[{'product_code': 'APP-CRM', 'used': 1}], reported_at=self.at(-60),
        )), baseline)
        self.assertEqual(self.reload(subscription).delivery_state, 'pending')

    # ---- bodies: strict, structured 422 ----

    def test_a_malformed_delivery_body_is_a_422_on_its_field(self):
        _key, value = self.machine_key()
        subscription = self.make()
        good = self.at(-60)
        cases = {
            'state': {'state': 'done', 'reported_at': good},
            'reported_at': {'state': 'delivered', 'reported_at': '2030-01-01T10:00:00+00:00'},
            'extra': {'state': 'delivered', 'reported_at': good, 'revision': 3},
            'reason': {'state': 'failed', 'reported_at': good, 'reason': 'x' * 501},
            'workspace_url': {'state': 'delivered', 'reported_at': good, 'workspace_url': 'http://acme.example.sa'},
        }
        for field, body in cases.items():
            with self.subTest(field):
                response = self.put_delivery(subscription, value, **body)
                self.assertInvalid(response, 'revision' if field == 'extra' else field)
        self.assertInvalid(self.put_delivery(subscription, value, state='delivered'), 'reported_at')
        ahead = self.put_delivery(subscription, value, state='delivered', reported_at=self.at(400))
        self.assertInvalid(ahead, 'reported_at')
        self.assertEqual(self.reload(subscription).delivery_state, 'pending')
        within = self.put_delivery(subscription, value, state='delivered', reported_at=self.at(200))
        self.assertEqual(within.status_code, 200, within.text)

    def test_a_malformed_address_or_a_nul_character_is_a_422_never_a_500(self):
        _key, value = self.machine_key()
        subscription = self.make()
        good = self.at(-60)
        delivery = {'state': 'delivered', 'reported_at': good}
        for field, body in (
            ('workspace_url', {**delivery, 'workspace_url': 'https://[abc'}),
            ('workspace_url', {**delivery, 'workspace_url': 'https://ac\x00me.example.sa'}),
            ('reason', {**delivery, 'reason': 'no\x00capacity'}),
            ('reason', {**delivery, 'reason': '\ud800'}),
            ('state', {**delivery, 'state': 'failed\x00'}),
            ('reported_at', {**delivery, 'reported_at': good + '\x00'}),
        ):
            with self.subTest(field=field, body=body):
                self.assertInvalid(self.put_delivery(subscription, value, **body), field)
        self.assertInvalid(self.put_usage(
            subscription, value, reported_at=good, lines=[{'product_code': 'APP\x00', 'used': 1}],
        ), 'lines')
        self.assertInvalid(self.pull(value, after_id='%00'), 'after_id')
        self.assertEqual(self.reload(subscription).delivery_state, 'pending')

    def test_a_bound_key_is_refused_before_its_body_or_query_is_read(self):
        subscription = self.make()
        bound, value = self.machine_key()
        self.env.cr.execute(
            "UPDATE liwan_integration_key SET bound_model = 'liwan.subscription', bound_res_id = %s WHERE id = %s",
            (subscription.id, bound.id),
        )
        bound.invalidate_recordset()
        baseline = self.answer(self.put_delivery(subscription, None, state='delivered', reported_at=self.at(-60)))
        for name, request_it in (
            ('delivery', lambda: self.put_delivery(subscription, value, nonsense=1)),
            ('usage', lambda: self.put_usage(subscription, value, lines='x')),
            ('pull', lambda: self.key_call(f'{BASE}?limit=0', value)),
        ):
            with self.subTest(name):
                self.assertEqual(self.answer(request_it()), baseline)

    def test_a_malformed_usage_body_is_a_422_and_changes_nothing(self):
        _key, value = self.machine_key()
        subscription = self.make()
        good = self.at(-60)
        for name, body in {
            'negative used': {'lines': [{'product_code': 'APP-CRM', 'used': -1}], 'reported_at': good},
            'negative limit': {'lines': [{'product_code': 'APP-CRM', 'used': 1, 'limit': -1}], 'reported_at': good},
            'text used': {'lines': [{'product_code': 'APP-CRM', 'used': '1'}], 'reported_at': good},
            'boolean used': {'lines': [{'product_code': 'APP-CRM', 'used': True}], 'reported_at': good},
            'empty code': {'lines': [{'product_code': '', 'used': 1}], 'reported_at': good},
            'extra line key': {'lines': [{'product_code': 'APP-CRM', 'used': 1, 'price': 1}], 'reported_at': good},
            'lines not a list': {'lines': {}, 'reported_at': good},
            'extra key': {'lines': [], 'reported_at': good, 'note': 'x'},
        }.items():
            with self.subTest(name):
                response = self.put_usage(subscription, value, **body)
                self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'), response.text)
        self.assertInvalid(self.put_usage(subscription, value, lines=[]), 'reported_at')
        self.assertEqual(self.line_of(self.reload(subscription), self.crm).usage_used, 0)

    def test_a_malformed_pull_query_is_a_422_on_its_field(self):
        _key, value = self.machine_key()
        self.assertInvalid(self.key_call(BASE, value), 'updated_since')
        self.assertInvalid(self.pull(value, updated_since='2030-01-01'), 'updated_since')
        self.assertInvalid(self.pull(value, after_id='-1'), 'after_id')
        self.assertInvalid(self.pull(value, limit='0'), 'limit')
        self.assertInvalid(self.pull(value, limit='201'), 'limit')
        self.assertInvalid(self.pull(value, cursor='3'), 'cursor')
        self.assertEqual(self.pull(value, limit='200').status_code, 200)

    # ---- what the machine identity may touch ----

    def machine_env(self, company=None):
        machine = self.env.ref(INTEGRATION_USER)
        return self.env(user=machine, context={**self.env.context, 'allowed_company_ids': [(company or self.company).id]})

    def test_the_machine_identity_holds_only_the_rows_the_routes_need(self):
        group = self.env.ref(MACHINE_GROUP)
        rows = self.env['ir.model.access'].search([('group_id', '=', group.id)])
        granted = {
            row.model_id.model: (row.perm_read, row.perm_write, row.perm_create, row.perm_unlink)
            for row in rows if row.model_id.model.startswith('liwan.subscription')
        }
        self.assertEqual(
            granted, {
                'liwan.subscription': (True, True, False, False),
                'liwan.subscription.line': (True, True, False, False),
                'liwan.subscription.log': (False, False, True, False),
                'liwan.subscription.founding.execution': (True, True, True, False),
            },
            'no charge, notice or settings row',
        )
        self.assertFalse(rows.filtered('perm_unlink'), 'the machine identity unlinks nothing anywhere')
        self.assertFalse(rows.filtered(lambda row: row.model_id.model in {
            'res.users', 'res.groups', 'ir.config_parameter', 'ir.attachment', 'mail.mail',
        } and (row.perm_write or row.perm_create)))

    def test_the_machine_identity_cannot_mutate_or_read_foreign_execution_rows(self):
        subscription = self.make()
        _key, value = self.machine_key('subscriptions.founding.execute')
        bound = {**binding(), 'subscription_id': subscription.id, 'source_revision': subscription.revision}
        response = self.key_call(
            f'{BASE}/{subscription.id}/founding-execution', value, method='POST',
            body={'action': 'issue', 'binding': bound},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()['ok'], response.text)
        model = 'liwan.subscription.founding.execution'
        executions = self.machine_env()[model]
        row = executions.search([('subscription_id', '=', subscription.id)])
        self.assertEqual(row.state, 'issued')
        for name, attempt in {
            'create': lambda: executions.create({**bound, **response.json()['grant']}),
            'transition': lambda: row.write({'state': 'consumed'}),
            'binding': lambda: row.write({'host': 'other.example.sa'}),
            'unlink': row.unlink,
            'copy': row.copy,
        }.items():
            with self.subTest(name):
                self.refused(attempt, 403, 'forbidden')
        foreign = self.machine_env(self.other_company)[model]
        self.assertFalse(foreign.search([('id', '=', row.id)]))
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            foreign.browse(row.id).read(['state'])
        row.invalidate_recordset()
        self.assertEqual(row.state, 'issued')

    def test_the_machine_identity_reads_what_the_snapshot_needs_and_nothing_more(self):
        subscription = self.make()
        env = self.machine_env()
        self.assertEqual(env['liwan.subscription'].search([('id', '=', subscription.id)]).partner_id, subscription.partner_id)
        self.assertTrue(env['liwan.subscription.line'].search([('subscription_id', '=', subscription.id)]))
        for model in (
            'liwan.subscription.charge', 'liwan.subscription.charge.line', 'liwan.subscription.notice',
            'liwan.subscriptions.settings', 'res.users', 'ir.config_parameter',
        ):
            with self.subTest(model), self.assertRaises(AccessError), self.env.cr.savepoint():
                env[model].search([], limit=1)
                env[model].check_access('read')

    def test_the_machine_identity_only_creates_log_rows(self):
        _key, value = self.machine_key()
        subscription = self.make()
        response = self.put_delivery(subscription, value, state='failed', reason='no capacity', reported_at=self.at(-60))
        self.assertEqual(response.status_code, 200, response.text)
        row = self.reload(subscription).log_ids.filtered(lambda item: item.kind == 'delivery')
        self.assertEqual(
            (row.from_status, row.to_status, row.trigger, row.detail, row.revision_after, row.user_id.id),
            ('pending', 'failed', 'system', 'no capacity', response.json()['revision'], False),
        )
        self.assertEqual(row.with_user(self.reader).detail, 'no capacity')
        mine = self.machine_env()['liwan.subscription.log'].browse(row.id)
        for name, request_it in {
            'read': lambda: mine.read(['detail']), 'search': lambda: mine.search([]),
            'write': lambda: mine.write({'detail': 'x'}), 'unlink': mine.unlink,
            'write right': lambda: mine.check_access('write'), 'unlink right': lambda: mine.check_access('unlink'),
        }.items():
            with self.subTest(name), self.assertRaises(AccessError), self.env.cr.savepoint():
                request_it()

    def test_the_machine_identity_changes_nothing_but_what_the_routes_change(self):
        subscription = self.make()
        env = self.machine_env()
        mine = env['liwan.subscription'].browse(subscription.id)
        line = env['liwan.subscription.line'].search([('subscription_id', '=', subscription.id)], limit=1)
        attempts = {
            **{
                f'write {name}': lambda name=name, changed=changed: mine.write({name: changed})
                for name, changed in {
                    'admin_name': 'Mallory', 'admin_login': 'mallory@example.sa', 'external_ref': 'EXT-1', 'cycle': 'yearly',
                    'user_id': self.reader.id, 'renewal_stopped': True, 'workspace_slug': 'mallory',
                }.items()
            },
            'write a usage limit and a price': lambda: line.write({'usage_limit': 1.0, 'unit_price': 0.0}),
            'write the line product': lambda: line.write({'product_id': self.desk.product_variant_id.id}),
            'unlink the subscription': mine.unlink,
            'unlink a line': line.unlink,
            'create a subscription': lambda: env['liwan.subscription'].create({'partner_id': subscription.partner_id.id}),
            'create a line': lambda: env['liwan.subscription.line'].create({'subscription_id': subscription.id, 'product_id': line.product_id.id}),
            'write the status': lambda: mine.write({'status': 'ended'}),
            'write the paid day': lambda: mine.write({'paid_until': self.today}),
            'write the revision': lambda: mine.write({'revision': 99}),
            'write a price': lambda: line.write({'unit_price': 0.0}),
            'write a quantity': lambda: line.write({'quantity': 99}),
            'create a charge': lambda: env['liwan.subscription.charge'].create({'subscription_id': subscription.id}),
            'write the log': lambda: env['liwan.subscription.log'].search([('subscription_id', '=', subscription.id)], limit=1).write({'reason': 'x'}),
            'create a log row': lambda: env['liwan.subscription.log'].create({'subscription_id': subscription.id, 'kind': 'status', 'trigger': 'system'}),
        }
        for name, attempt in attempts.items():
            with self.subTest(name), self.assertRaises(AccessError), self.env.cr.savepoint():
                attempt()
        self.assertEqual(self.reload(subscription).status, 'founding')

    def test_the_machine_identity_writes_what_its_reports_report(self):
        subscription = self.make()
        env = self.machine_env()
        env['liwan.subscription'].browse(subscription.id)._liwan_apply_delivery(
            'failed', fields.Datetime.now(), reason='no capacity', workspace_url=WORKSPACE,
        )
        env['liwan.subscription'].browse(subscription.id)._liwan_apply_usage(
            [{'product_code': 'APP-CRM', 'used': 2, 'limit': 9}], fields.Datetime.now(),
        )
        self.reload(subscription)
        self.assertEqual((subscription.delivery_state, self.line_of(subscription, self.crm).usage_used), ('failed', 2))

    def test_the_machine_identity_sees_only_its_own_company(self):
        subscription = self.make()
        env = self.machine_env(company=self.other_company)
        self.assertFalse(env['liwan.subscription'].search([('id', '=', subscription.id)]))
        self.assertFalse(env['liwan.subscription.line'].search([('subscription_id', '=', subscription.id)]))

    def test_the_machine_identity_reads_the_customers_of_its_subscriptions_and_no_other_shared_contact(self):
        mine = self.subscribe('My customer', self.company).partner_id
        theirs = self.subscribe('Their shared customer', self.other_company).partner_id
        owned = self.subscribe('Their own customer', self.other_company, owner=self.other_company).partner_id
        stranger, contact = self.env['res.partner'].create([
            {'name': 'Shared contact without a subscription'}, {'name': 'Contact person of my customer', 'parent_id': mine.id},
        ])
        everyone = mine | theirs | owned | stranger | contact
        for company, readable in ((self.company, mine), (self.other_company, theirs | owned)):
            partners = self.machine_env(company)['res.partner']
            self.assertEqual(partners.search([('id', 'in', everyone.ids)]).ids, readable.sorted().ids)
            self.assertEqual(partners.browse(readable.ids).mapped('name'), readable.mapped('name'))
            for hidden in everyone - readable:
                with self.subTest(company=company.name, hidden=hidden.name), self.assertRaises(AccessError):
                    partners.browse(hidden.id).read(['name'])
