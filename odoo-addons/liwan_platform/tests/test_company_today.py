# Part of Odoo. See LICENSE file for full copyright and licensing details.
import datetime

from freezegun import freeze_time

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'liwan')
class TestCompanyToday(TransactionCase):

    def test_the_day_follows_the_company_and_never_the_user(self):
        company = self.env['res.company'].create({'name': 'Company day'})
        for company_zone, day in (('Asia/Riyadh', 14), (False, 14), ('Pacific/Honolulu', 13)):
            company.partner_id.tz = company_zone
            for user_zone in (False, 'UTC', 'Pacific/Kiritimati'):
                self.env.user.tz = user_zone
                service = self.env['liwan.entitlement.service'].with_context(tz=user_zone)
                with self.subTest(company=company_zone, user=user_zone), freeze_time('2026-11-13 22:30:00'):
                    self.assertEqual(service._liwan_company_today(company), datetime.date(2026, 11, day))
