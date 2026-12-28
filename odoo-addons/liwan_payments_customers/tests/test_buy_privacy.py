# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta
from uuid import uuid4

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_payments.tests.common import branch_values
from odoo.addons.liwan_payments_customers.models import privacy_hooks as hooks
from odoo.addons.liwan_payments_customers.tests.test_payments_privacy import (
    NAME,
    PaymentsPrivacyCase,
)


@tagged('post_install', '-at_install', 'liwan', 'liwan_access', 'liwan_buy_privacy')
class TestBuyPrivacy(PaymentsPrivacyCase):
    """Transient purchase credentials are private to the checked erase/export, never exposed by ORM ACLs."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.buy_link = cls.env['liwan.payments.buy.link'].create({
            'company_id': cls.env.company.id, 'partner_id': cls.customer.id,
            'product_id': cls.env['product.product'].create({'name': 'Private purchase', 'type': 'service'}).id,
            'token_digest': uuid4().hex, 'min_quantity': 1, 'max_quantity': 3,
            'expires_at': fields.Datetime.now() + timedelta(days=1),
        })
        cls.buy_proof = cls.env['liwan.payments.buy.verification'].create({
            'link_id': cls.buy_link.id, 'partner_id': cls.customer.id, 'company_id': cls.env.company.id,
            'challenge_id': str(uuid4()), 'email_digest': 'not-exported-email-digest', 'code_digest': 'not-exported-code-digest',
            'buyer_token_digest': 'not-exported-buyer-token', 'issued_at': fields.Datetime.now(),
            'expires_at': fields.Datetime.now() + timedelta(minutes=5),
        })
        cls.buy_quote = cls.env['liwan.payments.buy.quote'].create({
            'link_id': cls.buy_link.id, 'partner_id': cls.customer.id, 'token_digest': 'not-exported-quote-token',
            'quantity': 2, 'terms': 'not-exported-terms-digest', 'order_id': cls.order.id,
            'expires_at': fields.Datetime.now() + timedelta(minutes=5),
        })
        cls.buy_draft = cls.buy_quote.copy({'token_digest': uuid4().hex, 'order_id': False})

    def test_buy_preview_is_complete_without_granting_any_credential_model_acl(self):
        items = self.items()
        for key in hooks.BUY_MODELS:
            action = 'retain' if key in (hooks.BUY_LINK_KEY, hooks.BUY_QUOTE_KEY) else 'erase'
            self.assertEqual((items[key]['action'], items[key]['count'], items[key]['complete']), (action, 1, True))
        for record in (self.buy_link, self.buy_proof, self.buy_quote):
            with self.assertRaises(AccessError):
                record.with_user(self.admin).read()

    def test_buy_export_lists_metadata_and_excludes_all_credential_material(self):
        sheets = self.env['liwan.customers.privacy.hooks'].with_user(self.admin)._liwan_subject_export(self.customer)
        by_key = {sheet['key']: sheet for sheet in sheets}
        for key in hooks.BUY_MODELS:
            self.assertEqual(len(by_key[key]['rows']), 1)
        exported = str(sheets)
        for secret in (self.buy_link.token_digest, self.buy_proof.challenge_id, self.buy_proof.email_digest,
                       self.buy_proof.code_digest, self.buy_proof.buyer_token_digest, self.buy_quote.token_digest,
                       self.buy_quote.terms):
            self.assertNotIn(secret, exported)

    def test_erase_deletes_private_link_proof_and_quote_and_keeps_order_and_audit(self):
        preview = self.service._liwan_erase_preview(self.customer.id)
        self.assertEqual(preview['incomplete'], [])
        logged, counts = self.service._liwan_erase(self.customer.id, preview['token'], NAME, 'Purchase proof erase')
        for key in hooks.BUY_MODELS:
            self.assertEqual((counts[key], logged.counts[key]), (1, 1))
        self.assertTrue(self.buy_link.exists())
        self.assertTrue(self.buy_link.revoked_at)
        self.assertEqual(self.buy_link.partner_id, self.customer)
        self.assertFalse(self.buy_proof.exists())
        self.assertTrue(self.buy_quote.exists())
        self.assertTrue(self.buy_quote.invalidated)
        self.assertFalse(self.buy_draft.exists())
        self.assertTrue(self.order.exists())
        self.assertEqual(self.order.partner_id, self.customer)

    def test_public_link_stays_public_while_subject_proof_and_quote_are_erased(self):
        self.buy_link.partner_id = False
        preview = self.service._liwan_erase_preview(self.customer.id)
        self.service._liwan_erase(self.customer.id, preview['token'], NAME, 'Purchase proof erase')
        self.assertTrue(self.buy_link.exists())
        self.assertFalse(self.buy_link.partner_id)
        self.assertFalse(self.buy_proof.exists())
        self.assertTrue(self.buy_quote.exists())
        self.assertTrue(self.buy_quote.invalidated)
        self.assertFalse(self.buy_draft.exists())

    def test_unprivileged_private_hook_cannot_read_credential_rows_or_metadata(self):
        user = new_test_user(self.env, login='buy_privacy_no_grant', groups='base.group_user')
        subject = self.env['liwan.customers.privacy.hooks'].with_user(user)._liwan_payments_subject(self.customer)
        for key in hooks.BUY_MODELS:
            self.assertFalse(subject[key])

    def test_foreign_company_private_rows_make_erase_incomplete_before_any_write(self):
        foreign = self.env['res.company'].create(branch_values('Privacy buy foreign', self.env.company))
        self.buy_link.company_id = foreign
        self.buy_proof.company_id = foreign
        preview = self.service._liwan_erase_preview(self.customer.id)
        self.assertTrue(preview['incomplete'])
        with self.assertRaises(LiwanAccessRule):
            self.service._liwan_erase(self.customer.id, preview['token'], NAME, 'Refused purchase erase')
        self.assertTrue(self.buy_link.exists())
        self.assertTrue(self.buy_proof.exists())
        self.assertEqual(self.customer.name, NAME)
