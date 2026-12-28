# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule


@tagged('post_install', '-at_install', 'liwan', 'liwan_access', 'liwan_buy_customers')
class TestBuyCustomers(TransactionCase):
    """A buy link resolves Liwan customers, including shared parties with no stock sales rank."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.ref('liwan_platform.tenant_profile')._liwan_initialize_legacy_policy(
            cls.env['liwan.feature.registry']._liwan_installed_module_ids(),
        )
        cls.company = cls.env.company
        cls.foreign = cls.env['res.company'].create({'name': 'Buy customers foreign'})
        cls.service = cls.env['liwan.payments.service']
        cls.shared = cls.env['res.partner'].create({
            'name': 'Buy shared', 'liwan_party': True, 'email': 'buyer@example.test',
        })
        cls.scoped = cls.env['res.partner'].create({
            'name': 'Buy scoped', 'liwan_party': True, 'company_id': cls.company.id, 'email': 'scoped@example.test',
        })
        cls.other = cls.env['res.partner'].create({
            'name': 'Buy foreign', 'liwan_party': True, 'company_id': cls.foreign.id, 'email': 'foreign@example.test',
        })
        cls.company_customer = cls.env['res.partner'].create({
            'name': 'Buy company customer', 'is_company': True, 'liwan_party': True,
        })
        cls.contact = cls.env['res.partner'].create({
            'name': 'Buy contact', 'liwan_party': True, 'parent_id': cls.company_customer.id, 'email': 'contact@example.test',
        })

    def setUp(self):
        super().setUp()
        set_probe_feature(self, key='payments.buy_links')

    def candidates(self, email):
        return self.service._liwan_buy_buyer_candidates(self.company, email)

    def test_shared_rank_zero_and_exact_company_customer_are_eligible(self):
        self.assertFalse(self.shared.company_id)
        self.assertEqual(self.shared.customer_rank, 0)
        self.assertEqual(self.candidates('buyer@example.test'), self.shared)
        self.assertEqual(self.candidates('scoped@example.test'), self.scoped)
        self.assertFalse(self.candidates('foreign@example.test'))
        self.assertTrue(self.service._liwan_buy_buyer_eligible(self.company, self.shared))
        self.assertFalse(self.service._liwan_buy_buyer_eligible(self.company, self.other))

    def test_contacts_nonparties_archived_and_company_mismatch_are_refused(self):
        account_contact = self.env['res.partner'].create({'name': 'Stock contact', 'email': 'stock@example.test'})
        self.assertFalse(self.service._liwan_buy_buyer_eligible(self.company, self.contact))
        self.assertFalse(self.service._liwan_buy_buyer_eligible(self.company, account_contact))
        self.assertFalse(self.candidates('contact@example.test'))
        self.assertFalse(self.candidates('stock@example.test'))
        self.shared.active = False
        self.assertFalse(self.candidates('buyer@example.test'))
        self.assertFalse(self.service._liwan_buy_buyer_eligible(self.foreign, self.scoped))

    def test_normalized_duplicates_are_all_returned_to_verifier_without_arbitrary_choice(self):
        duplicate = self.env['res.partner'].create({
            'name': 'Buy duplicate', 'liwan_party': True, 'email': 'Buyer <BUYER@example.test>',
        })
        self.assertEqual(set(self.candidates('buyer@example.test').ids), {self.shared.id, duplicate.id})
        self.assertFalse(self.candidates(''))
        self.assertFalse(self.candidates(False))

    def test_payment_disabled_or_outward_blocked_has_no_buyer(self):
        set_probe_feature(self, key='payments.enabled', enabled=False)
        self.assertFalse(self.candidates('buyer@example.test'))
        set_probe_feature(self, key='payments.buy_links')
        self.patch(type(self.env['liwan.entitlement.service']), '_liwan_may_act_outward', lambda _service: False)
        self.assertFalse(self.service._liwan_buy_buyer_eligible(self.company, self.shared))

    def test_public_lookup_requires_validated_elevated_company_environment(self):
        public = self.env.ref('base.public_user')
        with self.assertRaises(AccessError):
            self.service.with_user(public)._liwan_buy_buyer_candidates(self.company, 'buyer@example.test')

    def test_merchant_requires_existing_customer_picker_privilege(self):
        user = new_test_user(self.env, login='buy_customers_no_picker', groups='base.group_user')
        service = self.service.with_user(user)
        with self.assertRaises(LiwanAccessRule):
            service._liwan_buy_customer_options('Buy', limit=1, offset=0)
        with self.assertRaises(LiwanAccessRule):
            service._liwan_buy_customer(self.shared.id)

    def test_merchant_pagination_counts_only_eligible_roots_before_offset(self):
        rows, total = self.service._liwan_buy_customer_options('Buy', limit=1, offset=1)
        self.assertEqual(total, 3)
        self.assertEqual(len(rows), 1)
        self.assertNotIn(rows, self.contact | self.other)
        self.assertEqual(self.service._liwan_buy_customer(self.shared.id), self.shared)
        for partner in (self.contact, self.other):
            with self.assertRaises(LiwanAccessRule):
                self.service._liwan_buy_customer(partner.id)

    def test_optional_buy_module_blocks_buyer_lookup_and_merchant_choices(self):
        set_probe_feature(self, key='payments.buy_links', enabled=False)
        self.assertTrue(self.env['liwan.entitlement.service']._liwan_feature_write('payments.enabled'))
        self.assertFalse(self.candidates('buyer@example.test'))
        self.assertFalse(self.service._liwan_buy_buyer_eligible(self.company, self.shared))
        with self.assertRaises(LiwanAccessRule):
            self.service._liwan_buy_customer_options('Buy', limit=10, offset=0)
        with self.assertRaises(LiwanAccessRule):
            self.service._liwan_buy_customer(self.shared.id)
