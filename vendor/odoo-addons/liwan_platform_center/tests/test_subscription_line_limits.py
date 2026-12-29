# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The limits the Liwan team may set for a subscription line: registered limits, whatever application they belong to."""
from odoo.tests import tagged

from odoo.addons.liwan_subscriptions.serializers.snapshot import dump_snapshot
from odoo.addons.liwan_subscriptions.serializers.subscription import dump_subscription
from odoo.addons.liwan_subscriptions.tests.common import (
    ABSENT,
    SUBSCRIPTIONS,
    SubscriptionEventsCase,
    line_limits,
)

from .test_subscription_line_options import (
    APPLICATION,
    SEATS,
    STAFF,
    UNKNOWN,
    probe_definitions,
)


@tagged('post_install', '-at_install', 'liwan')
class TestVendorSubscriptionLineLimits(SubscriptionEventsCase):

    def setUp(self):
        super().setUp()
        registry = type(self.env['liwan.feature.registry'])
        definitions = registry._liwan_feature_definitions
        self.patch(registry, '_liwan_feature_definitions', lambda model: (*definitions(model), *probe_definitions()))
        self.subscription = self.make()
        self.url = f'{SUBSCRIPTIONS}/{self.subscription.id}/lines'

    def specs(self, **crm):
        """The two default lines with the members of ``crm`` added to the first."""
        first, second = self.default_lines()
        return [{**first, **crm}, second]

    def set_lines(self, **crm):
        target = self.subscription.with_user(self.manager)
        return target._liwan_set_lines(
            self.specs(**crm), 'limits', expected_revision=target.revision, expected_lines=target._liwan_reviewed_lines(),
        )

    def put(self, user, expect=200, **crm):
        """PUT the two default lines through the route, with the members of ``crm`` on the first."""
        body = self.call(user, 'PUT', self.url, {
            **self.lines_review(self.subscription), 'reason': 'limits', 'lines': self.specs(**crm),
        }, expect=expect)
        self.env.invalidate_all()
        return body

    def state(self):
        """What a refused change leaves alone."""
        self.env.flush_all()
        self.env.invalidate_all()
        lines = self.subscription.line_ids.sorted('id')
        return (
            self.subscription.revision, len(self.events(self.subscription)), self.subscription.log_ids.ids,
            [(line.id, line.quantity, line.limits) for line in lines],
        )

    def assert_refused_everywhere(self, limits, reason, named):
        """The hook, a create, a lines update and the route refuse ``limits`` alike, and nothing is written."""
        self.set_lines(limits={SEATS: 3})
        before, party = self.state(), self.new_party()
        for name, call in {
            'hook': lambda: self.env['liwan.subscription']._liwan_check_line_limits(self.crm.product_variant_id, limits),
            'create': lambda: self.make(party=party, lines=self.specs(limits=limits)),
            'update': lambda: self.set_lines(quantity=9, limits=limits),
        }.items():
            with self.subTest(name):
                error = self.refused(call, 422, 'invalid', reason=reason, field='lines')
                self.assertIn(named, str(error))
        body = self.put(self.manager, expect=422, quantity=9, limits=limits)
        self.assertEqual((body['code'], body['field'], body['details']['reason']), ('invalid', 'lines', reason))
        self.assertEqual(self.state(), before)
        self.assertFalse(self.env['liwan.subscription'].search([('partner_id', '=', party.id)]))

    def test_a_registered_limit_is_saved_and_sent(self):
        served = self.put(self.manager, limits={SEATS: 3})
        line = self.subscription.line_ids.sorted('id')[0]
        self.assertEqual(line.limits, {SEATS: 3})
        expected = {'APP-CRM': {SEATS: 3}, 'APP-HELPDESK': ABSENT}
        event = self.events(self.subscription)[-1]['data']
        for body in (served, dump_subscription(self.subscription), dump_snapshot(self.subscription), event):
            self.assertEqual(line_limits(body), expected)

    def test_an_unknown_key_is_refused(self):
        self.assert_refused_everywhere({SEATS: 1, UNKNOWN: 1}, 'limit_unknown', UNKNOWN)

    def test_a_module_is_not_a_limit(self):
        self.assert_refused_everywhere({STAFF: 1}, 'feature_not_limit', STAFF)

    def test_an_application_root_is_not_a_limit(self):
        self.assert_refused_everywhere({APPLICATION: 1}, 'feature_not_limit', APPLICATION)

    def test_setting_limits_needs_the_manage_capability(self):
        before = self.state()
        self.put(self.reader, expect=403, limits={SEATS: 3})
        self.assertEqual(self.state(), before)
