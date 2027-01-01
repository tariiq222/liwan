# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Static and unit verification of the golden Saudi Arabic demo seeder (deploy/demo/seed_demo.py)."""
from __future__ import annotations

import ast
import json
import os
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

from demo import seed_demo

REPO = Path(__file__).resolve().parents[1]
SEED_PATH = REPO / 'deploy' / 'demo' / 'seed_demo.py'
CATALOG_PATH = REPO / 'deploy' / 'catalog' / 'solutions' / 'platform_v5.json'


def _catalog_features() -> dict[str, dict]:
    catalog = json.loads(CATALOG_PATH.read_text(encoding='utf-8'))
    registry = {}
    for tier in catalog['tiers']:
        owner = 'liwan_platform' if tier['id'] == 'core' else tier['modules'][0]
        for descriptor in tier['features']:
            parts = descriptor.split(':')
            kind, key = parts[0], parts[1]
            module = 'liwan_platform' if key in ('users.limit', 'storage.limit_mb', 'branches.extra_limit') else owner
            registry[key] = {'key': key, 'type': kind, 'module': module}
    return registry


class TestDemoSeedMetadata(unittest.TestCase):
    def test_imports_cleanly_without_odoo_at_top_level(self):
        tree = ast.parse(SEED_PATH.read_text(encoding='utf-8'))
        top_imports = []
        for node in tree.body:
            if isinstance(node, ast.Import):
                top_imports.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                top_imports.append(node.module)
        self.assertFalse(
            any(name == 'odoo' or name.startswith('odoo.') for name in top_imports),
            f'seed_demo.py must not import odoo at module level: {top_imports}',
        )

    def test_never_hardcodes_operator_context_string_or_forbidden_params(self):
        source = SEED_PATH.read_text(encoding='utf-8')
        tree = ast.parse(source)
        imported_operator = any(
            isinstance(node, ast.ImportFrom)
            and node.module == 'odoo.addons.liwan_platform.models.entitlement_service'
            and any(alias.name == 'OPERATOR_CONTEXT' for alias in node.names)
            for node in ast.walk(tree)
        )
        self.assertTrue(imported_operator, 'seed_demo.py must import OPERATOR_CONTEXT from entitlement_service')
        self.assertNotIn('liwan_allow_operator_write', source)
        self.assertNotIn('liwan_platform.operator_policy', source)
        self.assertNotIn('set_param(', source)
        self.assertEqual(seed_demo.FORBIDDEN_PARAM_KEYS, (
            'web.base.url.freeze', 'liwan.control.tenant_id', 'liwan.telephony.agent_url',
            'liwan.telephony.events_key_root', 'liwan.telephony.reverse_key',
        ))

    def test_seed_marker_matches_contract(self):
        self.assertEqual(seed_demo.SEED_MARKER, 'LIWAN_DEMO_SEED:ok')

    def test_all_catalog_features_covered_and_valid(self):
        registry = _catalog_features()
        resolved = seed_demo.resolve_demo_features(registry)
        self.assertEqual(set(resolved), set(registry))
        # All interactive apps enabled; external-only applications closed for writes.
        for key in (
            'pmo.enabled', 'pmo.change_control', 'tasks.enabled', 'hr.enabled', 'hr.payroll', 'hr.expenses',
            'crm.enabled', 'sales.enabled', 'finance.enabled', 'purchase.enabled', 'inventory.enabled',
            'helpdesk.enabled', 'meetings.enabled', 'appointments.enabled', 'chat.enabled', 'ai.enabled',
        ):
            self.assertTrue(resolved[key], key)
        for key in ('inbox.enabled', 'telephony.enabled', 'payments.enabled', 'payments.buy_links', 'integrations.enabled', 'integrations.sites', 'ai.knowledge'):
            self.assertFalse(resolved[key], key)

    def test_every_open_module_has_its_parent_and_requirements_open(self):
        catalog = json.loads(CATALOG_PATH.read_text(encoding='utf-8'))
        features = seed_demo.resolve_demo_features(_catalog_features())
        for tier in catalog['tiers']:
            for key, module in tier.get('feature_modules', {}).items():
                if features[key]:
                    for needed in (module['parent'], *module.get('requires', ())):
                        self.assertTrue(features[needed], f'{key} needs {needed}')

    def test_ai_caps_and_settings(self):
        self.assertEqual(seed_demo.DEMO_FEATURES['ai.messages.monthly'], 5)
        self.assertEqual(seed_demo.DEMO_FEATURES['ai.assist.monthly'], 5)
        self.assertEqual(seed_demo.DEMO_FEATURES['ai.balance.granted'], 50000)
        self.assertEqual(seed_demo.DEMO_FEATURES['ai.allowance.trial'], 0)
        self.assertEqual(seed_demo.DEMO_FEATURES['ai.allowance.monthly'], 0)
        self.assertEqual(seed_demo.DEMO_FEATURES['ai.tool_calls.per_run'], 5)
        self.assertEqual(seed_demo.DEMO_FEATURES['ai.output_tokens.per_run'], 1024)
        self.assertFalse(seed_demo.DEMO_FEATURES['ai.knowledge'])
        self.assertEqual(seed_demo.DEMO_AI_SETTINGS['provider_mode'], 'platform')
        self.assertEqual(seed_demo.DEMO_AI_SETTINGS['monthly_spend_ceiling'], 50000)
        self.assertEqual(seed_demo.DEMO_AI_SETTINGS['external_send'], 'draft_only')
        self.assertFalse(seed_demo.DEMO_AI_SETTINGS['knowledge_enabled'])

    def test_resolve_demo_features_closes_unlisted_app_keys_and_rejects_missing_platform(self):
        registry = {
            'users.limit': {'key': 'users.limit', 'type': 'limit', 'module': 'liwan_platform'},
            'storage.limit_mb': {'key': 'storage.limit_mb', 'type': 'limit', 'module': 'liwan_platform'},
            'branches.extra_limit': {'key': 'branches.extra_limit', 'type': 'limit', 'module': 'liwan_platform'},
            'future.enabled': {'key': 'future.enabled', 'type': 'boolean', 'module': 'liwan_future'},
            'future.quota': {'key': 'future.quota', 'type': 'limit', 'module': 'liwan_future'},
        }
        resolved = seed_demo.resolve_demo_features(registry)
        self.assertIs(resolved['future.enabled'], False)
        self.assertEqual(resolved['future.quota'], 0)

        missing_platform = {
            **registry,
            'platform.new_limit': {'key': 'platform.new_limit', 'type': 'limit', 'module': 'liwan_platform'},
        }
        with self.assertRaises(ValueError):
            seed_demo.resolve_demo_features(missing_platform)


