# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestSupportDecider(TransactionCase):
    """The one guard every approval decision starts with: vendor support is not one of the customer's own people."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.support = new_test_user(cls.env, login='decider_support', groups='liwan_core.group_vendor_support')
        cls.person = new_test_user(cls.env, login='decider_person', groups='base.group_user')

    def test_support_is_refused_with_the_structured_code_even_in_sudo(self):
        service = self.env['liwan.access.service'].with_user(self.support)
        for guard in (service, service.sudo()):
            self.assertFalse(guard._liwan_may_decide())
            with self.assertRaises(LiwanAccessRule) as caught:
                guard._liwan_require_decider()
            self.assertEqual((caught.exception.code, caught.exception.status), ('support_cannot_decide', 403))
            self.assertNotEqual(caught.exception.message, caught.exception.code)

    def test_a_person_of_the_customer_and_the_system_itself_pass(self):
        for service in (self.env['liwan.access.service'].with_user(self.person), self.env['liwan.access.service']):
            self.assertTrue(service._liwan_may_decide())
            service._liwan_require_decider()

    def test_the_support_accounts_are_found_archived_ones_included(self):
        archived = new_test_user(self.env, login='decider_archived', groups='liwan_core.group_vendor_support')
        archived.active = False
        found = self.env['liwan.access.service']._liwan_vendor_support_users()
        self.assertLessEqual(self.support | archived, found)
        self.assertNotIn(self.person, found)
