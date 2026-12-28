# Part of Odoo. See LICENSE file for full copyright and licensing details.
import hashlib
import re
from datetime import timedelta
from unittest.mock import patch
from uuid import UUID, uuid4

from odoo import fields
from odoo.exceptions import AccessError, LockError, MissingError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import email_normalize

from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule


@tagged('post_install', '-at_install', 'liwan', 'liwan_access', 'liwan_buy_verification')
class TestBuyVerification(TransactionCase):
    """A buyer proof is local to a link and never grants a customer account."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.ref('liwan_platform.tenant_profile')._liwan_initialize_legacy_policy(
            cls.env['liwan.feature.registry']._liwan_installed_module_ids(),
        )
        cls.company = cls.env.company
        cls.partner = cls.env['res.partner'].create({
            'name': 'Buyer verification fixture', 'email': 'Buyer@EXAMPLE.test',
        })
        cls.product = cls.env['product.product'].create({'name': 'Buyer verification service', 'type': 'service'})
        cls.service = cls.env['liwan.payments.buy.verification']
        cls.env['ir.config_parameter'].set_param('mail.default.from', 'no-reply@example.test')

    def setUp(self):
        super().setUp()
        set_probe_feature(self, key='payments.buy_links')
        self.messages = []
        self.patch(
            type(self.env['liwan.outbound.mail']), '_liwan_send_after_commit',
            lambda _outbound, _label, _uid, build, **_kwargs: self.messages.append(build(self.env)),
        )
        # The service is rank 3: the owning customer integration determines eligibility, not stock customer_rank.
        self.eligible = self.partner

        def eligible(link, partner):
            return self.buyer_eligible(link, partner)

        def candidates(link, email):
            return self.buyer_candidates(link, email)

        self.patch(type(self.env['liwan.payments.buy.link']), '_liwan_buyer_eligible', eligible)
        self.patch(type(self.env['liwan.payments.buy.link']), '_liwan_buyer_candidates', candidates)
        self.link = self.make_link()

    def buyer_eligible(self, link, partner):
        return bool(partner and partner.active and partner in self.eligible)

    def buyer_candidates(self, link, email):
        return self.eligible.filtered(lambda partner: partner.active and email_normalize(partner.email) == email)

    def make_link(self, *, bound=False):
        return self.env['liwan.payments.buy.link'].create({
            'company_id': self.company.id, 'product_id': self.product.id, 'token_digest': uuid4().hex,
            'partner_id': self.partner.id if bound else False,
            'min_quantity': 1, 'max_quantity': 3,
            'expires_at': fields.Datetime.now() + timedelta(days=1),
        })

    def challenge(self, email='buyer@example.test', link=None):
        return self.service._liwan_challenge(link or self.link, email)

    def sent_code(self):
        body = self.messages[-1].get_body(preferencelist=('plain',)).get_content()
        return re.search(r'(?<!\d)\d{6}(?!\d)', body).group()

    def prove(self, link=None):
        link = link or self.link
        challenge = self.challenge(link=link)
        outcome = self.service._liwan_verify(link, challenge['challenge_id'], self.sent_code())
        self.assertIsInstance(outcome, dict)
        return outcome['buyer_token']

    def row(self, challenge):
        return self.service.search([('challenge_id', '=', challenge['challenge_id'])])

    def test_challenge_sends_only_to_stored_email_without_disclosing_customer(self):
        result = self.challenge('Buyer <BUYER@example.test>')
        UUID(result['challenge_id'])
        self.assertEqual(set(result), {'challenge_id', 'resend_after'})
        self.assertEqual(result['resend_after'], 60)
        self.assertEqual(self.messages[-1]['To'], 'Buyer@EXAMPLE.test')
        self.assertIn('الشراء', str(self.messages[-1]['Subject']))
        row = self.row(result)
        self.assertEqual(row.partner_id, self.partner)
        self.assertNotEqual(self.sent_code(), row.code_digest)
        self.assertEqual(row.company_id, self.company)

    def test_unknown_duplicate_ineligible_and_mismatched_bound_emails_send_nothing(self):
        duplicate = self.env['res.partner'].create({'name': 'Duplicate', 'email': 'buyer@example.test'})
        for eligible, email, link in (
            (self.partner, 'unknown@example.test', self.link),
            (self.partner | duplicate, 'buyer@example.test', self.link),
            (self.partner.browse(), 'buyer@example.test', self.link),
            (self.partner | duplicate, 'unknown@example.test', self.make_link(bound=True)),
            (self.partner, 'one@example.test, two@example.test', self.link),
        ):
            self.eligible = eligible
            response = self.challenge(email, link)
            self.assertEqual(set(response), {'challenge_id', 'resend_after'})
            UUID(response['challenge_id'])
            self.assertFalse(self.row(response))
        self.assertEqual(self.messages, [])

    def test_bound_link_verifies_only_named_customer_even_when_email_is_shared(self):
        other = self.env['res.partner'].create({'name': 'Other', 'email': self.partner.email})
        self.eligible |= other
        link = self.make_link(bound=True)
        token = self.prove(link)
        self.assertEqual(self.service._liwan_proof(link, token).partner_id, self.partner)

    def test_support_contact_receives_no_code_even_when_customer_eligible_or_bound(self):
        support = new_test_user(
            self.env, login='buy_verification_support', email=self.partner.email,
            partner_id=self.partner.id, groups='liwan_core.group_vendor_support',
        )
        for active in (True, False):
            support.active = active
            for bound in (False, True):
                with self.subTest(active=active, bound=bound):
                    response = self.challenge(link=self.make_link(bound=bound))
                    self.assertEqual(set(response), {'challenge_id', 'resend_after'})
                    UUID(response['challenge_id'])
                    self.assertFalse(self.row(response))
        self.assertEqual(self.messages, [])

    def test_customer_account_does_not_prevent_purchase_verification(self):
        new_test_user(
            self.env, login='buy_verification_customer', email=self.partner.email,
            partner_id=self.partner.id, groups='base.group_user',
        )
        token = self.prove()
        self.assertEqual(self.service._liwan_proof(self.link, token).partner_id, self.partner)

    def test_code_cannot_grant_buyer_proof_to_a_contact_that_becomes_support(self):
        challenge = self.challenge()
        code = self.sent_code()
        new_test_user(
            self.env, login='buy_verification_later_support', email=self.partner.email,
            partner_id=self.partner.id, groups='liwan_core.group_vendor_support',
        )
        outcome = self.service._liwan_verify(self.link, challenge['challenge_id'], code)
        self.assertEqual((outcome.status, outcome.code), (422, 'invalid'))
        self.assertTrue(self.row(challenge).revoked_at)
        self.assertFalse(self.row(challenge).buyer_token_digest)

    def test_existing_buyer_proof_stops_authorizing_a_contact_that_becomes_support(self):
        token = self.prove()
        new_test_user(
            self.env, login='buy_verification_proven_support', email=self.partner.email,
            partner_id=self.partner.id, groups='liwan_core.group_vendor_support',
        )
        with self.assertRaises(ValidationError):
            self.service._liwan_proof(self.link, token)

    def test_wrong_and_malformed_attempts_persist_and_exhaust_code(self):
        challenge = self.challenge()
        correct = self.sent_code()
        for value in ('wrong', '00000', '', 'not-digits', '000000' if correct != '000000' else '999999'):
            outcome = self.service._liwan_verify(self.link, challenge['challenge_id'], value)
            self.assertEqual((outcome.status, outcome.code), (422, 'invalid'))
        self.assertEqual(self.row(challenge).attempt_count, 5)
        self.assertEqual(self.service._liwan_verify(self.link, challenge['challenge_id'], correct).code, 'invalid')

    def test_code_is_one_time_and_proof_is_scoped_to_one_link(self):
        challenge = self.challenge()
        code = self.sent_code()
        token = self.service._liwan_verify(self.link, challenge['challenge_id'], code)['buyer_token']
        self.assertEqual(self.service._liwan_verify(self.link, challenge['challenge_id'], code).code, 'invalid')
        row = self.service._liwan_proof(self.link, token)
        self.assertEqual(row.partner_id, self.partner)
        self.assertNotEqual(row.buyer_token_digest, token)
        with self.assertRaises(ValidationError):
            self.service._liwan_proof(self.make_link(), token)

    def test_code_cannot_be_reused_on_another_link_or_with_arbitrary_challenge(self):
        challenge = self.challenge()
        code = self.sent_code()
        other = self.make_link()
        self.assertEqual(self.service._liwan_verify(other, challenge['challenge_id'], code).code, 'invalid')
        self.assertEqual(self.service._liwan_verify(self.link, 'invalid-uuid', code).code, 'invalid')
        self.assertEqual(self.row(challenge).attempt_count, 0)

    def test_expired_code_and_proof_are_rejected(self):
        challenge = self.challenge()
        row = self.row(challenge)
        row.expires_at = fields.Datetime.now() - timedelta(seconds=1)
        self.assertEqual(self.service._liwan_verify(self.link, challenge['challenge_id'], self.sent_code()).code, 'invalid')
        row.expires_at = fields.Datetime.now() + timedelta(minutes=5)
        token = self.service._liwan_verify(self.link, challenge['challenge_id'], self.sent_code())['buyer_token']
        row.proof_expires_at = fields.Datetime.now() - timedelta(seconds=1)
        with self.assertRaises(ValidationError):
            self.service._liwan_proof(self.link, token)

    def test_changed_email_archival_and_eligibility_revoke_proof_at_consumption(self):
        token = self.prove()
        original = self.partner.email
        self.partner.email = 'changed@example.test'
        with self.assertRaises(ValidationError):
            self.service._liwan_proof(self.link, token)
        self.partner.email = original
        self.partner.active = False
        with self.assertRaises(ValidationError):
            self.service._liwan_proof(self.link, token)
        self.partner.active = True
        self.eligible = self.partner.browse()
        with self.assertRaises(ValidationError):
            self.service._liwan_proof(self.link, token)

    def test_resend_cooldown_and_address_quota_apply_across_links(self):
        first = self.challenge()
        second = self.challenge(link=self.make_link())
        self.assertFalse(self.row(second))
        self.assertEqual(len(self.messages), 1)
        self.row(first).issued_at = fields.Datetime.now() - timedelta(minutes=2)
        for _ in range(4):
            result = self.challenge(link=self.make_link())
            self.assertTrue(self.row(result))
            self.row(result).issued_at = fields.Datetime.now() - timedelta(minutes=2)
        limited = self.challenge(link=self.make_link())
        self.assertFalse(self.row(limited))
        self.assertEqual(len(self.messages), 5)

    def test_resend_replaces_only_unconsumed_codes_of_same_link_and_customer(self):
        first = self.challenge()
        old_code = self.sent_code()
        self.row(first).issued_at = fields.Datetime.now() - timedelta(minutes=2)
        second = self.challenge()
        self.assertTrue(self.row(second))
        self.assertEqual(self.service._liwan_verify(self.link, first['challenge_id'], old_code).code, 'invalid')
        self.assertIsInstance(self.service._liwan_verify(self.link, second['challenge_id'], self.sent_code()), dict)

    def test_no_order_or_account_is_created_by_challenge_or_verification(self):
        before_orders = self.env['sale.order'].search_count([])
        before_users = self.env['res.users'].with_context(active_test=False).search_count([])
        self.prove()
        self.assertEqual(self.env['sale.order'].search_count([]), before_orders)
        self.assertEqual(self.env['res.users'].with_context(active_test=False).search_count([]), before_users)

    def test_no_sender_is_a_generic_no_send_and_no_proof(self):
        with patch.object(type(self.env['liwan.outbound.mail']), '_liwan_sender', lambda _mail: None):
            challenge = self.challenge()
        self.assertFalse(self.row(challenge))
        self.assertEqual(self.messages, [])

    def test_no_direct_access_to_verification_rows(self):
        self.challenge()
        user = new_test_user(self.env, login='buy_proof_no_access', groups='base.group_user')
        with self.assertRaises(AccessError):
            self.service.with_user(user).search([])
        with self.assertRaises(AccessError):
            self.service.with_user(user)._liwan_challenge(self.link, self.partner.email)

    def test_company_mismatch_and_revoked_or_expired_link_are_rejected(self):
        token = self.prove()
        other = self.env['res.company'].create({'name': 'Wrong buyer company'})
        with self.assertRaises(AccessError):
            self.service.with_company(other)._liwan_proof(self.link, token)
        self.link.expires_at = fields.Datetime.now() - timedelta(seconds=1)
        with self.assertRaises(MissingError):
            self.service._liwan_proof(self.link, token)

    def test_purge_deletes_expired_rows_but_preserves_active_proof_and_send_quota(self):
        challenge = self.challenge()
        row = self.row(challenge)
        row.expires_at = fields.Datetime.now() - timedelta(minutes=1)
        self.service._liwan_purge()
        self.assertTrue(row.exists(), 'same-day sends still enforce quota')
        row.issued_at = fields.Datetime.now() - timedelta(days=2)
        self.service._liwan_purge()
        self.assertFalse(row.exists())

    def test_blank_or_multirecipient_email_cannot_consume_a_previously_sent_code(self):
        challenge = self.challenge()
        code = self.sent_code()
        self.partner.email = False
        self.assertEqual(self.service._liwan_verify(self.link, challenge['challenge_id'], code).code, 'invalid')
        self.assertTrue(self.row(challenge).revoked_at)
        self.partner.email = 'buyer@example.test, other@example.test'
        response = self.challenge()
        self.assertFalse(self.row(response))

    def test_demo_or_other_outward_hold_prevents_challenge_before_sending(self):
        self.patch(type(self.env['liwan.entitlement.service']), '_liwan_may_act_outward', lambda _service: False)
        with self.assertRaises(AccessError):
            self.challenge()
        self.assertEqual(self.messages, [])
        self.assertFalse(self.service.search([('link_id', '=', self.link.id)]))

    def test_deferred_delivery_rechecks_recipient_and_outward_policy(self):
        builds = []
        uids = []

        def defer(_outbound, _label, uid, build, **_kwargs):
            builds.append(build)
            uids.append(uid)

        with patch.object(type(self.env['liwan.outbound.mail']), '_liwan_send_after_commit', defer):
            self.challenge()
        self.assertEqual(uids, [1])
        self.partner.email = 'changed@example.test'
        with self.assertRaises(ValidationError):
            builds[0](self.env)
        self.assertEqual(self.messages, [])

    def test_deferred_delivery_refuses_a_recipient_that_becomes_support(self):
        builds = []
        with patch.object(type(self.env['liwan.outbound.mail']), '_liwan_send_after_commit',
                          lambda _mail, _label, _uid, build: builds.append(build)):
            challenge = self.challenge()
        self.assertTrue(self.row(challenge))
        new_test_user(
            self.env, login='buy_verification_deferred_support', email=self.partner.email,
            partner_id=self.partner.id, groups='liwan_core.group_vendor_support',
        )
        with self.assertRaises(ValidationError):
            builds[0](self.env)
        self.assertEqual(self.messages, [])

    def seed_sends(self, link, count, *, age=timedelta(), email_digest=None):
        now = fields.Datetime.now()
        return self.service.create([{
            'link_id': link.id, 'partner_id': self.partner.id, 'company_id': self.company.id,
            'challenge_id': str(uuid4()), 'email_digest': email_digest or uuid4().hex,
            'code_digest': 'fixture-expired-code', 'issued_at': now - age,
            'expires_at': now - timedelta(seconds=1),
        } for _ in range(count)])

    def test_daily_address_limit_survives_code_expiry_and_changes_of_link(self):
        now = fields.Datetime.now()
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        # Freeze midday so these ten earlier sends are today, outside both cooldown and hourly cap.
        with patch.object(fields.Datetime, 'now', lambda: day_start + timedelta(hours=12)):
            self.seed_sends(self.link, 10, age=timedelta(hours=2), email_digest=hashlib.sha256(b'buyer@example.test').hexdigest())
            self.link = self.make_link()
            response = self.challenge()
        self.assertFalse(self.row(response))
        self.assertEqual(self.messages, [])

    def test_per_link_limit_is_independent_of_the_current_email(self):
        self.seed_sends(self.link, 100)
        response = self.challenge()
        self.assertFalse(self.row(response))
        self.assertEqual(self.messages, [])

    def test_company_budget_cannot_be_reset_with_another_link_or_address(self):
        for _ in range(5):
            self.seed_sends(self.make_link(), 100)
        response = self.challenge()
        self.assertFalse(self.row(response))
        self.assertEqual(self.messages, [])

    def test_public_proof_refuses_a_new_duplicate_customer_at_consumption(self):
        token = self.prove()
        duplicate = self.env['res.partner'].create({'name': 'Later duplicate', 'email': self.partner.email})
        self.eligible |= duplicate
        with self.assertRaises(ValidationError):
            self.service._liwan_proof(self.link, token)

    def test_disabled_buy_module_blocks_otp_without_disabling_other_payments(self):
        set_probe_feature(self, key='payments.buy_links', enabled=False)
        self.assertTrue(self.env['liwan.entitlement.service']._liwan_feature_write('payments.enabled'))
        with self.assertRaises(LiwanAccessRule):
            self.challenge()
        self.assertEqual(self.messages, [])
        self.assertFalse(self.service.search([('link_id', '=', self.link.id)]))

    def test_deferred_delivery_refuses_a_module_disabled_after_challenge(self):
        builds = []
        with patch.object(type(self.env['liwan.outbound.mail']), '_liwan_send_after_commit',
                          lambda _mail, _label, _uid, build: builds.append(build)):
            challenge = self.challenge()
        self.assertTrue(self.row(challenge))
        set_probe_feature(self, key='payments.buy_links', enabled=False)
        with self.assertRaises(LiwanAccessRule):
            builds[0](self.env)
        self.assertEqual(self.messages, [])

    def test_challenge_rechecks_archived_customer_after_owning_partner_lock(self):
        def acquire(partners, **_kwargs):
            self.assertIn(self.partner, partners)
            self.partner.active = False

        with patch.object(type(self.partner), 'lock_for_update', acquire):
            challenge = self.challenge()
        self.assertFalse(self.row(challenge))
        self.assertEqual(self.messages, [])

    def test_busy_customer_lock_returns_generic_challenge_without_new_sensitive_row(self):
        with patch.object(type(self.partner), 'lock_for_update', side_effect=LockError('busy')):
            challenge = self.challenge()
        self.assertEqual(set(challenge), {'challenge_id', 'resend_after'})
        self.assertFalse(self.row(challenge))
        self.assertEqual(self.messages, [])
