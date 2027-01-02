# Part of Odoo. See LICENSE file for full copyright and licensing details.
from psycopg2 import IntegrityError

from odoo import Command
from odoo.tests import new_test_user, tagged
from odoo.tools import mute_logger

from .common import LiwanSubscriptionsCase
from odoo.addons.liwan_subscriptions.models.subscription import SNAPSHOT_FIELDS


@tagged('post_install', '-at_install', 'liwan')
class TestSubscriptionCreate(LiwanSubscriptionsCase):

    def test_a_new_subscription_is_founding_with_its_lines_and_one_log_row(self):
        subscription = self.make()
        self.assertEqual(
            (subscription.status, subscription.revision, subscription.delivery_state, subscription.paid_until),
            ('founding', 1, 'pending', False),
        )
        self.assertEqual(subscription.reference, f'SUB-{subscription.id:05d}')
        self.assertEqual(sorted(subscription.line_ids.mapped('quantity')), [5, 5])
        self.assertEqual(self.log_kinds(subscription), ['created'])
        self.assertEqual(subscription.currency_id, self.company.currency_id)
        self.assertEqual((subscription.covered_until, subscription.renewal_date), (False, subscription.founding_ends_on))

    def test_the_line_price_defaults_to_the_product_price(self):
        subscription = self.make(lines=[{'product_id': self.crm.id, 'quantity': 2}])
        self.assertEqual(subscription.line_ids.unit_price, 100.0)

    def test_the_founding_days_and_the_cycle_default_from_the_settings(self):
        values = {'customer_id': self.new_party().id, 'lines': self.default_lines(), 'admin_name': 'A', 'admin_login': 'a@x.sa'}
        subscription = self.env['liwan.subscription'].with_user(self.manager)._liwan_create_subscription(values)
        self.assertEqual(subscription.founding_ends_on, self.day(self.settings.default_founding_days))
        self.assertEqual(subscription.cycle, self.settings.default_cycle)

    def test_a_contact_is_not_a_customer_of_a_subscription(self):
        company = self.new_party()
        contact = self.env['liwan.customers.service']._liwan_create({'name': 'Contact', 'parent_id': company.id})
        self.refused(lambda: self.make(party=contact), 422, 'invalid', reason='customer_not_commercial', field='customer_id')

    def test_a_product_without_a_code_is_refused(self):
        bare = self.env['product.template'].create({'name': 'No code', 'type': 'service', 'liwan_product': True})
        self.refused(
            lambda: self.make(lines=[{'product_id': bare.id, 'quantity': 1}]), 422, 'invalid',
            reason='product_code_missing', field='lines',
        )

    def test_a_line_needs_a_product_once(self):
        two = [{'product_id': self.crm.id, 'quantity': 1}, {'product_id': self.crm.id, 'quantity': 2}]
        self.refused(lambda: self.make(lines=two), 422, 'invalid', field='lines')
        self.refused(lambda: self.make(lines=[]), 422, 'invalid', field='lines')

    def test_the_first_billing_day_is_not_before_today(self):
        self.refused(lambda: self.make(founding_in=-1), 422, 'invalid', field='founding_ends_on')
        self.assertEqual(self.make(founding_in=0).founding_ends_on, self.today)

    def test_one_live_subscription_per_customer_follows_the_setting(self):
        party = self.new_party()
        first = self.make(party=party)
        self.refused(lambda: self.make(party=party), 409, 'conflict', reason='customer_has_live_subscription')
        first._liwan_end('test')
        self.make(party=party)
        self.settings.one_live_per_customer = False
        self.make(party=party)

    def test_an_external_reference_is_unique_among_live_subscriptions(self):
        first = self.make(external_ref='SUB-X')
        self.refused(lambda: self.make(external_ref='SUB-X'), 409, 'conflict', reason='external_ref_taken')
        first._liwan_end('done')
        self.make(external_ref='SUB-X')

    def test_the_administrator_is_checked(self):
        self.refused(lambda: self.make(admin_login='two words'), 422, 'invalid', field='admin_login')
        self.refused(lambda: self.make(admin_login='not@@mail'), 422, 'invalid', field='admin_login')
        self.refused(lambda: self.make(admin_name='  '), 422, 'invalid', field='admin_name')

    def test_the_seller_defaults_to_the_customers_responsible_employee_when_eligible(self):
        eligible = self.new_party()
        eligible.write({'user_id': self.reader.id})
        self.assertEqual(self.make(party=eligible).user_id, self.reader)

        ineligible = self.new_party()
        ineligible.write({'user_id': self.outsider.id})
        self.assertEqual(self.make(party=ineligible).user_id, self.manager)

        other_company = self.env['res.company'].create({'name': 'Other seller default company'})
        foreign = new_test_user(
            self.env, login='subscriptions_default_foreign', name='Foreign default seller', groups='liwan_core.group_employee',
            company_id=other_company.id, company_ids=[Command.set([other_company.id])],
        )
        foreign_party = self.new_party()
        foreign_party.write({'user_id': foreign.id})
        self.assertEqual(self.make(party=foreign_party).user_id, self.manager)

        unassigned = self.new_party()
        self.assertFalse(unassigned.user_id)
        self.assertEqual(self.make(party=unassigned).user_id, self.manager)

        override = self.new_party()
        override.write({'user_id': self.reader.id})
        self.refused(lambda: self.make(party=override, user_id=self.outsider.id), 422, 'invalid', field='user_id')
        self.assertEqual(self.make(party=override, user_id=self.manage_only.id).user_id, self.manage_only)


