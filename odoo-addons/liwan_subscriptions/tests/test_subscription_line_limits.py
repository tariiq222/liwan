# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The limits set for a line: how they are stored, who writes them, what an edit of them does, and what the readers get."""
from datetime import timedelta

from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import (
    ABSENT,
    SUBSCRIPTIONS,
    SubscriptionEventsCase,
    line_limits,
    line_options,
)
from odoo.addons.liwan_integrations_sa.models.constants import INTEGRATION_USER
from odoo.addons.liwan_subscriptions.models import gate
from odoo.addons.liwan_subscriptions.models.subscription import MACHINE_GROUP
from odoo.addons.liwan_subscriptions.models.subscription_line import (
    LIMIT_KEY_MAX,
    LIMIT_VALUE_MAX,
    LIMITS_MAX,
)
from odoo.addons.liwan_subscriptions.serializers.snapshot import dump_snapshot
from odoo.addons.liwan_subscriptions.serializers.subscription import dump_subscription

LINE = 'liwan.subscription.line'
CHANNELS = 'inbox.channels'
AGENTS = 'inbox.team.agents'
PAYROLL = 'hr.payroll'
# What an edit stamps on the snapshot besides the lines.
STAMPS = ('revision', 'updated_at')


@tagged('post_install', '-at_install', 'liwan')
class TestSubscriptionLineLimits(SubscriptionEventsCase):

    def setUp(self):
        super().setUp()
        self.subscription = self.make()
        self.crm_line, self.desk_line = self.subscription.line_ids.sorted('id')
        self.url = f'{SUBSCRIPTIONS}/{self.subscription.id}/lines'

    def allow(self):
        """Accept limits and modules, as an extension does by overriding the hooks; the calls the one on limits gets."""
        calls = []
        model = type(self.env['liwan.subscription'])
        self.patch(
            model, '_liwan_check_line_limits',
            lambda record, variant, limits: calls.append((variant.default_code, limits)),
        )
        self.patch(model, '_liwan_check_line_options', lambda record, variant, options: None)
        return calls

    def stored(self, line):
        """The value of the column itself, past the cache."""
        self.env.flush_all()
        self.env.cr.execute('SELECT limits FROM liwan_subscription_line WHERE id = %s', (line.id,))
        return self.env.cr.fetchone()[0]

    def specs(self, crm=None, desk=None):
        """The two default lines with the members of ``crm`` and ``desk`` added."""
        first, second = self.default_lines()
        return [{**first, **(crm or {})}, {**second, **(desk or {})}]

    def set_lines(self, specs, reason='more channels', subscription=None):
        target = (subscription or self.subscription).with_user(self.manager)
        return target._liwan_set_lines(
            specs, reason, expected_revision=target.revision, expected_lines=target._liwan_reviewed_lines(),
        )

    def put(self, expect=200, **crm):
        """PUT the two default lines through the route, with the members of ``crm`` on the first."""
        body = self.call(self.manager, 'PUT', self.url, {
            **self.lines_review(self.subscription), 'reason': 'limits', 'lines': self.specs(crm=crm),
        }, expect=expect)
        self.env.invalidate_all()
        return body

    def limits(self, subscription=None):
        lines = (subscription or self.subscription).line_ids
        return {line.product_id.default_code: line.limits for line in lines}

    def state(self):
        """What a refused or empty change leaves alone."""
        return self.subscription.revision, len(self.events(self.subscription)), len(self.subscription.log_ids), self.limits()

    def line_notes(self):
        return self.subscription.log_ids.filtered(lambda row: row.kind == 'line').sorted('id')

    # ---- a line without limits ----

    def test_a_line_without_limits_serves_and_snapshots_as_before(self):
        self.allow()
        self.assertEqual((self.crm_line.limits, self.stored(self.crm_line)), (False, None))
        before = dump_snapshot(self.subscription)
        self.assertEqual(before['lines'], [
            {'product_code': 'APP-CRM', 'quantity': 5, 'free_until': None},
            {'product_code': 'APP-HELPDESK', 'quantity': 5, 'free_until': None},
        ])
        for line in dump_subscription(self.subscription)['lines']:
            self.assertEqual(set(line), {
                'id', 'product_id', 'product_code', 'product_name', 'quantity', 'unit_price', 'free_until', 'usage_used', 'usage_limit',
            })
        self.set_lines(self.specs(crm={'limits': {CHANNELS: 2}}))
        self.set_lines(self.specs(crm={'limits': {}}))
        after = dump_snapshot(self.subscription)
        self.assertEqual(
            {key: value for key, value in after.items() if key not in STAMPS},
            {key: value for key, value in before.items() if key not in STAMPS},
        )

    def test_the_upgrade_changes_no_revision_and_sends_nothing(self):
        before, snapshot, served = self.state(), dump_snapshot(self.subscription), dump_subscription(self.subscription)
        self.env.flush_all()
        self.env.cr.execute('UPDATE liwan_subscription_line SET limits = NULL')
        self.env[LINE]._init_column('limits')
        self.env.invalidate_all()
        self.assertEqual([self.stored(line) for line in (self.crm_line, self.desk_line)], [None, None])
        self.assertEqual(self.state(), before)
        self.assertEqual(dump_snapshot(self.subscription), snapshot)
        self.assertEqual(dump_subscription(self.subscription), served)

    # ---- a line with limits ----

    def test_a_map_is_stored_served_and_sent(self):
        calls = self.allow()
        revision, sent = self.subscription.revision, len(self.events(self.subscription))
        self.set_lines(self.specs(crm={'limits': {CHANNELS: 2}}))
        self.assertEqual(self.stored(self.crm_line), {CHANNELS: 2})
        self.assertEqual(calls, [('APP-CRM', {CHANNELS: 2})])
        self.assertEqual(self.subscription.revision, revision + 1)
        new = self.events(self.subscription)[sent:]
        self.assertEqual([(item['type'], item['data']['revision']) for item in new], [('subscription.updated', revision + 1)])
        self.assertEqual(new[0]['data'], dump_snapshot(self.subscription))
        for name, body in {
            'event': new[0]['data'], 'served': dump_subscription(self.subscription),
            'route': self.call(self.reader, 'GET', f'{SUBSCRIPTIONS}/{self.subscription.id}'),
        }.items():
            with self.subTest(name):
                self.assertEqual(line_limits(body), {'APP-CRM': {CHANNELS: 2}, 'APP-HELPDESK': ABSENT})

    def test_a_create_takes_limits_and_an_empty_map_is_none(self):
        calls = self.allow()
        created = self.call(self.manager, 'POST', SUBSCRIPTIONS, {
            'customer_id': self.new_party().id, 'admin_name': 'Sara', 'admin_login': 'sara@rowad.example.sa',
            'lines': self.specs(crm={'limits': {CHANNELS: 2}}, desk={'limits': {}}),
        })
        self.assertEqual(line_limits(created), {'APP-CRM': {CHANNELS: 2}, 'APP-HELPDESK': ABSENT})
        self.assertEqual(calls, [('APP-CRM', {CHANNELS: 2})])
        subscription = self.env['liwan.subscription'].browse(created['id'])
        self.assertEqual(
            [(item['type'], line_limits(item['data'])) for item in self.events(subscription)],
            [('subscription.created', {'APP-CRM': {CHANNELS: 2}, 'APP-HELPDESK': ABSENT})],
        )

    def test_limits_left_out_keep_the_map_and_given_replace_it(self):
        calls = self.allow()
        self.assertEqual(line_limits(self.put(limits={CHANNELS: 2, AGENTS: 5}))['APP-CRM'], {CHANNELS: 2, AGENTS: 5})
        before = self.state()
        self.assertEqual(line_limits(self.put())['APP-CRM'], {CHANNELS: 2, AGENTS: 5})
        self.assertEqual(line_limits(self.put(limits={AGENTS: 5, CHANNELS: 2}))['APP-CRM'], {CHANNELS: 2, AGENTS: 5})
        self.assertEqual(self.state(), before, 'the same map changes nothing')
        self.assertEqual(line_limits(self.put(limits={CHANNELS: 3}))['APP-CRM'], {CHANNELS: 3})
        self.assertEqual(self.subscription.revision, before[0] + 1)
        self.assertEqual(line_limits(self.put(limits={})), {'APP-CRM': ABSENT, 'APP-HELPDESK': ABSENT})
        self.assertEqual(self.subscription.revision, before[0] + 2)
        self.assertEqual(line_limits(dump_snapshot(self.subscription))['APP-CRM'], ABSENT)
        self.assertIsNone(self.stored(self.crm_line))
        self.assertEqual(calls, [('APP-CRM', {CHANNELS: 2, AGENTS: 5}), ('APP-CRM', {CHANNELS: 3})], 'only a new map is judged')

    def test_zero_is_kept_apart_from_no_override(self):
        self.allow()
        self.set_lines(self.specs(crm={'limits': {CHANNELS: 0}}))
        self.assertEqual(self.stored(self.crm_line), {CHANNELS: 0})
        self.assertEqual(line_limits(dump_snapshot(self.subscription))['APP-CRM'], {CHANNELS: 0})
        revision = self.subscription.revision
        self.set_lines(self.specs(crm={'limits': {}}))
        self.assertEqual((self.stored(self.crm_line), self.subscription.revision), (None, revision + 1))

    # ---- the shape ----

    def test_a_bad_map_is_refused_and_nothing_is_saved(self):
        self.allow()
        self.put(limits={CHANNELS: 2})
        before = self.state()
        for name, limits in {
            'null': None,
            'a list': [CHANNELS],
            'an empty list': [],
            'text': CHANNELS,
            'a null value': {CHANNELS: None},
            'a negative number': {CHANNELS: -1},
            'a fraction': {CHANNELS: 1.5},
            'a boolean': {CHANNELS: True},
            'text as a number': {CHANNELS: '2'},
            'a number that is too large': {CHANNELS: LIMIT_VALUE_MAX + 1},
            'a key with a space before it': {f' {CHANNELS}': 1},
            'a key with a line end after it': {f'{CHANNELS}\n': 1},
            'a key without a dot': {'seats': 1},
            'a key with a capital': {'inbox.Channels': 1},
            'an empty key': {'': 1},
            'a key that is too long': {'app.'.ljust(LIMIT_KEY_MAX + 1, 'x'): 1},
            'too many keys': {f'app.limit{index}': 1 for index in range(LIMITS_MAX + 1)},
        }.items():
            with self.subTest(name):
                refusal = self.put(expect=422, quantity=9, limits=limits)
                self.assertEqual((refusal['code'], refusal['field']), ('invalid', 'lines'))
                self.assertEqual((self.state(), self.crm_line.quantity), (before, 5))

    def test_the_bounds_themselves_are_accepted(self):
        self.allow()
        limits = {f'app.limit{index}'.ljust(LIMIT_KEY_MAX, 'x'): LIMIT_VALUE_MAX for index in range(LIMITS_MAX)}
        self.assertEqual(line_limits(self.put(limits=limits))['APP-CRM'], limits)

    def test_the_line_itself_refuses_a_bad_map(self):
        def write():
            with gate.opened(LINE):
                self.crm_line.write({'limits': {'seats': 1}})

        self.refused(write, 422, 'invalid', field='lines')

    def test_the_review_does_not_take_limits(self):
        self.allow()
        review = self.lines_review(self.subscription)
        review['expected_lines'][0]['limits'] = {CHANNELS: 2}
        refusal = self.call(self.manager, 'PUT', self.url, {**review, 'reason': 'limits', 'lines': self.specs()}, expect=422)
        self.assertEqual((refusal['code'], refusal['field']), ('invalid', 'limits'))

    # ---- who writes them ----

    def test_limits_are_refused_without_an_extension(self):
        self.refuse_limits()
        before = self.state()
        specs = self.specs(crm={'quantity': 9}, desk={'limits': {CHANNELS: 2}})
        self.refused(lambda: self.set_lines(specs), 422, 'invalid', field='lines')
        self.assertEqual((self.state(), self.crm_line.quantity), (before, 5))
        party = self.new_party()
        self.refused(lambda: self.make(party=party, lines=specs), 422, 'invalid', field='lines')
        self.assertFalse(self.env['liwan.subscription'].search([('partner_id', '=', party.id)]))
        self.set_lines(self.specs(crm={'limits': {}}))
        self.assertEqual(self.state(), before)

    def test_the_machine_identity_does_not_write_limits(self):
        machine = self.env.ref(INTEGRATION_USER)
        self.assertTrue(machine.has_group(MACHINE_GROUP))
        mine = self.crm_line.with_user(machine).with_company(self.company)
        with gate.opened(LINE), self.assertRaisesRegex(AccessError, 'cannot write limits'):
            mine.write({'usage_used': 1.0, 'limits': {CHANNELS: 2}})
        self.assertIs(self.crm_line.limits, False)

    def test_the_limits_are_written_by_the_actions_only(self):
        self.refused(lambda: self.crm_line.write({'limits': {CHANNELS: 2}}), 403, 'forbidden')

    # ---- the log ----

    def test_a_change_of_limits_is_one_log_row_with_the_reason(self):
        self.allow()
        self.set_lines(self.specs(crm={'limits': {AGENTS: 5, CHANNELS: 2}}), 'they grew')
        self.set_lines(self.specs(crm={'limits': {}}), 'they shrank')
        shown = f'{CHANNELS}=2, {AGENTS}=5'
        self.assertEqual([(row.detail, row.reason, row.trigger, row.user_id, row.revision_after) for row in self.line_notes()], [
            (f'APP-CRM: limits default -> {shown}', 'they grew', 'seller', self.manager, 2),
            (f'APP-CRM: limits {shown} -> default', 'they shrank', 'seller', self.manager, 3),
        ])

    def test_a_change_of_limits_needs_a_reason(self):
        self.allow()
        before = self.state()
        self.refused(lambda: self.set_lines(self.specs(crm={'limits': {CHANNELS: 2}}), ' '), 422, 'invalid', field='reason')
        self.assertEqual(self.state(), before)

    def test_one_edit_of_several_lines_is_one_revision_and_one_event(self):
        self.allow()
        revision, sent = self.subscription.revision, len(self.events(self.subscription))
        self.set_lines(self.specs(crm={'options': [PAYROLL], 'limits': {CHANNELS: 2}}, desk={'limits': {AGENTS: 0}}))
        self.assertEqual(self.subscription.revision, revision + 1)
        new = self.events(self.subscription)[sent:]
        self.assertEqual([line_limits(item['data']) for item in new], [{'APP-CRM': {CHANNELS: 2}, 'APP-HELPDESK': {AGENTS: 0}}])
        self.assertEqual(line_options(new[0]['data']), {'APP-CRM': [PAYROLL], 'APP-HELPDESK': ABSENT})
        self.assertEqual(self.line_notes().mapped('detail'), [
            f'APP-CRM: options whole application -> {PAYROLL}', f'APP-CRM: limits default -> {CHANNELS}=2',
            f'APP-HELPDESK: limits default -> {AGENTS}=0',
        ])

    # ---- the first invoice and the states ----

    def test_an_open_first_invoice_does_not_stop_a_change_of_limits_alone(self):
        self.allow()
        self.today = self.subscription.founding_ends_on
        charge = self.bill(self.subscription)
        self.assertEqual(self.subscription.status, 'founding')
        before = self.state()
        billed = charge.line_ids.mapped(lambda line: (line.quantity, line.unit_price))
        chosen = {'limits': {CHANNELS: 2}}
        for name, specs in {
            'nothing': self.specs(),
            'a quantity': self.specs(crm={**chosen, 'quantity': 6}),
            'a price': self.specs(crm={**chosen, 'unit_price': 90.0}),
            'a line removed': self.specs(crm=chosen)[:1],
        }.items():
            with self.subTest(name):
                self.refused(lambda specs=specs: self.set_lines(specs), 409, 'conflict', reason='charge_invoiced')
        self.assertEqual(self.state(), before)
        self.set_lines(self.specs(crm=chosen))
        self.assertEqual((self.limits()['APP-CRM'], self.subscription.revision), ({CHANNELS: 2}, before[0] + 1))
        self.set_lines(self.specs(crm={'options': [PAYROLL], 'limits': {CHANNELS: 3}}))
        self.assertEqual((self.crm_line.options, self.crm_line.limits), ([PAYROLL], {CHANNELS: 3}))
        self.assertEqual(self.subscription.charge_ids, charge)
        self.assertEqual(charge.line_ids.mapped(lambda line: (line.quantity, line.unit_price)), billed)

    def test_a_suspended_or_ended_subscription_keeps_its_limits(self):
        self.allow()
        self.set_lines(self.specs(crm={'limits': {CHANNELS: 2}}))
        specs = self.specs(crm={'limits': {CHANNELS: 3}})
        self.today = self.subscription.founding_ends_on
        self.subscription._liwan_settle_timers()
        self.today = self.subscription.grace_ends_on + timedelta(days=1)
        self.subscription._liwan_settle_timers()
        self.assertEqual(self.subscription.status, 'suspended')
        self.refused(lambda: self.set_lines(specs), 409, 'conflict', reason='not_editable')
        self.subscription._liwan_end('over')
        self.refused(lambda: self.set_lines(specs), 409, 'conflict', reason='not_editable')
        self.assertEqual(self.limits()['APP-CRM'], {CHANNELS: 2})

    def test_a_removed_line_forgets_its_limits_and_an_added_one_takes_them(self):
        self.allow()
        self.set_lines(self.specs(desk={'limits': {CHANNELS: 2}}))
        self.set_lines(self.specs()[:1])
        self.set_lines(self.specs())
        self.assertIs(self.limits()['APP-HELPDESK'], False)
        self.assertIn('limits default', self.line_notes()[-1].detail)
        self.set_lines(self.specs()[:1])
        self.set_lines(self.specs(desk={'limits': {CHANNELS: 3}}))
        self.assertEqual(self.limits()['APP-HELPDESK'], {CHANNELS: 3})
        self.assertIn(f'limits {CHANNELS}=3', self.line_notes()[-1].detail)
