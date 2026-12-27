# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The modules chosen for a line: how they are stored, who writes them, and what the readers and the revision make of them."""
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import SUBSCRIPTIONS, SubscriptionEventsCase, shape_problems
from odoo.addons.liwan_integrations_sa.models.constants import INTEGRATION_USER
from odoo.addons.liwan_subscriptions.models import gate
from odoo.addons.liwan_subscriptions.models.subscription import MACHINE_GROUP
from odoo.addons.liwan_subscriptions.models.subscription_line import (
    OPTION_KEY_MAX,
    OPTIONS_MAX,
)
from odoo.addons.liwan_subscriptions.serializers.snapshot import dump_snapshot
from odoo.addons.liwan_subscriptions.serializers.subscription import dump_subscription

LINE = 'liwan.subscription.line'
PAYROLL = 'hr.payroll'
ATTENDANCE = 'hr.attendance'


@tagged('post_install', '-at_install', 'liwan')
class TestSubscriptionLineOptions(SubscriptionEventsCase):

    def setUp(self):
        super().setUp()
        self.subscription = self.make()
        self.crm_line, self.desk_line = self.subscription.line_ids.sorted('id')

    def choose(self, lines, options):
        with gate.opened(LINE):
            lines.write({'options': options})

    def stored(self, line):
        """The value of the column itself, past the cache."""
        self.env.flush_all()
        self.env.cr.execute('SELECT options FROM liwan_subscription_line WHERE id = %s', (line.id,))
        return self.env.cr.fetchone()[0]

    # ---- the storage ----

    def test_a_new_line_has_the_base_alone(self):
        self.assertEqual((self.crm_line.options, self.stored(self.crm_line)), ([], []))

    def test_the_options_are_stored_in_order(self):
        self.choose(self.crm_line, [PAYROLL, ATTENDANCE])
        self.assertEqual(self.stored(self.crm_line), [ATTENDANCE, PAYROLL])
        self.crm_line.invalidate_recordset(['options'])
        self.assertEqual(self.crm_line.options, [ATTENDANCE, PAYROLL])
        with gate.opened(LINE):
            self.crm_line.unlink()
            line = self.env[LINE].create({
                'subscription_id': self.subscription.id, 'product_id': self.crm.product_variant_id.id, 'options': [PAYROLL, ATTENDANCE],
            })
        self.assertEqual((line.options, self.stored(line)), ([ATTENDANCE, PAYROLL], [ATTENDANCE, PAYROLL]))

    def test_no_options_are_an_empty_list_and_never_null(self):
        for empty in ([], None, False):
            with self.subTest(empty=empty):
                self.choose(self.crm_line, [PAYROLL])
                self.choose(self.crm_line, empty)
                self.assertEqual((self.crm_line.options, self.stored(self.crm_line)), ([], []))

    def test_a_bad_list_is_refused(self):
        self.choose(self.crm_line, [PAYROLL])
        for name, options in {
            'text': PAYROLL,
            'a mapping': {PAYROLL: True},
            'a number in the list': [PAYROLL, 7],
            'a null in the list': [None],
            'an empty key': [''],
            'a key with a space before it': [f' {PAYROLL}'],
            'a key with a space after it': [f'{PAYROLL} '],
            'a key that is too long': ['k' * (OPTION_KEY_MAX + 1)],
            'too many keys': [f'app.option{index}' for index in range(OPTIONS_MAX + 1)],
            'a repeated key': [PAYROLL, ATTENDANCE, PAYROLL],
        }.items():
            with self.subTest(name):
                self.refused(lambda options=options: self.choose(self.crm_line, options), 422, 'invalid', field='lines')
        self.assertEqual(self.stored(self.crm_line), [PAYROLL])

    def test_the_limits_themselves_are_accepted(self):
        options = sorted(f'app.option{index}'.ljust(OPTION_KEY_MAX, 'x') for index in range(OPTIONS_MAX))
        self.choose(self.crm_line, options)
        self.assertEqual(self.crm_line.options, options)

    def test_the_upgrade_gives_existing_lines_the_base_alone(self):
        self.env.flush_all()
        self.env.cr.execute('ALTER TABLE liwan_subscription_line ALTER COLUMN options DROP NOT NULL')
        self.env.cr.execute('UPDATE liwan_subscription_line SET options = NULL')
        self.env[LINE]._init_column('options')
        self.assertEqual([self.stored(line) for line in (self.crm_line, self.desk_line)], [[], []])

    # ---- who writes them ----

    def test_the_machine_identity_does_not_write_the_options(self):
        machine = self.env.ref(INTEGRATION_USER)
        self.assertTrue(machine.has_group(MACHINE_GROUP))
        mine = self.crm_line.with_user(machine).with_company(self.company)
        with gate.opened(LINE), self.assertRaisesRegex(AccessError, 'cannot write options'):
            mine.write({'usage_used': 1.0, 'options': [PAYROLL]})
        self.assertEqual(self.crm_line.options, [])

    def test_the_options_are_written_by_the_actions_only(self):
        self.refused(lambda: self.crm_line.write({'options': [PAYROLL]}), 403, 'forbidden')

    # ---- the readers ----

    def test_every_line_carries_its_options(self):
        self.choose(self.crm_line, [PAYROLL, ATTENDANCE])
        expected = {'APP-CRM': [ATTENDANCE, PAYROLL], 'APP-HELPDESK': []}
        for name, body in {
            'snapshot': dump_snapshot(self.subscription), 'served': dump_subscription(self.subscription),
            'route': self.call(self.reader, 'GET', f'{SUBSCRIPTIONS}/{self.subscription.id}'),
        }.items():
            with self.subTest(name):
                self.assertEqual({line['product_code']: line['options'] for line in body['lines']}, expected)

    # ---- the revision ----

    def test_a_change_of_the_options_is_one_revision_with_its_event(self):
        before = self.subscription.revision
        self.choose(self.crm_line, [PAYROLL, ATTENDANCE])
        self.assertEqual(self.subscription.revision, before + 1)
        event = self.events(self.subscription)[-1]
        self.assertEqual((event['type'], event['data']['revision']), ('subscription.updated', before + 1))
        self.assertEqual(event['data'], dump_snapshot(self.subscription))
        self.assertEqual(event['data']['lines'][0]['options'], [ATTENDANCE, PAYROLL])
        expected = self.fixture('subscription.updated')['data']
        self.assertEqual(shape_problems(event['data']['lines'], expected['lines']), [])

    def test_the_same_options_in_another_order_raise_nothing(self):
        self.choose(self.crm_line, [PAYROLL, ATTENDANCE])
        before = (self.subscription.revision, len(self.events(self.subscription)))
        self.choose(self.crm_line, [PAYROLL, ATTENDANCE])
        self.choose(self.crm_line, [ATTENDANCE, PAYROLL])
        self.assertEqual((self.subscription.revision, len(self.events(self.subscription))), before)

    def test_one_write_on_two_lines_is_one_revision(self):
        before = self.subscription.revision
        self.choose(self.crm_line + self.desk_line, [PAYROLL])
        self.assertEqual(self.subscription.revision, before + 1)
        self.assertEqual([line['options'] for line in self.events(self.subscription)[-1]['data']['lines']], [[PAYROLL], [PAYROLL]])
