# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, tagged

from odoo.addons.liwan_platform import free_mail


@tagged('post_install', '-at_install', 'liwan')
class TestFreeMail(TransactionCase):

    def test_matching_is_on_the_registrable_domain(self):
        self.assertEqual(free_mail.company_domain('a@mail.Acme.co.uk'), 'acme.co.uk')
        self.assertEqual(free_mail.company_domain('a@acme.com.sa'), 'acme.com.sa')
        self.assertIsNone(free_mail.company_domain('a@com.sa'))
        self.assertIsNone(free_mail.company_domain('a@team.github.io'))
        for address in ('a@gmail.com', 'a@Yahoo.com.br', 'a@x.hotmail.co.uk', 'a@icloud.com', 'a@yandex.ru'):
            self.assertFalse(free_mail.is_business_email(address), address)
        for address in ('a@acme.com', 'a@fake-gmail.com', 'a@gmail.com.acme.com', 'a@acme.com.sa'):
            self.assertTrue(free_mail.is_business_email(address), address)
        self.assertTrue({'gmail.com', 'outlook.sa', 'proton.me', 'zohomail.sa'} <= free_mail.FREE_MAIL_DOMAINS)
        self.assertEqual(len(free_mail.FREE_MAIL_DOMAINS), 76)
