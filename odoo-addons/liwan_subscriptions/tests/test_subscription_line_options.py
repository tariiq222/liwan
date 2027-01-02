# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The modules chosen for a line: how they are stored, who writes them, what an edit of them does, and what the readers get."""
from datetime import timedelta

from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import (
    ABSENT,
    SUBSCRIPTIONS,
    SubscriptionEventsCase,
    line_options,
    shape_problems,
)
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

    def test_a_new_line_has_no_choice(self):
        self.assertEqual((self.crm_line.options, self.stored(self.crm_line)), (False, None))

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

    def test_an_empty_list_and_no_choice_are_stored_apart(self):
        for written, read, column in (([], [], []), (None, False, None), (False, False, None)):
            with self.subTest(written=written):
                self.choose(self.crm_line, [PAYROLL])
                self.choose(self.crm_line, written)
                self.assertEqual((self.crm_line.options, self.stored(self.crm_line)), (read, column))
                self.crm_line.invalidate_recordset(['options'])
                self.assertEqual(self.crm_line.options, read)

    def test_a_bad_list_is_refused(self):
        self.choose(self.crm_line, [PAYROLL])
        for name, options in {
            'text': PAYROLL,
            'an empty text': '',
            'a mapping': {PAYROLL: True},
            'an empty mapping': {},
            'zero': 0,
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

    def test_the_upgrade_makes_no_choice_for_existing_lines(self):
        self.env.flush_all()
        self.env.cr.execute('UPDATE liwan_subscription_line SET options = NULL')
        self.env[LINE]._init_column('options')
        self.assertEqual([self.stored(line) for line in (self.crm_line, self.desk_line)], [None, None])

    # ---- who writes them ----

    def test_the_machine_identity_does_not_write_the_options(self):
        machine = self.env.ref(INTEGRATION_USER)
        self.assertTrue(machine.has_group(MACHINE_GROUP))
        mine = self.crm_line.with_user(machine).with_company(self.company)
        with gate.opened(LINE), self.assertRaisesRegex(AccessError, 'cannot write options'):
            mine.write({'usage_used': 1.0, 'options': [PAYROLL]})
        self.assertIs(self.crm_line.options, False)

    def test_the_options_are_written_by_the_actions_only(self):
        self.refused(lambda: self.crm_line.write({'options': [PAYROLL]}), 403, 'forbidden')

    # ---- the readers ----

    def test_a_line_carries_its_options_only_when_they_were_chosen(self):
        for written, served in ((None, ABSENT), ([], []), ([PAYROLL, ATTENDANCE], [ATTENDANCE, PAYROLL])):
            self.choose(self.crm_line, written)
            for name, body in {
                'snapshot': dump_snapshot(self.subscription), 'served': dump_subscription(self.subscription),
                'route': self.call(self.reader, 'GET', f'{SUBSCRIPTIONS}/{self.subscription.id}'),
            }.items():
                with self.subTest(name, written=written):
                    self.assertEqual(line_options(body), {'APP-CRM': served, 'APP-HELPDESK': ABSENT})

    # ---- the actions ----

    def allow(self):
        """Turn modules on, as an extension does by overriding the hook; the calls it gets."""
        calls = []
        self.patch(
            type(self.env['liwan.subscription']), '_liwan_check_line_options',
            lambda record, variant, options: calls.append((variant.default_code, options)),
        )
        return calls

    def specs(self, crm=None, desk=None):
        """The two default lines with the members of ``crm`` and ``desk`` added."""
        first, second = self.default_lines()
        return [{**first, **(crm or {})}, {**second, **(desk or {})}]

    def set_lines(self, specs, reason='more modules', subscription=None):
        return (subscription or self.subscription).with_user(self.manager)._liwan_set_lines(specs, reason, expected_revision=(subscription or self.subscription).with_user(self.manager).revision, expected_lines=(subscription or self.subscription).with_user(self.manager)._liwan_reviewed_lines())

    def chosen(self, subscription=None):
        lines = (subscription or self.subscription).line_ids
        return {line.product_id.default_code: line.options for line in lines}

    def state(self):
        """What a refused or empty change leaves alone."""
        return self.subscription.revision, len(self.events(self.subscription)), len(self.subscription.log_ids), self.chosen()

    def line_notes(self):
        return self.subscription.log_ids.filtered(lambda row: row.kind == 'line').sorted('id')

    def test_a_create_stores_the_options_of_each_line_and_no_choice_when_left_out(self):
        calls = self.allow()
        subscription = self.make(lines=self.specs(crm={'options': [PAYROLL, ATTENDANCE]}))
        self.assertEqual(self.chosen(subscription), {'APP-CRM': [ATTENDANCE, PAYROLL], 'APP-HELPDESK': False})
        self.assertEqual(calls, [('APP-CRM', [ATTENDANCE, PAYROLL])])
        events = self.events(subscription)
        self.assertEqual([(item['type'], item['data']['revision']) for item in events], [('subscription.created', 1)])
        self.assertEqual(line_options(events[0]['data']), {'APP-CRM': [ATTENDANCE, PAYROLL], 'APP-HELPDESK': ABSENT})

    def test_a_create_stores_the_base_alone_and_an_explicit_no_choice(self):
        calls = self.allow()
        subscription = self.make(lines=self.specs(crm={'options': []}, desk={'options': None}))
        self.assertEqual(self.chosen(subscription), {'APP-CRM': [], 'APP-HELPDESK': False})
        self.assertEqual(line_options(self.events(subscription)[0]['data']), {'APP-CRM': [], 'APP-HELPDESK': ABSENT})
        self.assertEqual(calls, [])

    def test_each_change_to_a_choice_is_one_revision_and_no_change_is_none(self):
        self.allow()
        choices = ([], [PAYROLL], [ATTENDANCE])
        for old in (None, *choices):
            for new in choices if old is not None else (None, *choices):
                with self.subTest(old=old, new=new):
                    self.subscription = self.make(lines=self.specs(crm={'options': old}))
                    before = self.state()
                    self.set_lines(self.specs(crm={'options': new}))
                    after = self.state()
                    self.assertEqual(self.chosen()['APP-CRM'], False if new is None else new)
                    if old == new:
                        self.assertEqual(after, before)
                        continue
                    self.assertEqual([now - then for now, then in zip(after[:3], before[:3])], [1, 1, 1])
                    event = self.events(self.subscription)[-1]['data']
                    self.assertEqual((event['revision'], line_options(event)['APP-CRM']), (after[0], ABSENT if new is None else new))

    def test_options_left_out_keep_the_list_and_options_given_replace_it(self):
        self.allow()
        self.set_lines(self.specs(crm={'options': [PAYROLL]}))
        self.set_lines(self.specs(crm={'quantity': 6}))
        self.assertEqual(self.chosen(), {'APP-CRM': [PAYROLL], 'APP-HELPDESK': False})
        self.set_lines(self.specs(crm={'quantity': 6, 'options': [ATTENDANCE]}))
        self.assertEqual(self.chosen()['APP-CRM'], [ATTENDANCE])
        self.set_lines(self.specs(crm={'quantity': 6, 'options': []}))
        self.set_lines(self.specs(crm={'quantity': 7}))
        self.assertEqual(self.chosen()['APP-CRM'], [])

    def test_an_added_line_takes_its_options_and_a_removed_one_forgets_them(self):
        self.allow()
        self.set_lines(self.specs(desk={'options': [PAYROLL]}))
        self.set_lines(self.specs()[:1])
        self.set_lines(self.specs())
        self.assertIs(self.chosen()['APP-HELPDESK'], False)
        self.assertIn('options whole application', self.line_notes()[-1].detail)
        self.set_lines(self.specs()[:1])
        self.set_lines(self.specs(desk={'options': [PAYROLL, ATTENDANCE]}))
        self.assertEqual(self.chosen()['APP-HELPDESK'], [ATTENDANCE, PAYROLL])
        self.assertIn(f'options {ATTENDANCE}, {PAYROLL}', self.line_notes()[-1].detail)

    def test_a_change_of_the_options_is_one_log_row_with_the_reason(self):
        self.allow()
        self.set_lines(self.specs(crm={'options': [PAYROLL, ATTENDANCE]}), 'they hire')
        self.set_lines(self.specs(crm={'options': []}), 'they stopped')
        self.assertEqual([(row.detail, row.reason, row.trigger, row.user_id, row.revision_after) for row in self.line_notes()], [
            (f'APP-CRM: options whole application -> {ATTENDANCE}, {PAYROLL}', 'they hire', 'seller', self.manager, 2),
            (f'APP-CRM: options {ATTENDANCE}, {PAYROLL} -> base only', 'they stopped', 'seller', self.manager, 3),
        ])

    def test_a_change_of_the_options_needs_a_reason(self):
        self.allow()
        self.refused(lambda: self.set_lines(self.specs(crm={'options': [PAYROLL]}), ' '), 422, 'invalid', field='reason')

    def test_the_hook_sees_only_a_list_that_changes_to_one_with_keys(self):
        calls = self.allow()
        self.set_lines(self.specs(crm={'options': [PAYROLL]}))
        self.assertEqual(calls, [('APP-CRM', [PAYROLL])])
        self.set_lines(self.specs(crm={'quantity': 6, 'options': [PAYROLL]}, desk={'options': []}))
        self.set_lines(self.specs(crm={'quantity': 7}))
        self.set_lines(self.specs(crm={'quantity': 7, 'options': []}))
        self.assertEqual(len(calls), 1)

    def test_modules_are_refused_without_an_extension_and_nothing_is_saved(self):
        self.refuse_modules()
        before = self.state()
        specs = self.specs(crm={'quantity': 9}, desk={'options': [PAYROLL]})
        update = self.refused(lambda: self.set_lines(specs), 422, 'invalid', field='lines')
        self.assertEqual((self.state(), self.crm_line.quantity), (before, 5))
        party = self.new_party()
        create = self.refused(lambda: self.make(party=party, lines=specs), 422, 'invalid', field='lines')
        # The refusal of this addon names no reason; the one of an extension does.
        self.assertEqual((update.details, create.details), (None, None))
        self.assertFalse(self.env['liwan.subscription'].search([('partner_id', '=', party.id)]))
        self.set_lines(self.specs(crm={'options': []}, desk={'options': None}))
        self.assertEqual(self.chosen(), {'APP-CRM': [], 'APP-HELPDESK': False})

    # ---- the first invoice and the states ----

    def test_an_open_first_invoice_stops_every_change_but_one_of_the_options_alone(self):
        self.allow()
        self.today = self.subscription.founding_ends_on
        charge = self.bill(self.subscription)
        self.assertEqual(self.subscription.status, 'founding')
        before, billed = self.state(), charge.line_ids.mapped(lambda line: (line.quantity, line.unit_price))
        chosen = {'options': [PAYROLL]}
        extra = self.product('Subscriptions extra', 'APP-EXTRA', 10.0)
        for name, specs in {
            'nothing': self.specs(),
            'the same options': self.specs(crm={'options': None}),
            'a quantity': self.specs(crm={**chosen, 'quantity': 6}),
            'a quantity of another line': self.specs(crm=chosen, desk={'quantity': 6}),
            'a free day': self.specs(crm={**chosen, 'free_until': self.day(9)}),
            'a price': self.specs(crm={**chosen, 'unit_price': 90.0}),
            'a line removed': self.specs(crm=chosen)[:1],
            'a line added': [*self.specs(crm=chosen), {'product_id': extra.id, 'quantity': 1}],
        }.items():
            with self.subTest(name):
                self.refused(lambda specs=specs: self.set_lines(specs), 409, 'conflict', reason='charge_invoiced')
        self.assertEqual(self.state(), before)
        self.set_lines(self.specs(crm=chosen))
        self.assertEqual(self.chosen(), {'APP-CRM': [PAYROLL], 'APP-HELPDESK': False})
        self.assertEqual(self.subscription.revision, before[0] + 1)
        self.assertEqual(self.subscription.charge_ids, charge)
        self.assertEqual(charge.line_ids.mapped(lambda line: (line.quantity, line.unit_price)), billed)
        self.assertEqual(self.subscription._liwan_report_invoice_paid(charge.invoice_id), 'applied')

    def test_an_active_subscription_changes_its_options_and_is_billed_the_same(self):
        self.allow()
        subscription = self.active()
        self.today = subscription.renewal_date
        before = subscription._liwan_due_charge(self.today)
        self.set_lines(self.specs(crm={'options': [PAYROLL]}), subscription=subscription)
        self.assertEqual(self.chosen(subscription)['APP-CRM'], [PAYROLL])
        self.assertEqual(subscription._liwan_due_charge(self.today), before)

    def test_a_suspended_or_ended_subscription_keeps_its_options(self):
        self.allow()
        specs = self.specs(crm={'options': [PAYROLL]})
        self.today = self.subscription.founding_ends_on
        self.subscription._liwan_settle_timers()
        self.today = self.subscription.grace_ends_on + timedelta(days=1)
        self.subscription._liwan_settle_timers()
        self.assertEqual(self.subscription.status, 'suspended')
        self.refused(lambda: self.set_lines(specs), 409, 'conflict', reason='not_editable')
        self.subscription._liwan_end('over')
        self.refused(lambda: self.set_lines(specs), 409, 'conflict', reason='not_editable')
        self.assertIs(self.chosen()['APP-CRM'], False)

    # ---- the revision ----

    def test_a_change_of_the_options_is_one_revision_with_its_event(self):
        self.allow()
        before = self.subscription.revision
        self.set_lines(self.specs(crm={'options': [PAYROLL, ATTENDANCE]}))
        self.assertEqual(self.subscription.revision, before + 1)
        event = self.events(self.subscription)[-1]
        self.assertEqual((event['type'], event['data']['revision']), ('subscription.updated', before + 1))
        self.assertEqual(event['data'], dump_snapshot(self.subscription))
        self.assertEqual(event['data']['lines'][0]['options'], [ATTENDANCE, PAYROLL])
        expected = self.fixture('subscription.updated')['data']
        # The fixture's lines have no choice of modules; everything else of the line is as there.
        chosen_line = {**expected['lines'][0], 'options': [PAYROLL]}
        self.assertEqual(shape_problems(event['data']['lines'][:1], [chosen_line]), [])
        self.assertEqual(shape_problems(event['data']['lines'][1:], expected['lines']), [])

    def test_the_same_options_in_another_order_change_nothing(self):
        self.allow()
        self.set_lines(self.specs(crm={'options': [PAYROLL, ATTENDANCE]}))
        before = self.state()
        self.set_lines(self.specs(crm={'options': [PAYROLL, ATTENDANCE]}))
        self.set_lines(self.specs(crm={'options': [ATTENDANCE, PAYROLL]}))
        self.assertEqual(self.state(), before)

    def test_one_edit_of_several_lines_is_one_revision_and_one_whole_event(self):
        self.allow()
        revision, sent = self.subscription.revision, len(self.events(self.subscription))
        self.set_lines(self.specs(crm={'quantity': 8, 'options': [PAYROLL]}, desk={'options': [ATTENDANCE]}))
        self.assertEqual(self.subscription.revision, revision + 1)
        new = self.events(self.subscription)[sent:]
        self.assertEqual([item['data']['revision'] for item in new], [revision + 1])
        self.assertEqual([(line['quantity'], line['options']) for line in new[0]['data']['lines']], [(8, [PAYROLL]), (5, [ATTENDANCE])])
        self.assertEqual(self.line_notes().mapped('detail'), [
            'APP-CRM: quantity 5 -> 8', f'APP-CRM: options whole application -> {PAYROLL}',
            f'APP-HELPDESK: options whole application -> {ATTENDANCE}',
        ])

    # ---- the routes ----

    def test_the_routes_set_and_keep_the_options_and_refuse_to_clear_them(self):
        self.allow()
        url = f'{SUBSCRIPTIONS}/{self.subscription.id}/lines'

        def put(expect=200, **crm):
            lines = [{'product_id': self.crm.id, 'quantity': 5, **crm}, {'product_id': self.desk.id, 'quantity': 5}]
            body = self.call(self.manager, 'PUT', url, {**self.lines_review(self.subscription), 'reason': 'modules', 'lines': lines}, expect=expect)
            return line_options(body) if expect == 200 else body

        before = self.state()
        self.assertEqual(put(options=None), {'APP-CRM': ABSENT, 'APP-HELPDESK': ABSENT})
        self.subscription.invalidate_recordset()
        self.assertEqual(self.state(), before, 'no choice on a line without one changes nothing')
        for written, kept in (([PAYROLL, ATTENDANCE], [ATTENDANCE, PAYROLL]), ([], [])):
            with self.subTest(kept=kept):
                served = {'APP-CRM': kept, 'APP-HELPDESK': ABSENT}
                self.assertEqual(put(options=written), served)
                self.assertEqual(put(), served)
                self.env.invalidate_all()
                before = self.state()
                refusal = put(expect=422, quantity=9, options=None)
                self.assertEqual((refusal['code'], refusal['field'], refusal['details']), ('invalid', 'lines', {'reason': 'module_choice_kept'}))
                self.env.invalidate_all()
                self.assertEqual((self.state(), self.stored(self.crm_line), self.crm_line.quantity), (before, kept, 5))
        created = self.call(self.manager, 'POST', SUBSCRIPTIONS, {
            'customer_id': self.new_party().id, 'admin_name': 'Sara', 'admin_login': 'sara@rowad.example.sa',
            'lines': [{'product_id': self.crm.id, 'quantity': 1, 'options': [PAYROLL]}, {'product_id': self.desk.id, 'quantity': 1, 'options': None}],
        })
        self.assertEqual(line_options(created), {'APP-CRM': [PAYROLL], 'APP-HELPDESK': ABSENT})