class TestDemoSeedReadOnlyApplications(unittest.TestCase):
    def test_every_boolean_key_of_the_four_applications_is_off_and_retained_for_reads(self):
        registry = _catalog_features()
        outward = {
            key for key, definition in registry.items()
            if definition['type'] == 'boolean' and key.split('.')[0] in ('inbox', 'telephony', 'payments', 'integrations')
        }
        self.assertEqual(len(seed_demo.DEMO_READ_ONLY_KEYS), 18)
        self.assertEqual(set(seed_demo.DEMO_READ_ONLY_KEYS), outward)
        features = seed_demo.resolve_demo_features(registry)
        retained = seed_demo.build_profile_policy_vals(features)['retained_read_features']
        for key in outward:
            self.assertIs(features[key], False, key)
        self.assertEqual(set(retained), outward | {key for key, value in features.items() if value is True})

    def test_the_counted_limits_are_the_seeded_rows_and_nothing_may_be_sent(self):
        features = seed_demo.DEMO_FEATURES
        self.assertEqual(features['telephony.extensions'], len(seed_demo.DEMO_EXTENSIONS))
        self.assertEqual(features['inbox.channels'], seed_demo.EXPECTED_MINIMUM_COUNTS['inbox_channels'])
        self.assertEqual((features['inbox.messages_out'], features['inbox.campaign_recipients']), (0, 0))

    def test_source_roles_cover_the_closed_applications(self):
        self.assertLessEqual({'inbox_manager', 'telephony_manager'}, set(seed_demo.VISITOR_SOURCE_ROLES))

    def test_the_sample_rows_are_those_of_the_design(self):
        customers = {spec['key'] for spec in seed_demo.DEMO_CUSTOMERS}
        self.assertEqual(len(seed_demo.DEMO_CONVERSATIONS), 4)
        self.assertEqual(seed_demo.EXPECTED_MINIMUM_COUNTS['inbox_cycles'], len(seed_demo.DEMO_CONVERSATIONS))
        self.assertLessEqual({key for key, _messages in seed_demo.DEMO_CONVERSATIONS}, customers)
        self.assertEqual(
            sum(len(messages) for _key, messages in seed_demo.DEMO_CONVERSATIONS),
            seed_demo.EXPECTED_MINIMUM_COUNTS['inbox_messages'],
        )
        self.assertEqual(len(seed_demo.DEMO_EXTENSIONS), 3)
        self.assertEqual(len(seed_demo.DEMO_CALLS), 8)
        self.assertLessEqual({call[0] for call in seed_demo.DEMO_CALLS}, customers)
        self.assertTrue(seed_demo.validate_saudi_mobile(seed_demo.DEMO_LINE_NUMBER))