@tagged('post_install', '-at_install', 'liwan')
class TestSubscriptionGuards(LiwanSubscriptionsCase):

    def test_a_protected_field_is_written_by_the_actions_only(self):
        subscription = self.make()
        for vals in ({'status': 'active'}, {'paid_until': self.day()}, {'founding_ends_on': self.day(30)}, {'renewal_stopped': True},
                     {'grace_ends_on': self.day()}, {'partner_id': self.new_party().id}):
            self.refused(lambda vals=vals: subscription.write(vals), 403, 'forbidden')

    def test_the_revision_is_never_written(self):
        subscription = self.make()
        self.refused(lambda: subscription.write({'revision': 9}), 403, 'forbidden')
        with self.assertRaises(IntegrityError), mute_logger('odoo.sql_db'), self.env.cr.savepoint():
            self.env.cr.execute('UPDATE liwan_subscription SET revision = 0 WHERE id = %s', (subscription.id,))

    def test_a_subscription_is_never_deleted_or_copied(self):
        subscription = self.make()
        self.refused(subscription.unlink, 403, 'forbidden')
        self.refused(subscription.copy, 403, 'forbidden')

    def test_child_rows_are_written_by_the_actions_only(self):
        subscription = self.make()
        line = subscription.line_ids[:1]
        self.refused(lambda: line.write({'quantity': 9}), 403, 'forbidden')
        self.refused(line.unlink, 403, 'forbidden')
        self.refused(lambda: self.env['liwan.subscription.line'].create({
            'subscription_id': subscription.id, 'product_id': self.crm.product_variant_id.id, 'quantity': 1,
        }), 403, 'forbidden')
        self.refused(lambda: self.env['liwan.subscription.charge'].create({
            'subscription_id': subscription.id, 'sequence': 0, 'period_start': self.day(), 'period_end': self.day(30),
            'due_on': self.day(),
        }), 403, 'forbidden')

    def test_the_log_is_append_only_even_for_the_superuser(self):
        subscription = self.make()
        row = subscription.log_ids[:1]
        self.assertTrue(self.env.su)
        self.refused(lambda: row.write({'reason': 'x'}), 403, 'forbidden')
        self.refused(row.unlink, 403, 'forbidden')
        self.refused(lambda: self.env['liwan.subscription.log'].create({
            'subscription_id': subscription.id, 'kind': 'status', 'trigger': 'seller',
        }), 403, 'forbidden')

    def test_an_ended_subscription_changes_nothing(self):
        subscription = self.make()
        subscription._liwan_end('finished')
        self.refused(lambda: subscription.write({'admin_name': 'Late'}), 409, 'conflict', reason='ended')
        self.refused(lambda: subscription._liwan_edit({'admin_name': 'Late'}, 'x'), 409, 'conflict', reason='ended')

    def test_the_status_check_constraints(self):
        subscription = self.make()
        for sql in (
            "UPDATE liwan_subscription SET suspension_ends_on = '2027-02-01' WHERE id = %s",
            "UPDATE liwan_subscription SET ended_on = '2027-02-01' WHERE id = %s",
            "UPDATE liwan_subscription SET grace_ends_on = '2027-02-01', status = 'ended', ended_on = '2027-02-01' WHERE id = %s",
            "UPDATE liwan_subscription SET status = 'active' WHERE id = %s",
            "UPDATE liwan_subscription SET paid_until = '2027-02-01' WHERE id = %s",
        ):
            with self.assertRaises(IntegrityError), mute_logger('odoo.sql_db'), self.env.cr.savepoint():
                self.env.cr.execute(sql, (subscription.id,))


