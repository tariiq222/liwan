# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta, timezone

from odoo.tests import tagged

from .common import (
    ACTIVATE,
    END,
    MANAGE,
    SUBSCRIPTIONS,
    LiwanSubscriptionsCase,
    billing_period,
    period_json,
)
from odoo.addons.liwan_api.tests.common import set_probe_feature

SUMMARY_KEYS = {
    'id', 'reference', 'status', 'cycle', 'external_ref', 'customer', 'founding_ends_on', 'renewal_date', 'covered_until',
    'renewal_stopped', 'overdue', 'currency', 'amount', 'revision', 'updated_at',
}
DETAIL_KEYS = SUMMARY_KEYS | {
    'today', 'seller', 'admin', 'paid_until', 'anchor_date', 'grace_ends_on', 'suspension_ends_on', 'ended_on', 'delivery_state',
    'delivery_reason', 'workspace_url', 'workspace_slug', 'usage_reported_at', 'delivery_failed_at', 'refund_due_at', 'lines', 'charges', 'refund',
    'settle_period', 'created_at',
}


@tagged('post_install', '-at_install', 'liwan')
class TestSubscriptionReads(LiwanSubscriptionsCase):

    def setUp(self):
        super().setUp()
        self.subscription = self.make(external_ref='EXT-READ')

    def test_the_list_is_an_envelope_of_whitelisted_summaries(self):
        body = self.call(self.reader, 'GET', SUBSCRIPTIONS)
        self.assertEqual(set(body), {'items', 'total'})
        item = next(row for row in body['items'] if row['id'] == self.subscription.id)
        self.assertEqual(set(item), SUMMARY_KEYS)
        self.assertEqual(item['customer'], {'id': self.subscription.partner_id.id, 'name': self.subscription.partner_id.name})
        self.assertEqual((item['status'], item['amount'], item['currency']), ('founding', 700.0, self.company.currency_id.name))
        self.assertGreaterEqual(body['total'], 1)

    def test_the_list_filters_and_pages(self):
        other = self.make()
        other._liwan_end('x')
        by_status = self.call(self.reader, 'GET', f'{SUBSCRIPTIONS}?status=ended')
        self.assertEqual([row['id'] for row in by_status['items']], [other.id])
        by_customer = self.call(self.reader, 'GET', f'{SUBSCRIPTIONS}?customer_id={self.subscription.partner_id.id}')
        self.assertEqual([row['id'] for row in by_customer['items']], [self.subscription.id])
        by_query = self.call(self.reader, 'GET', f'{SUBSCRIPTIONS}?q=EXT-READ')
        self.assertEqual([row['id'] for row in by_query['items']], [self.subscription.id])
        paged = self.call(self.reader, 'GET', f'{SUBSCRIPTIONS}?limit=1')
        self.assertEqual((len(paged['items']), paged['total'] >= 2), (1, True))

    def test_bad_filters_are_422(self):
        for query in ('status=gone', 'customer_id=abc', 'limit=-1'):
            body = self.call(self.reader, 'GET', f'{SUBSCRIPTIONS}?{query}', expect=422)
            self.assertEqual(body['code'], 'invalid')

    def test_the_list_filters_by_seller_and_combines_with_status(self):
        for_reader = self.make(user_id=self.reader.id)
        ended_for_reader = self.make(user_id=self.reader.id)
        ended_for_reader._liwan_end('x')
        by_seller = self.call(self.reader, 'GET', f'{SUBSCRIPTIONS}?seller_id={self.reader.id}')
        self.assertEqual(({row['id'] for row in by_seller['items']}, by_seller['total']), ({for_reader.id, ended_for_reader.id}, 2))
        combined = self.call(self.reader, 'GET', f'{SUBSCRIPTIONS}?seller_id={self.reader.id}&status=ended')
        self.assertEqual(([row['id'] for row in combined['items']], combined['total']), ([ended_for_reader.id], 1))
        empty = self.call(self.reader, 'GET', f'{SUBSCRIPTIONS}?seller_id=999999999')
        self.assertEqual(empty, {'items': [], 'total': 0})

    def test_bad_seller_id_filter_is_422(self):
        for raw in ('abc', '0', '-1', ''):
            with self.subTest(raw=raw):
                body = self.call(self.reader, 'GET', f'{SUBSCRIPTIONS}?seller_id={raw}', expect=422)
                self.assertEqual((body['code'], body['field']), ('invalid', 'seller_id'))

    def test_the_detail_carries_lines_charges_and_what_a_refund_may_do(self):
        self.today = self.subscription.founding_ends_on
        self.bill(self.subscription, 8001)
        body = self.call(self.reader, 'GET', f'{SUBSCRIPTIONS}/{self.subscription.id}')
        self.assertEqual(set(body), DETAIL_KEYS)
        self.assertEqual(body['admin'], {'name': 'Sara', 'login': 'sara@rowad.example.sa'})
        self.assertEqual(sorted(line['product_code'] for line in body['lines']), ['APP-CRM', 'APP-HELPDESK'])
        self.assertEqual(set(body['lines'][0]), {
            'id', 'product_id', 'product_code', 'product_name', 'quantity', 'unit_price', 'free_until', 'usage_used', 'usage_limit',
        })
        self.assertEqual((body['charges'][0]['invoice_id'], body['charges'][0]['settlement']), (8001, None))
        self.assertEqual(body['refund'], {'allowed': False, 'reason': 'after_founding'})
        self.assertEqual(body['revision'], self.subscription.revision)

    def test_the_detail_carries_the_usage_and_the_clocks_of_a_failed_delivery(self):
        url = f'{SUBSCRIPTIONS}/{self.subscription.id}'
        before = self.call(self.reader, 'GET', url)
        self.assertEqual((before['usage_reported_at'], before['delivery_failed_at'], before['refund_due_at']), (None, None, None))
        self.today = self.subscription.founding_ends_on
        self.assertEqual(self.pay(self.subscription), 'applied')
        self.moment = self.MOMENT
        reported = self.MOMENT.replace(tzinfo=timezone.utc)
        self.subscription._liwan_apply_delivery('failed', reported, reason='no capacity')
        self.subscription._liwan_apply_usage([{'product_code': 'APP-CRM', 'used': 3, 'limit': 5}], reported)
        self.moment = self.MOMENT + timedelta(hours=72)
        self.subscription._liwan_settle_delivery_clock()
        body = self.call(self.reader, 'GET', url)
        self.assertEqual(
            (body['usage_reported_at'], body['delivery_failed_at'], body['refund_due_at']),
            ('2027-01-10T09:00:00Z', '2027-01-10T09:00:00Z', '2027-01-13T09:00:00Z'),
        )
        usage = {line['product_code']: (line['usage_used'], line['usage_limit']) for line in body['lines']}
        self.assertEqual(usage, {'APP-CRM': (3.0, 5.0), 'APP-HELPDESK': (0.0, 0.0)})

    def test_the_log_is_newest_first_in_an_envelope(self):
        self.subscription._liwan_end('over')
        body = self.call(self.reader, 'GET', f'{SUBSCRIPTIONS}/{self.subscription.id}/log')
        self.assertEqual(body['total'], 2)
        self.assertEqual([row['kind'] for row in body['items']], ['status', 'created'])
        self.assertEqual(
            set(body['items'][0]),
            {'id', 'kind', 'from_status', 'to_status', 'old_date', 'new_date', 'detail', 'trigger', 'reason', 'user', 'at', 'charge_id', 'revision_after'},
        )
        self.assertEqual((body['items'][0]['reason'], body['items'][0]['to_status']), ('over', 'ended'))

    def test_another_companys_subscription_is_not_found(self):
        other_company = self.env['res.company'].create({'name': 'Other subscriptions company'})
        hidden = self.env['liwan.subscription'].create({
            'company_id': other_company.id, 'partner_id': self.new_party().id, 'currency_id': other_company.currency_id.id,
            'admin_name': 'X', 'admin_login': 'x@x.sa', 'cycle': 'monthly', 'founding_ends_on': self.day(10),
        })
        for path in (f'{SUBSCRIPTIONS}/{hidden.id}', f'{SUBSCRIPTIONS}/{hidden.id}/log'):
            self.assertEqual(self.call(self.reader, 'GET', path, expect=404)['code'], 'not_found')
        self.assertEqual(self.call(self.manager, 'POST', f'{SUBSCRIPTIONS}/{hidden.id}/end', {'reason': 'x'}, expect=404)['code'], 'not_found')
        self.assertNotIn(hidden.id, [row['id'] for row in self.call(self.reader, 'GET', SUBSCRIPTIONS)['items']])

    def test_a_missing_subscription_is_not_found(self):
        self.assertEqual(self.call(self.reader, 'GET', f'{SUBSCRIPTIONS}/999999999', expect=404)['code'], 'not_found')

    def test_a_user_without_the_read_capability_is_forbidden_and_a_closed_feature_refuses(self):
        for path in (SUBSCRIPTIONS, f'{SUBSCRIPTIONS}/{self.subscription.id}', f'{SUBSCRIPTIONS}/{self.subscription.id}/log', f'{SUBSCRIPTIONS}/settings'):
            self.assertEqual(self.call(self.outsider, 'GET', path, expect=403)['code'], 'forbidden')
        set_probe_feature(self, key='subscriptions.enabled', enabled=False)
        self.assertEqual(self.api_as(self.reader, 'GET', SUBSCRIPTIONS).status_code, 403)
        self.assertEqual(self.api_as(self.manager, 'POST', SUBSCRIPTIONS, {}).status_code, 403)