class TestDemoSeedDataQuality(unittest.TestCase):
    def test_users_roster_ibans_mobiles_and_uniqueness(self):
        self.assertEqual(len(seed_demo.DEMO_USERS), 8)
        visitors = [user for user in seed_demo.DEMO_USERS if user['is_visitor']]
        self.assertEqual(len(visitors), 1)
        self.assertEqual(visitors[0]['key'], 'admin')

        logins = [user['login'] for user in seed_demo.DEMO_USERS]
        mobiles = [user['mobile'] for user in seed_demo.DEMO_USERS]
        ibans = [user['iban'] for user in seed_demo.DEMO_USERS]
        self.assertEqual(len(set(logins)), 8)
        self.assertEqual(len(set(mobiles)), 8)
        self.assertEqual(len(set(ibans)), 8)

        for user in seed_demo.DEMO_USERS:
            self.assertTrue(user['login'].endswith(f'@{seed_demo.EMAIL_DOMAIN}'), user['login'])
            self.assertTrue(seed_demo.validate_saudi_mobile(user['mobile']), user['mobile'])
            self.assertTrue(seed_demo.validate_iban(user['iban']), user['iban'])
            self.assertGreater(user['basic_wage'], 0)

    def test_validate_iban_rejects_bad_inputs(self):
        self.assertTrue(seed_demo.validate_iban('SA7180000010101010100001'))
        self.assertFalse(seed_demo.validate_iban('SA7280000010101010100001'))
        self.assertFalse(seed_demo.validate_iban('sa7180000010101010100001'))
        self.assertFalse(seed_demo.validate_iban('SA71 8000 0010 1010 1010 0001'))
        self.assertFalse(seed_demo.validate_iban('GB29NWBK60161331926819'))
        self.assertFalse(seed_demo.validate_iban(''))

    def test_customers_vendors_and_company_vat_numbers(self):
        self.assertTrue(seed_demo.validate_saudi_vat(seed_demo.COMPANY_VAT))
        self.assertEqual(len(seed_demo.DEMO_CUSTOMERS), 6)
        self.assertEqual(len(seed_demo.DEMO_VENDORS), 3)
        all_phones = []
        for party in seed_demo.DEMO_CUSTOMERS + seed_demo.DEMO_VENDORS:
            self.assertTrue(seed_demo.validate_saudi_mobile(party['phone']), party['phone'])
            self.assertTrue(seed_demo.validate_saudi_vat(party['vat']), party['vat'])
            all_phones.append(party['phone'])
            if 'contact' in party:
                self.assertTrue(seed_demo.validate_saudi_mobile(party['contact']['phone']))
                all_phones.append(party['contact']['phone'])
        self.assertEqual(len(set(all_phones)), len(all_phones))

    def test_products_cover_services_and_storable_goods(self):
        self.assertEqual(len(seed_demo.DEMO_PRODUCTS), 8)
        services = [p for p in seed_demo.DEMO_PRODUCTS if p['type'] == 'service']
        goods = [p for p in seed_demo.DEMO_PRODUCTS if p['is_storable']]
        packages = [p for p in seed_demo.DEMO_PRODUCTS if p['crm_package']]
        self.assertEqual(len(services), 4)
        self.assertEqual(len(goods), 4)
        self.assertEqual(len(packages), 3)


