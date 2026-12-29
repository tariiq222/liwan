# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The modules the Liwan team may turn on for a subscription line: registered modules, each with what it requires."""
from odoo.tests import tagged

from odoo.addons.liwan_subscriptions.serializers.snapshot import dump_snapshot
from odoo.addons.liwan_subscriptions.serializers.subscription import dump_subscription
from odoo.addons.liwan_subscriptions.tests.common import (
    ABSENT,
    SUBSCRIPTIONS,
    SubscriptionEventsCase,
    line_options,
)

APPLICATION = 'probe.enabled'
STAFF = 'probe.staff'
PAY = 'probe.pay'
SEATS = 'probe.seats'
UNKNOWN = 'probe.nothing'


def probe_definitions():
    """An application with a module, a second module that requires the first, and a limit."""
    owned = {'owner': 'liwan_platform_center', 'module': 'liwan_platform_center'}
    module = {'type': 'boolean', 'parent': APPLICATION, 'label_ar': 'وحدة', 'label_en': 'Module', **owned}
    return (
        {'key': APPLICATION, 'type': 'boolean', **owned},
        {'key': STAFF, **module},
        {'key': PAY, 'requires': (STAFF,), **module},
        {'key': SEATS, 'type': 'limit', **owned},
    )


@tagged('post_install', '-at_install', 'liwan')
class TestVendorSubscriptionLineOptions(SubscriptionEventsCase):

    def setUp(self):
        super().setUp()
        registry = type(self.env['liwan.feature.registry'])
        definitions = registry._liwan_feature_definitions
        self.patch(registry, '_liwan_feature_definitions', lambda model: (*definitions(model), *probe_definitions()))
        self.subscription = self.make()

    def specs(self, **crm):
        """The two default lines with the members of ``crm`` added to the first."""
        first, second = self.default_lines()
        return [{**first, **crm}, second]

    def set_lines(self, **crm):
        return self.subscription.with_user(self.manager)._liwan_set_lines(self.specs(**crm), 'modules', expected_revision=self.subscription.with_user(self.manager).revision, expected_lines=self.subscription.with_user(self.manager)._liwan_reviewed_lines())

    def state(self):
        """What a refused change leaves alone."""
        self.env.flush_all()
        self.env.invalidate_all()
        lines = self.subscription.line_ids.sorted('id')
        return (
            self.subscription.revision, len(self.events(self.subscription)), self.subscription.log_ids.ids,
            [(line.id, line.quantity, line.options) for line in lines],
        )

    def assert_refused_everywhere(self, options, reason, *named):
        """The hook, a create and a lines update refuse ``options`` alike, and nothing is written."""
        before, party = self.state(), self.new_party()
        for name, call in {
            'hook': lambda: self.env['liwan.subscription']._liwan_check_line_options(self.crm.product_variant_id, options),
            'create': lambda: self.make(party=party, lines=self.specs(options=options)),
            'update': lambda: self.set_lines(quantity=9, options=options),
        }.items():
            with self.subTest(name):
                error = self.refused(call, 422, 'invalid', reason=reason, field='lines')
                for key in named:
                    self.assertIn(key, str(error))
        self.assertEqual(self.state(), before)
        self.assertFalse(self.env['liwan.subscription'].search([('partner_id', '=', party.id)]))

    def assert_route_refuses(self, lines, reason):
        """The lines route answers 422 with ``reason`` for ``lines``, and nothing is written."""
        before = self.state()
        url = f'{SUBSCRIPTIONS}/{self.subscription.id}/lines'
        body = self.call(self.manager, 'PUT', url, {**self.lines_review(self.subscription), 'reason': 'modules', 'lines': lines}, expect=422)
        self.assertEqual((body['code'], body['field'], body['details']['reason']), ('invalid', 'lines', reason))
        self.assertEqual(self.state(), before)

    def route_lines(self, crm, desk=()):
        """The two lines as the route takes them, with the options of each."""
        return [
            {'product_id': self.crm.id, 'quantity': 9, 'options': list(crm)},
            {'product_id': self.desk.id, 'quantity': 5, 'options': list(desk)},
        ]

    def test_a_create_accepts_registered_modules_and_serves_them_sorted(self):
        for options in ([STAFF], [STAFF, PAY]):
            with self.subTest(options=options):
                subscription = self.make(lines=self.specs(options=options[::-1]))
                expected = {'APP-CRM': sorted(options), 'APP-HELPDESK': ABSENT}
                for body in (dump_subscription(subscription), dump_snapshot(subscription), self.events(subscription)[0]['data']):
                    self.assertEqual(line_options(body), expected)
                self.assertEqual([line.options for line in subscription.line_ids.sorted('id')], [sorted(options), False])

    def test_a_lines_update_accepts_registered_modules(self):
        self.set_lines(options=[STAFF])
        self.set_lines(options=[STAFF, PAY])
        line = self.subscription.line_ids.sorted('id')[0]
        self.assertEqual(line.options, [PAY, STAFF])
        self.assertEqual(self.events(self.subscription)[-1]['data']['lines'][0]['options'], [PAY, STAFF])

    def test_the_routes_accept_registered_modules(self):
        url = f'{SUBSCRIPTIONS}/{self.subscription.id}/lines'
        lines = [
            {'product_id': self.crm.id, 'quantity': 5, 'options': [STAFF, PAY]},
            {'product_id': self.desk.id, 'quantity': 5},
        ]
        updated = self.call(self.manager, 'PUT', url, {**self.lines_review(self.subscription), 'reason': 'modules', 'lines': lines})
        created = self.call(self.manager, 'POST', SUBSCRIPTIONS, {
            'customer_id': self.new_party().id, 'admin_name': 'Sara', 'admin_login': 'sara@rowad.example.sa', 'lines': lines,
        })
        for body in (updated, created):
            self.assertEqual(line_options(body), {'APP-CRM': [PAY, STAFF], 'APP-HELPDESK': ABSENT})

    def test_an_unknown_key_is_refused(self):
        self.assert_refused_everywhere([STAFF, UNKNOWN], 'module_unknown', UNKNOWN)

    def test_an_application_root_is_not_a_module(self):
        self.assert_refused_everywhere([APPLICATION], 'feature_not_module', APPLICATION)

    def test_a_limit_is_not_a_module(self):
        self.assert_refused_everywhere([SEATS], 'feature_not_module', SEATS)

    def test_a_module_needs_the_modules_it_requires(self):
        self.assert_refused_everywhere([PAY], 'module_requirement_missing', PAY, STAFF)

    def test_the_route_refuses_an_unknown_key(self):
        self.assert_route_refuses(self.route_lines([STAFF, UNKNOWN]), 'module_unknown')

    def test_the_route_refuses_an_application_root(self):
        self.assert_route_refuses(self.route_lines([APPLICATION]), 'feature_not_module')

    def test_the_route_refuses_a_module_without_what_it_requires(self):
        self.assert_route_refuses(self.route_lines([PAY]), 'module_requirement_missing')

    def test_the_route_saves_no_line_when_the_second_one_is_refused(self):
        self.assert_route_refuses(self.route_lines([STAFF], desk=[UNKNOWN]), 'module_unknown')