@tagged('post_install', '-at_install', 'liwan')
class TestSubscriptionWrites(LiwanSubscriptionsCase):

    def setUp(self):
        super().setUp()
        self.subscription = self.make()
        self.base = f'{SUBSCRIPTIONS}/{self.subscription.id}'

    def create_body(self, **extra):
        return {
            'customer_id': self.new_party().id,
            'lines': [{'product_id': self.crm.id, 'quantity': 3}, {'product_id': self.desk.id, 'quantity': 3, 'unit_price': 35.5}],
            'admin_name': 'Mona', 'admin_login': 'Mona@Rowad.example.sa', 'founding_ends_on': self.day(20).isoformat(), **extra,
        }

    def settle_body(self):
        return {'reason': 'r', **period_json(billing_period(self.subscription.founding_ends_on))}

    def test_create_returns_the_detail_with_the_defaults_the_settings_state(self):
        body = self.call(self.manager, 'POST', SUBSCRIPTIONS, self.create_body())
        self.assertEqual(set(body), DETAIL_KEYS)
        self.assertEqual((body['status'], body['revision'], body['cycle']), ('founding', 1, 'monthly'))
        self.assertEqual(body['admin']['login'], 'mona@rowad.example.sa')
        self.assertEqual(sorted(line['unit_price'] for line in body['lines']), [35.5, 100.0])
        self.assertEqual(body['seller']['id'], self.manager.id)

    def test_create_defaults_the_seller_from_the_customer_or_falls_back_to_the_caller(self):
        eligible = self.new_party()
        eligible.write({'user_id': self.reader.id})
        body = self.call(self.manager, 'POST', SUBSCRIPTIONS, self.create_body(customer_id=eligible.id))
        self.assertEqual(body['seller']['id'], self.reader.id)

        ineligible = self.new_party()
        ineligible.write({'user_id': self.outsider.id})
        body = self.call(self.manager, 'POST', SUBSCRIPTIONS, self.create_body(customer_id=ineligible.id))
        self.assertEqual(body['seller']['id'], self.manager.id)

        unassigned = self.new_party()
        body = self.call(self.manager, 'POST', SUBSCRIPTIONS, self.create_body(customer_id=unassigned.id))
        self.assertEqual(body['seller']['id'], self.manager.id)

        override = self.new_party()
        override.write({'user_id': self.reader.id})
        bad = self.call(self.manager, 'POST', SUBSCRIPTIONS, self.create_body(customer_id=override.id, user_id=self.outsider.id), expect=422)
        self.assertEqual((bad['code'], bad['field']), ('invalid', 'user_id'))
        body = self.call(self.manager, 'POST', SUBSCRIPTIONS, self.create_body(customer_id=override.id, user_id=self.manage_only.id))
        self.assertEqual(body['seller']['id'], self.manage_only.id)

    def test_create_bodies_are_checked(self):
        bad = (
            ({'lines': []}, 'lines'), ({'lines': [{'product_id': self.crm.id}]}, 'quantity'),
            ({'lines': [{'product_id': self.crm.id, 'quantity': 0}]}, 'lines'),
            ({'lines': [{'product_id': self.crm.id, 'quantity': 1, 'unit_price': -1}]}, 'lines'),
            ({'lines': [{'product_id': self.crm.id, 'quantity': 1, 'free_until': 'soon'}]}, 'lines'),
            ({'founding_ends_on': '2027-13-40'}, 'founding_ends_on'), ({'cycle': 'weekly'}, 'cycle'),
            ({'unknown': 1}, 'unknown'), ({'customer_id': 0}, 'customer_id'), ({'admin_name': 5}, 'admin_name'),
        )
        for patch, field in bad:
            with self.subTest(patch=patch):
                body = self.call(self.manager, 'POST', SUBSCRIPTIONS, {**self.create_body(), **patch}, expect=422)
                self.assertEqual((body['code'], body.get('field')), ('invalid', field))
        missing = self.create_body()
        del missing['customer_id']
        self.assertEqual(self.call(self.manager, 'POST', SUBSCRIPTIONS, missing, expect=422)['field'], 'customer_id')

    def test_the_options_of_a_line_are_checked(self):
        self.refuse_modules()
        before = self.subscription.revision
        for options in (
            'hr.payroll', '', {}, 0, 7, False, ['hr.payroll', 7], [None], [''], [' hr.payroll'], ['hr.payroll '], ['k' * 65],
            [f'app.option{index}' for index in range(51)], ['hr.payroll', 'hr.payroll'],
            # Well formed, but no extension turned modules on.
            ['hr.payroll'],
        ):
            lines = [{'product_id': self.crm.id, 'quantity': 1, 'options': options}]
            with self.subTest(options=options):
                for method, path, body in (
                    ('POST', SUBSCRIPTIONS, {**self.create_body(), 'lines': lines}),
                    ('PUT', f'{self.base}/lines', {**self.lines_review(self.subscription), 'reason': 'modules', 'lines': lines}),
                ):
                    answer = self.call(self.manager, method, path, body, expect=422)
                    self.assertEqual((answer['code'], answer['field']), ('invalid', 'lines'))
                    # The refusal of this addon names no reason; the one of an extension does.
                    self.assertNotIn('details', answer)
        self.subscription.invalidate_recordset()
        self.assertEqual((self.subscription.revision, len(self.subscription.line_ids)), (before, 2))

    def test_a_missing_customer_or_product_is_422_on_its_key(self):
        body = self.call(self.manager, 'POST', SUBSCRIPTIONS, {**self.create_body(), 'customer_id': 999999999}, expect=422)
        self.assertEqual(body['field'], 'customer_id')
        lines = [{'product_id': 999999999, 'quantity': 1}]
        self.assertEqual(self.call(self.manager, 'POST', SUBSCRIPTIONS, {**self.create_body(), 'lines': lines}, expect=422)['field'], 'lines')

    def test_the_seller_actions_walk_a_subscription_through_its_life(self):
        patched = self.call(self.manager, 'PATCH', self.base, {'reason': 'typo', 'admin_name': 'Mona', 'expected_revision': self.subscription.revision})
        self.assertEqual((patched['admin']['name'], patched['revision']), ('Mona', 2))
        lines = self.call(self.manager, 'PUT', f'{self.base}/lines', {
            **self.lines_review(self.subscription), 'reason': 'more', 'lines': [{'product_id': self.crm.id, 'quantity': 8, 'unit_price': 90.0}],
        })
        self.assertEqual([(line['quantity'], line['unit_price']) for line in lines['lines']], [(8, 90.0)])
        cycle = self.call(self.manager, 'POST', f'{self.base}/cycle', {
            'reason': 'annual', 'cycle': 'yearly', 'prices': [{'product_id': self.crm.id, 'unit_price': 900.0}],
        })
        self.assertEqual(cycle['cycle'], 'yearly')
        moved = self.call(self.manager, 'POST', f'{self.base}/founding-end', {'reason': 'later', 'founding_ends_on': self.day(40).isoformat()})
        self.assertEqual(moved['founding_ends_on'], self.day(40).isoformat())
        stopped = self.call(self.manager, 'POST', f'{self.base}/renewal/stop', {'reason': 'x'})
        self.assertEqual((stopped['renewal_stopped'], stopped['renewal_date']), (True, None))
        resumed = self.call(self.manager, 'POST', f'{self.base}/renewal/resume', {'reason': 'x'})
        self.assertFalse(resumed['renewal_stopped'])
        self.today = self.subscription.founding_ends_on
        activated = self.call(self.manager, 'POST', f'{self.base}/activate', {
            'reason': 'paid by cheque', **period_json(billing_period(self.today, months=12)),
        })
        self.assertEqual(activated['status'], 'active')
        self.today = self.subscription.renewal_date
        covered = self.call(self.manager, 'POST', f'{self.base}/cover', {
            'reason': 'second cheque', **period_json(billing_period(self.subscription.founding_ends_on, 1, months=12)),
        })
        self.assertEqual(covered['status'], 'active')
        ended = self.call(self.manager, 'POST', f'{self.base}/end', {'reason': 'left'})
        self.assertEqual((ended['status'], ended['ended_on']), ('ended', self.today.isoformat()))
        log = self.call(self.manager, 'GET', f'{self.base}/log')
        self.assertEqual(log['items'][0]['reason'], 'left')

    def test_a_state_conflict_is_409_with_its_reason_and_a_bad_body_is_422(self):
        body = self.call(self.manager, 'POST', f'{self.base}/activate', self.settle_body(), expect=409)
        self.assertEqual((body['code'], body['details']['reason']), ('conflict', 'founding_not_ended'))
        for path, payload in (
            (f'{self.base}/end', {}), (f'{self.base}/end', {'reason': 'x', 'extra': 1}), (f'{self.base}/founding-end', {'reason': 'x', 'founding_ends_on': 'x'}),
            (f'{self.base}/cycle', {'reason': 'x', 'cycle': 'yearly', 'prices': 'no'}), (f'{self.base}/lines', {**self.lines_review(self.subscription), 'reason': 'x', 'lines': 'no'}),
        ):
            self.assertEqual(self.call(self.manager, 'POST' if 'lines' not in path else 'PUT', path, payload, expect=422)['code'], 'invalid')
        patch = self.call(self.manager, 'PATCH', self.base, {'reason': 'x', 'customer_id': 1}, expect=409)
        self.assertEqual(patch['details']['reason'], 'customer_fixed')
        self.assertEqual(self.call(self.manager, 'PATCH', self.base, {'reason': 'x'}, expect=422)['code'], 'invalid')

    def test_every_write_route_needs_its_own_capability(self):
        write_routes = (
            ('POST', SUBSCRIPTIONS, self.create_body(), MANAGE),
            ('PATCH', self.base, {'reason': 'r', 'admin_name': 'N', 'expected_revision': self.subscription.revision}, MANAGE),
            ('PUT', f'{self.base}/lines', {**self.lines_review(self.subscription), 'reason': 'r', 'lines': [{'product_id': self.crm.id, 'quantity': 1}]}, MANAGE),
            ('POST', f'{self.base}/cycle', {'reason': 'r', 'cycle': 'yearly', 'prices': []}, MANAGE),
            ('POST', f'{self.base}/founding-end', {'reason': 'r', 'founding_ends_on': self.day(30).isoformat()}, MANAGE),
            ('POST', f'{self.base}/renewal/stop', {'reason': 'r'}, MANAGE),
            ('POST', f'{self.base}/renewal/resume', {'reason': 'r'}, MANAGE),
            ('POST', f'{self.base}/activate', self.settle_body(), ACTIVATE),
            ('POST', f'{self.base}/cover', self.settle_body(), ACTIVATE),
            ('POST', f'{self.base}/end', {'reason': 'r'}, END),
        )
        holders = {MANAGE: self.manage_only, ACTIVATE: self.activate_only, END: self.end_only}
        for method, path, payload, capability in write_routes:
            for user in (self.outsider, self.reader, *(holder for key, holder in holders.items() if key != capability)):
                with self.subTest(route=f'{method} {path}', user=user.login):
                    self.assertEqual(self.call(user, 'POST' if method == 'POST' else method, path, payload, expect=403)['code'], 'forbidden')
            with self.subTest(route=f'{method} {path}', holder=holders[capability].login):
                response = self.api_as(holders[capability], method, path, payload)
                self.assertNotEqual(response.status_code, 403, response.text)

    def test_the_failed_request_changes_nothing(self):
        before = (self.subscription.revision, len(self.subscription.log_ids))
        self.call(self.manager, 'POST', f'{self.base}/activate', self.settle_body(), expect=409)
        self.subscription.invalidate_recordset()
        self.assertEqual((self.subscription.revision, len(self.subscription.log_ids)), before)

    def test_the_timer_step_before_an_action_is_part_of_the_action(self):
        self.today = self.subscription.founding_ends_on + timedelta(days=30)
        self.subscription._liwan_settle_timers()
        self.today += timedelta(days=1)
        body = self.call(self.manager, 'POST', f'{self.base}/founding-end', {'reason': 'x', 'founding_ends_on': self.day(60).isoformat()}, expect=409)
        self.assertEqual(body['details']['reason'], 'not_founding')