class TestDemoSeedHelpers(unittest.TestCase):
    def test_build_profile_policy_vals_marks_the_workspace_a_demo_without_expiry(self):
        vals = seed_demo.build_profile_policy_vals({'ai.enabled': True}, current_revision=3)
        self.assertIs(vals['is_demo'], True)
        self.assertIs(vals['support_access_enabled'], False)
        self.assertIs(vals['demo_expires_at'], False)
        self.assertNotIn('commercial_mode', vals)
        self.assertNotIn('entitlement_source', vals)
        self.assertEqual(vals['policy_revision'], 3)
        self.assertEqual(vals['retained_read_features'], ['ai.enabled'])
        self.assertEqual(seed_demo.build_profile_policy_vals({}, current_revision=0)['policy_revision'], 1)

    def test_validate_target_database_accepts_only_the_demo_template_build(self):
        build = 'liwan_demo_template_abcdef0123456789_0123456789abcdef_build'
        sealed = build.removesuffix('_build')
        seed_demo.validate_target_database(build)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(seed_demo.LOCAL_DATABASE_ENV, None)
            for bad in ('liwan_dev', 'odoo19', 'postgres', 'liwan_t123456', '', None, sealed, 'liwan_demo_0123456789ab',
                        'liwan_scratch_demo_seed_1234'):
                with self.assertRaises(SystemExit, msg=bad):
                    seed_demo.validate_target_database(bad)

    def test_validate_target_database_refuses_a_production_tenant_database_name(self):
        tenant = 'liwan_scratch_' + '0123456789abcdef' * 2
        for override in (None, tenant):
            with self.subTest(override=override), mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop(seed_demo.LOCAL_DATABASE_ENV, None)
                if override:
                    os.environ[seed_demo.LOCAL_DATABASE_ENV] = override
                with self.assertRaises(SystemExit):
                    seed_demo.validate_target_database(tenant)

    def test_validate_target_database_local_override_names_exactly_one_scratch_demo_database(self):
        with mock.patch.dict(os.environ, {seed_demo.LOCAL_DATABASE_ENV: 'liwan_scratch_demo_seed_1234'}):
            seed_demo.validate_target_database('liwan_scratch_demo_seed_1234')
            for other in ('liwan_scratch_demo', 'liwan_scratch_demo_seed_12345', 'liwan_dev'):
                with self.assertRaises(SystemExit, msg=other):
                    seed_demo.validate_target_database(other)
        with mock.patch.dict(os.environ, {seed_demo.LOCAL_DATABASE_ENV: 'liwan_dev'}):
            with self.assertRaises(SystemExit):
                seed_demo.validate_target_database('liwan_dev')

    def test_saudi_workday_helpers_skip_friday_and_saturday(self):
        # 2026-12-24 is Thursday, 2026-12-25 is Friday, 2026-12-26 is Saturday, 2026-12-27 is Sunday.
        thursday = date(2026, 12, 24)
        self.assertTrue(seed_demo.is_saudi_workday(thursday))
        self.assertEqual(seed_demo.next_saudi_workday(thursday, 1), date(2026, 12, 27))
        self.assertEqual(seed_demo.prev_saudi_workday(date(2026, 12, 27), 1), thursday)
        self.assertEqual(seed_demo.riyadh_to_utc(date(2026, 12, 27), 11, 30), datetime(2026, 12, 27, 8, 30))


if __name__ == '__main__':
    unittest.main()
