# Part of Odoo. See LICENSE file for full copyright and licensing details.
from dataclasses import replace
from datetime import timedelta

from odoo import SUPERUSER_ID, fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import tagged

from odoo.addons.liwan_ai.models.help_agent import HELP_AGENT, HELP_TOOLS
from odoo.addons.liwan_ai.tests.common import (
    PROBE_AGENT,
    PROBE_TOOLS,
    READ_CAP,
    AiProbe,
)
from odoo.addons.liwan_api.tests.common import LiwanApiCase, MembershipCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT
from odoo.addons.liwan_platform.models.restore_handover import RestoreBinding

BINDING = RestoreBinding(
    '11111111-1111-4111-8111-111111111111', '22222222-2222-4222-8222-222222222222',
    '33333333-3333-4333-8333-333333333333', '44444444-4444-4444-8444-444444444444',
)


@tagged('post_install', '-at_install', 'liwan')
class TestAiRestoreHandover(AiProbe, LiwanApiCase):
    def setUp(self):
        super().setUp()
        self._install_probe(tools=(*PROBE_TOOLS, *HELP_TOOLS), agents=(PROBE_AGENT, HELP_AGENT))
        self._grant_ai_use(self.employee)
        self.restore_profile = self.env.ref('liwan_platform.tenant_profile').with_user(SUPERUSER_ID)
        self.env['ir.config_parameter'].set_param('liwan.control.tenant_id', BINDING.tenant_id)
        self.env['ir.config_parameter'].set_param('database.uuid', BINDING.database_uuid)
        self.audit = self.env['liwan.ai.audit'].with_user(self.employee)

    def _hold(self):
        self.restore_profile._liwan_restore_begin_hold(BINDING)

    def _ai_facts(self):
        return dict(self.restore_profile._liwan_restore_export_facts(BINDING).owner_facts)['ai']

    def test_hold_denies_direct_platform_tenant_key_setup_and_help_starts(self):
        self._hold()
        settings = self.env['liwan.ai.settings']._liwan_current().with_user(SUPERUSER_ID)
        before = self.env['liwan.ai.audit'].search_count([])
        for provider in ('platform', 'tenant_key'):
            settings.provider_mode = provider
            for kind in ('message', 'setup', 'help'):
                with self.subTest(provider=provider, kind=kind), self.assertRaises(LiwanAccessRule) as caught:
                    self.audit.create({
                        'conversation_id': 'held_start', 'kind': kind, 'result': 'ok',
                        'expected_billing': provider if kind == 'message' else 'setup',
                    })
                self.assertEqual(caught.exception.code, 'tenant_read_only')
        self.assertEqual(self.env['liwan.ai.audit'].search_count([]), before)

    def test_held_policy_refuses_resume_including_free_help(self):
        self._hold()
        with self.assertRaises(LiwanAccessRule) as caught:
            self.env['liwan.ai.tool.registry'].with_user(self.employee)._liwan_ai_policy()
        self.assertEqual(caught.exception.code, 'tenant_read_only')

    def test_empty_equal_database_facts_cannot_claim_external_drain_or_identity(self):
        self._hold()
        facts = self.restore_profile._liwan_restore_export_facts(BINDING)
        before = (self.restore_profile.ai_paid_total, self.restore_profile.quota_revision, self.restore_profile.features)
        for _attempt in range(2):
            with self.assertRaises(ValidationError):
                self.restore_profile._liwan_restore_validate_owner_facts(BINDING, facts.owner_facts)
        self.assertEqual((self.restore_profile.ai_paid_total, self.restore_profile.quota_revision, self.restore_profile.features), before)
        self.assertTrue(self.restore_profile.restore_hold)

    def test_missing_malformed_duplicate_or_foreign_ai_facts_are_refused(self):
        self._hold()
        ai = self._ai_facts()
        for invalid in (
            (), (('ai', None),), (('ai', ai), ('ai', ai)),
            (('ai', replace(ai, binding=replace(BINDING, candidate_id=BINDING.tenant_id))),),
        ):
            with self.subTest(facts=invalid), self.assertRaises(ValidationError):
                self.restore_profile._liwan_restore_validate_owner_facts(BINDING, invalid)

    def test_newer_paid_total_or_spend_policy_invalidates_prior_snapshot(self):
        self._hold()
        facts = self._ai_facts()
        self.restore_profile._liwan_add_ai_paid(17)
        changed = self._ai_facts()
        self.assertNotEqual(changed, facts)
        self.assertEqual(changed.paid_total, facts.paid_total + 17)
        with self.assertRaises(ValidationError):
            self.restore_profile._liwan_restore_validate_owner_facts(BINDING, (('ai', facts),))
        settings = self.env['liwan.ai.settings']._liwan_current().with_user(SUPERUSER_ID)
        settings.monthly_spend_ceiling += 19
        self.assertNotEqual(self._ai_facts(), changed)

    def test_facts_require_offline_operator_even_with_customer_sudo(self):
        self._hold()
        with self.assertRaises(AccessError):
            self.restore_profile.with_user(self.employee).sudo()._liwan_restore_owner_facts(BINDING)

    def test_legitimate_pre_hold_receipt_completes_once_and_changes_facts(self):
        conversation = 'r_restore_receipt'
        turn = self._start_run(self.employee, conversation)
        self._hold()
        before = self._ai_facts()
        recorder = self.env.ref('liwan_ai.user_ai_usage')
        usage = self.env['liwan.ai.usage'].with_user(recorder)
        item = {
            'conversation_id': conversation, 'call_id': '0000000000000001', 'turn_id': turn,
            'kind': 'plan', 'capability': 'standard', 'billing': 'platform',
            'provider': 'acme-ai', 'model': 'acme-1', 'outcome': 'ok',
            'input_tokens': 10, 'output_tokens': 5, 'cost': 7, 'charge': 7,
            'called_at': fields.Datetime.now().isoformat() + 'Z',
        }
        first = usage._liwan_ai_record_for([item], self.employee.id, self.employee.company_id.id)
        paid = self.restore_profile.ai_paid_total
        after = self._ai_facts()
        again = usage._liwan_ai_record_for([item], self.employee.id, self.employee.company_id.id)
        self.assertEqual(first.ids, again.ids)
        self.assertEqual(self.restore_profile.ai_paid_total, paid)
        self.assertNotEqual(before, after)
        self.assertEqual(self._ai_facts(), after)
        with self.assertRaises(ValidationError):
            self.restore_profile._liwan_restore_validate_owner_facts(BINDING, (('ai', before),))

    def test_trial_window_and_absent_or_zero_balance_stay_distinct(self):
        # Reuse the shared classification fixture: production ORM conversion
        # stays forbidden, even for an offline operator.
        MembershipCase.set_mode(self, 'saas')
        policy = self.restore_profile.with_context(**{OPERATOR_CONTEXT: True})
        start = fields.Datetime.now()
        end = start + timedelta(days=2)
        policy.write({
            'features': {**(self.restore_profile.features or {}), 'ai.balance.granted': 91, 'ai.allowance.trial': 20},
            'ai_trial_start': start,
            'ai_trial_end': end,
        })
        self.restore_profile._liwan_add_ai_paid(31)
        self._hold()
        facts = self._ai_facts()
        self.assertEqual((facts.granted, facts.paid_total), (91, 31))
        self.assertEqual(facts.trial, (start, end))
        self.assertEqual(facts.allowance[0], 'ai.allowance.trial')
        self.assertEqual(facts.allowance[1:3], (start, end))
        self.assertEqual(facts.allowance[3:], (20, 20))
        self.assertEqual(dict(facts.limits)['ai.allowance.trial'], 20)
        MembershipCase.set_mode(self, 'non_saas')
        unlimited = self._ai_facts()
        self.assertIsNone(unlimited.granted)
        MembershipCase.set_mode(self, 'saas')
        policy.write({'features': {**(self.restore_profile.features or {}), 'ai.balance.granted': 0}})
        self.assertEqual(self._ai_facts().granted, 0)
        self.assertEqual(self.restore_profile.ai_paid_total, 31)
        with self.assertRaises(ValidationError):
            self.restore_profile._liwan_restore_validate_owner_facts(BINDING, (('ai', facts),))

    def test_audit_payload_and_personal_text_never_leave_in_owner_facts(self):
        self.granted.add(READ_CAP)
        self.audit.create({
            'conversation_id': 'private_conversation', 'kind': 'read', 'result': 'ok',
            'agent': 'probe', 'tool_name': 'probe.list_things', 'input': {'query': 'Private personal text'},
        })
        self._hold()
        facts = self._ai_facts()
        self.assertNotIn('Private personal text', repr(facts))
        self.assertNotIn('private_conversation', repr(facts))

    def test_tool_only_trail_keeps_concurrency_and_still_honors_hold(self):
        self.granted.add(READ_CAP)
        values = {
            'conversation_id': 'r_tool_restore', 'kind': 'read', 'result': 'ok',
            'agent': 'probe', 'tool_name': 'probe.list_things',
        }
        profile_class = type(self.restore_profile)
        original = profile_class._liwan_lock

        def tool_must_not_lock(profile, **kwargs):
            self.fail('A tool-only audit must not acquire the profile lock')

        self.patch(profile_class, '_liwan_lock', tool_must_not_lock)
        row = self.audit.create(values)
        self.assertEqual((row.kind, row.result), ('read', 'ok'))
        # Begin the hold through its real exclusive-lock path, then restore
        # the trap so the held tool check itself also cannot acquire a lock.
        self.patch(profile_class, '_liwan_lock', original)
        self._hold()
        self.patch(profile_class, '_liwan_lock', tool_must_not_lock)
        with self.assertRaises(LiwanAccessRule) as caught:
            self.audit.create(values)
        self.assertEqual(caught.exception.code, 'tenant_read_only')