@tagged('post_install', '-at_install', 'liwan')
class TestSettingsRoutes(LiwanSubscriptionsCase):
    path = f'{SUBSCRIPTIONS}/settings'

    def test_read_gives_the_typed_values_the_revision_and_who_may_change_them(self):
        body = self.call(self.reader, 'GET', self.path)
        self.assertEqual(
            body,
            {
                'grace_days': 7, 'suspension_days': 30, 'default_cycle': 'monthly', 'default_founding_days': 14,
                'one_live_per_customer': True, 'customer_notices_enabled': True, 'founding_notice_days_first': 7,
                'founding_notice_days_second': 1, 'suspension_notice_days_first': 3, 'suspension_notice_days_second': 1,
                'can_manage': False, 'revision': 1,
            },
        )
        self.assertTrue(self.call(self.manager, 'GET', self.path)['can_manage'])

    def test_a_write_changes_the_given_keys_and_raises_the_revision(self):
        body = self.call(self.manager, 'PUT', self.path, {'revision': 1, 'grace_days': 10, 'customer_notices_enabled': False})
        self.assertEqual((body['grace_days'], body['customer_notices_enabled'], body['revision'], body['suspension_days']), (10, False, 2, 30))
        self.assertEqual(self.settings.grace_days, 10)

    def test_a_stale_revision_is_a_conflict_and_changes_nothing(self):
        self.call(self.manager, 'PUT', self.path, {'revision': 1, 'grace_days': 10})
        body = self.call(self.manager, 'PUT', self.path, {'revision': 1, 'grace_days': 20}, expect=409)
        self.assertEqual(body['code'], 'conflict')
        self.assertEqual(self.settings.grace_days, 10)

    def test_bad_values_are_422_on_their_key(self):
        cases = (
            ('grace_days', 0), ('grace_days', 91), ('grace_days', True), ('grace_days', '7'), ('suspension_days', 366),
            ('default_cycle', 'weekly'), ('default_founding_days', -1), ('one_live_per_customer', 'yes'),
            ('founding_notice_days_first', 0), ('founding_notice_days_second', 90), ('revision_extra', 1),
        )
        for key, value in cases:
            with self.subTest(key=key, value=value):
                body = self.call(self.manager, 'PUT', self.path, {'revision': 1, key: value}, expect=422)
                self.assertEqual((body['code'], body['field']), ('invalid', key))
        self.assertEqual(self.call(self.manager, 'PUT', self.path, {'grace_days': 5}, expect=422)['field'], 'revision')
        self.assertEqual(self.call(self.manager, 'PUT', self.path, {'revision': 1}, expect=422)['code'], 'invalid')

    def test_the_two_notice_days_stay_in_order(self):
        body = self.call(self.manager, 'PUT', self.path, {'revision': 1, 'founding_notice_days_first': 1, 'founding_notice_days_second': 1}, expect=422)
        self.assertEqual(body['field'], 'founding_notice_days_first')
        body = self.call(self.manager, 'PUT', self.path, {'revision': 1, 'suspension_notice_days_second': 5}, expect=422)
        self.assertEqual(body['field'], 'suspension_notice_days_first')

    def test_only_the_settings_capability_writes_them(self):
        for user in (self.reader, self.manage_only, self.outsider):
            self.assertEqual(self.call(user, 'PUT', self.path, {'revision': 1, 'grace_days': 9}, expect=403)['code'], 'forbidden')
        self.assertEqual(self.call(self.settings_only, 'PUT', self.path, {'revision': 1, 'grace_days': 9})['grace_days'], 9)

    def test_the_settings_drive_the_clocks(self):
        self.call(self.manager, 'PUT', self.path, {'revision': 1, 'grace_days': 2, 'suspension_days': 5})
        subscription = self.make()
        self.today = subscription.founding_ends_on
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.grace_ends_on, self.today + timedelta(days=1))
        self.today = subscription.grace_ends_on + timedelta(days=1)
        subscription._liwan_settle_timers()
        self.assertEqual(subscription.suspension_ends_on, self.today + timedelta(days=4))
