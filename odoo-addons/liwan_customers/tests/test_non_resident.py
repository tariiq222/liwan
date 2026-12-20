# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The non-resident fact of a commercial party: written by the service only, on the commercial root only."""
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

WRITER_GROUPS = 'base.group_user,liwan_customers.group_customers_party_writer'


@tagged('post_install', '-at_install', 'liwan')
class TestNonResident(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.company.country_id = cls.env.ref('base.sa')
        cls.service = cls.env['liwan.customers.service']
        cls.writer = new_test_user(cls.env, login='non_resident_writer', groups=WRITER_GROUPS)
        cls.vendor = cls.service._liwan_create({'name': 'Foreign consultant', 'is_company': True})
        cls.contact = cls.service._liwan_create({'name': 'Its accountant', 'parent_id': cls.vendor.id})

    def test_a_new_party_is_not_declared_non_resident(self):
        self.assertFalse(self.vendor.liwan_non_resident)

    def test_the_service_sets_and_clears_the_flag_on_the_commercial_party(self):
        service = self.service.with_user(self.writer)
        service._liwan_set_non_resident(self.vendor.with_user(self.writer), True)
        self.assertTrue(self.vendor.liwan_non_resident)
        self.assertTrue(self.contact.commercial_partner_id.liwan_non_resident)
        service._liwan_set_non_resident(self.vendor.with_user(self.writer), False)
        self.assertFalse(self.vendor.liwan_non_resident)

    def test_a_contact_or_a_non_bool_is_refused(self):
        for party, value, in ((self.contact, True), (self.vendor, 1), (self.vendor, None), (self.vendor, 'yes')):
            with self.subTest(party=party.name, value=value), self.assertRaises(LiwanAccessRule) as caught:
                self.service._liwan_set_non_resident(party, value)
            self.assertEqual((caught.exception.code, caught.exception.field), ('invalid', 'non_resident'))
        self.assertFalse(self.vendor.liwan_non_resident)

    def test_an_archived_party_or_a_plain_partner_is_refused(self):
        plain = self.env['res.partner'].create({'name': 'Not a party'})
        archived = self.service._liwan_create({'name': 'Archived vendor', 'is_company': True})
        self.service._liwan_archive(archived)
        for partner in (plain, archived):
            with self.subTest(partner=partner.name), self.assertRaises(LiwanAccessRule):
                self.service._liwan_set_non_resident(partner, True)

    def test_the_flag_is_written_around_the_service_by_nobody(self):
        with self.assertRaisesRegex(AccessError, 'use_liwan_customers_service'):
            self.vendor.with_user(self.writer).write({'liwan_non_resident': True})
        self.assertFalse(self.vendor.liwan_non_resident)

    def test_the_subject_export_carries_the_flag_and_the_erase_clears_it(self):
        self.service._liwan_set_non_resident(self.vendor, True)
        hooks = self.env['liwan.customers.privacy.hooks']
        sheet = hooks._liwan_subject_export(self.vendor)[0]
        column = sheet['header'].index('non_resident')
        self.assertIs(sheet['rows'][0][column], True)
        hooks._liwan_subject_erase(self.vendor)
        self.assertFalse(self.vendor.liwan_non_resident)
