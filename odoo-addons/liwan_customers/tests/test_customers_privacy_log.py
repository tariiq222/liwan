# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The log of a privacy request: when it was received, by when it is to be answered and what an erase kept."""
import datetime
import importlib.util
from pathlib import Path

from freezegun import freeze_time

from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.tools.sql import table_exists

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_customers.models.privacy_request import REPLY_DAYS
from odoo.addons.liwan_customers.tests.test_customers_privacy import ADMIN
from odoo.addons.liwan_customers.tests.test_customers_privacy_sealed import (
    KEPT_MODEL,
    REASON,
    SEALED_KEY,
    PrivacyRequestCase,
)

MIGRATION = Path(__file__).parent.parent / 'migrations' / '19.0.1.6.0' / 'pre-migrate.py'


def load_migration():
    spec = importlib.util.spec_from_file_location('liwan_customers_pre_migrate_19_0_1_6_0', MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@tagged('post_install', '-at_install', 'liwan')
class TestCustomersPrivacyLog(PrivacyRequestCase):

    def setUp(self):
        super().setUp()
        self.seal(KEPT_MODEL)
        self.holder, self.other = self.make_customers()
        self.today = self.env['liwan.entitlement.service']._liwan_company_today(self.root_company)

    def logged_erase(self, customer, **received):
        """Preview and erase ``customer`` as the administrator; the log row."""
        token = self.service._liwan_erase_preview(customer.id)['token']
        request, _counts = self.service._liwan_erase(customer.id, token, customer.name, REASON, **received)
        return request

    def test_the_receipt_date_is_logged_and_the_reply_is_due_thirty_days_later(self):
        received_on = self.today - datetime.timedelta(days=12)
        request = self.logged_erase(self.holder, received_on=received_on)
        self.assertEqual(request.received_on, received_on)
        self.assertEqual(REPLY_DAYS, 30)
        self.assertEqual(request.reply_due, received_on + datetime.timedelta(days=30))

    def test_the_receipt_date_is_today_when_it_is_not_given(self):
        self.assertEqual(self.logged_erase(self.holder).received_on, self.today)
        self.assertEqual(self.logged_erase(self.other, received_on=self.today).received_on, self.today)

    def test_today_is_the_day_of_the_tenant_whatever_the_administrators_timezone(self):
        self.root_company.partner_id.tz = 'Asia/Riyadh'
        day = datetime.date(2026, 11, 14)
        # 01:30 on the 14th in Riyadh; still the 13th in UTC and in Honolulu.
        with freeze_time('2026-11-13 22:30:00'):
            for customer, zone in ((self.holder, False), (self.other, 'Pacific/Honolulu')):
                with self.subTest(zone=zone):
                    self.root_admin.tz = zone
                    _content, filename, exported = self.service._liwan_export(customer.id, REASON)
                    self.assertEqual((filename, exported.received_on), (f'customer-{customer.id}-2026-11-14.xlsx', day))
                    with self.assertRaises(LiwanAccessRule) as refused, self.env.cr.savepoint():
                        self.logged_erase(customer, received_on=day + datetime.timedelta(days=1))
                    self.assertEqual(refused.exception.field, 'received_on')
                    self.assertEqual(self.logged_erase(customer).received_on, day)

    def test_a_request_about_a_customer_of_one_branch_follows_the_day_of_that_branch(self):
        self.root_company.partner_id.tz = 'Asia/Riyadh'
        self.branch_a.partner_id.tz = 'Pacific/Honolulu'
        customer = self.env['res.partner'].create({
            'name': 'Branch customer', 'liwan_party': True, 'company_id': self.branch_a.id,
        })
        with freeze_time('2026-11-13 22:30:00'):
            _content, _filename, request = self.service.with_user(self.a_admin)._liwan_export(customer.id, REASON)
        self.assertEqual((request.company_id, request.received_on), (self.branch_a, datetime.date(2026, 11, 13)))

    def test_a_future_receipt_date_is_refused_and_nothing_is_erased(self):
        with self.assertRaises(LiwanAccessRule) as refused, self.env.cr.savepoint():
            self.logged_erase(self.holder, received_on=self.today + datetime.timedelta(days=1))
        self.assertEqual((refused.exception.status, refused.exception.code, refused.exception.field), (422, 'invalid', 'received_on'))
        self.env.invalidate_all()
        self.assertEqual((self.holder.name, self.holder.active), ('First Customer', True))
        self.assertFalse(self.log(self.holder))

    def test_an_erase_logs_the_kinds_it_kept_and_the_fixed_key_last(self):
        self.stub_retained('posted_invoices')
        self.stub_retained('posted_payments', count=0)
        items = {item['key']: item['action'] for item in self.service._liwan_erase_preview(self.other.id)['items']}
        self.assertEqual((items['posted_invoices'], items['posted_payments']), ('retain', 'retain'))
        # Neither customer has a record of any other retained kind, and a kind with none is not logged as kept.
        self.assertEqual(self.logged_erase(self.holder).retained, ['posted_invoices', SEALED_KEY])
        self.assertEqual(self.logged_erase(self.other).retained, ['posted_invoices', SEALED_KEY])

    def test_an_erase_without_a_sealed_model_logs_the_kinds_it_kept_only(self):
        self.seal()
        self.stub_retained('posted_invoices')
        self.assertEqual(self.logged_erase(self.other).retained, ['posted_invoices'])

    def test_an_export_is_received_today_and_retains_nothing(self):
        self.stub_retained('posted_invoices')
        self.sign_in(ADMIN)
        self.workbook(self.holder)
        request = self.log(self.holder)
        self.assertEqual((request.kind, request.received_on, request.reply_due),
                         ('export', self.today, self.today + datetime.timedelta(days=REPLY_DAYS)))
        self.assertFalse(request.retained)

    def test_no_user_edits_or_deletes_a_row(self):
        request = self.logged_erase(self.holder)
        for user in (self.a_admin, self.root_admin, self.roamer):
            for values in ({'received_on': self.today - datetime.timedelta(days=5)}, {'retained': []}):
                with self.subTest(user=user.login, values=values), self.assertRaises(AccessError):
                    request.with_user(user).write(values)
            with self.subTest(user=user.login), self.assertRaises(AccessError):
                request.with_user(user).unlink()
        self.assertEqual((request.received_on, request.retained[-1]), (self.today, SEALED_KEY))

    def test_the_migration_fills_the_receipt_date_of_older_rows_from_the_day_they_were_logged(self):
        older = self.logged_erase(self.holder)
        received_on = self.today - datetime.timedelta(days=3)
        current = self.logged_erase(self.other, received_on=received_on)
        self.env.flush_all()
        cr = self.env.cr
        # A database from before the field: no column, and rows logged on an earlier day.
        cr.execute('ALTER TABLE liwan_customers_privacy_request DROP COLUMN received_on')
        cr.execute("UPDATE liwan_customers_privacy_request SET create_date = '2026-11-02 10:00:00' WHERE id = %s", [older.id])
        module = load_migration()
        module.migrate(cr, '19.0.1.5.0')
        cr.execute('UPDATE liwan_customers_privacy_request SET received_on = %s WHERE id = %s', [received_on, current.id])
        # A second run leaves a filled row alone.
        module.migrate(cr, '19.0.1.5.0')
        self.env.invalidate_all()
        self.assertEqual(older.received_on, datetime.date(2026, 11, 2))
        self.assertEqual(current.received_on, received_on)
        cr.execute('SELECT count(*) FROM liwan_customers_privacy_request WHERE received_on IS NULL')
        self.assertEqual(cr.fetchone()[0], 0)

    def test_the_migration_does_nothing_where_the_log_does_not_exist_yet(self):
        self.env.flush_all()
        cr = self.env.cr
        cr.execute('ALTER TABLE liwan_customers_privacy_request RENAME TO liwan_customers_privacy_request_aside')
        load_migration().migrate(cr, '19.0.1.5.0')
        self.assertFalse(table_exists(cr, 'liwan_customers_privacy_request'))
        cr.execute('ALTER TABLE liwan_customers_privacy_request_aside RENAME TO liwan_customers_privacy_request')