@tagged('post_install', '-at_install', 'liwan')
class TestSubscriptionRevision(LiwanSubscriptionsCase):

    def revision(self, subscription):
        subscription.invalidate_recordset(['revision'])
        return subscription.revision

    def test_a_snapshot_field_change_bumps_once(self):
        subscription = self.make()
        subscription.write({'admin_name': 'Mona'})
        self.assertEqual(self.revision(subscription), 2)
        subscription.write({'admin_login': 'mona@rowad.example.sa', 'external_ref': 'EXT-1'})
        self.assertEqual(self.revision(subscription), 3)

    def test_a_write_that_changes_nothing_does_not_bump(self):
        subscription = self.make()
        subscription.write({'admin_name': subscription.admin_name})
        self.assertEqual(self.revision(subscription), 1)

    def test_what_the_snapshot_does_not_carry_does_not_bump(self):
        subscription = self.make()
        subscription.write({'workspace_url': 'https://ws.example.sa', 'delivery_reason': 'queued', 'user_id': self.reader.id})
        self.assertEqual(self.revision(subscription), 1)

    def test_a_multi_record_write_bumps_only_the_records_that_changed(self):
        first, second = self.make(), self.make()
        second.write({'admin_name': 'Same'})
        before = self.revision(second)
        (first | second).write({'admin_name': 'Same'})
        self.assertEqual((self.revision(first), self.revision(second)), (2, before))

    def test_the_lines_bump_for_quantity_free_day_and_membership_but_not_for_the_price(self):
        subscription = self.make()
        specs = self.default_lines()
        specs[0]['unit_price'] = 120.0
        subscription._liwan_set_lines(specs, 'new price', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines())
        self.assertEqual(self.revision(subscription), 1)
        specs[0]['quantity'] = 6
        subscription._liwan_set_lines(specs, 'more seats', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines())
        self.assertEqual(self.revision(subscription), 2)
        specs[1]['free_until'] = self.day(20)
        subscription._liwan_set_lines(specs, 'free days', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines())
        self.assertEqual(self.revision(subscription), 3)
        subscription._liwan_set_lines(specs[:1], 'drop one', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines())
        self.assertEqual(self.revision(subscription), 4)
        subscription._liwan_set_lines([*specs[:1], {'product_id': self.desk.id, 'quantity': 1}], 'add one', expected_revision=subscription.revision, expected_lines=subscription._liwan_reviewed_lines())
        self.assertEqual(self.revision(subscription), 5)

    def test_a_snapshot_field_of_the_customer_bumps_every_live_subscription_of_it(self):
        party = self.new_party()
        subscription = self.make(party=party)
        other = self.make()
        ended = self.make()
        ended._liwan_end('x')
        ended_revision = self.revision(ended)
        party.write({'phone': '+966500000001'})
        self.assertEqual((self.revision(subscription), self.revision(other)), (2, 1))
        party.write({'ref': 'CUST-9'})
        self.assertEqual(self.revision(subscription), 3)
        self.assertEqual(self.revision(ended), ended_revision)

    def test_a_field_the_snapshot_does_not_carry_leaves_the_revision(self):
        party = self.new_party()
        subscription = self.make(party=party)
        party.write({'function': 'Buyer'})
        self.assertEqual(self.revision(subscription), 1)

    def test_a_product_code_change_bumps_and_clearing_it_is_refused(self):
        subscription = self.make()
        other = self.make()
        self.crm.product_variant_id.write({'default_code': 'APP-CRM-2'})
        self.assertEqual((self.revision(subscription), self.revision(other)), (2, 2))
        self.crm.write({'default_code': 'APP-CRM'})
        self.assertEqual(self.revision(subscription), 3)
        self.refused(lambda: self.crm.write({'default_code': False}), 422, 'invalid', reason='product_code_in_use')
        unused = self.product('Unused', 'APP-UNUSED', 1.0)
        unused.write({'default_code': False})

    def test_every_snapshot_field_is_a_stored_field_of_the_model(self):
        for name in SNAPSHOT_FIELDS:
            self.assertTrue(self.env['liwan.subscription']._fields[name].store, name)

    def test_a_revision_never_goes_backwards_across_a_lifecycle(self):
        subscription = self.make()
        seen = [self.revision(subscription)]
        subscription.write({'admin_name': 'One'})
        seen.append(self.revision(subscription))
        self.today = subscription.founding_ends_on
        self.pay(subscription)
        seen.append(self.revision(subscription))
        subscription._liwan_end('over')
        seen.append(self.revision(subscription))
        self.assertEqual(seen, sorted(set(seen)))
        self.assertEqual(seen[0], 1)
