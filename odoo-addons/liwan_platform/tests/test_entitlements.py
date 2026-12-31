# Part of Odoo. See LICENSE file for full copyright and licensing details.
import unittest
from datetime import datetime, timedelta, timezone

from psycopg2.extras import Json

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_core.models.access_service import CAPABILITIES, LiwanAccessRule
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT


@tagged('post_install', '-at_install', 'liwan')
class TestEntitlements(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tenant_profile = cls.env['liwan.tenant.profile'].sudo()
        cls.service = cls.env['liwan.entitlement.service'].sudo()
        cls.features = cls.env['liwan.feature.registry']
        cls.record = cls.env.ref('liwan_platform.tenant_profile')
        cls.record._liwan_initialize_legacy_policy(
            cls.features._liwan_installed_module_ids(),
        )
        cls.employee = new_test_user(
            cls.env, login='entitlement_emp', groups='liwan_core.group_employee',
        )

    def _operator(self):
        return self.record.with_context(**{OPERATOR_CONTEXT: True})

    # Fixed per-app literals; the installed apps come from ir.module.module,
    # never from the registry under test.
    APP_BOOLEANS = {
        'liwan_pmo': {'pmo.enabled', 'pmo.change_control', 'pmo.baselines', 'pmo.evm'},
        'liwan_meetings': {'meetings.enabled'},
        'liwan_hr': {
            'hr.enabled', 'hr.recruitment', 'hr.shifts', 'hr.onboarding', 'hr.offboarding', 'hr.assets', 'hr.warnings', 'hr.insurance', 'hr.payroll', 'hr.expenses',
        },
        'liwan_chat': {'chat.enabled'},
        'liwan_inbox': {
            'inbox.enabled', 'inbox.whatsapp', 'inbox.tiktok', 'inbox.team', 'inbox.automation', 'inbox.flows', 'inbox.reports', 'inbox.campaigns', 'inbox.catalog',
        },
    }

    def _release_boolean_keys(self):
        return set().union(*self.APP_BOOLEANS.values())

    FOUNDATION_OWNERS = {'liwan_core', 'liwan_platform', 'liwan_api'}

    def _owned_by_later_applications(self, keys):
        """True when every key belongs to an application added after this test's fixed set.

        Such an application registers its own ``<app>.enabled`` and may add sub-features;
        no foundation addon and none of the fixed applications owns a key outside the set.
        """
        owners = {item['key']: item['owner'] for item in self.features._liwan_feature_definitions()}
        return all(
            owners[key] not in self.FOUNDATION_OWNERS | set(self.APP_BOOLEANS) for key in keys
        )

    # Owners of today's capabilities; an application added later owns more.
    RELEASE_CAPABILITY_OWNERS = {'liwan_core', 'liwan_hr', 'liwan_pmo', 'liwan_meetings'}

    def _installed_apps(self):
        return {
            module.name for module in self.env['ir.module.module'].sudo().search([
                ('name', 'in', list(self.APP_BOOLEANS)), ('state', '=', 'installed'),
            ])
        }

    def _require_app(self, app):
        if app not in self._installed_apps():
            raise unittest.SkipTest(f'needs {app} installed')

    def _installed_boolean_keys(self):
        keys = set()
        for app in self._installed_apps():
            keys |= self.APP_BOOLEANS[app]
        return keys

    def _readable_key(self):
        # A boolean of an installed application: pmo.enabled first, as before.
        for app in ('liwan_pmo', 'liwan_hr', 'liwan_meetings', 'liwan_chat'):
            if app in self._installed_apps():
                return sorted(self.APP_BOOLEANS[app])[0]
        reason = 'needs an application installed'
        raise unittest.SkipTest(reason)

    def test_legacy_initializer_grants_installed_pillars_once(self):
        self.assertGreaterEqual(self.record.policy_revision, 1)
        self.assertEqual(self.record.status, 'active')
        self.assertFalse(self.record.valid_until)
        flags = self._installed_boolean_keys()
        for key in flags:
            self.assertTrue(self.record.features[key])
        self.assertIsNone(self.record.features['users.limit'])
        if 'liwan_pmo' in self._installed_apps():
            self.assertIsNone(self.record.features['projects.max_projects'])
        self.assertIsNone(self.record.features['storage.limit_mb'])
        # An application added later is granted too: its keys are extra.
        # Empty (unset) when no application is installed, as on the foundation alone.
        retained = set(self.record.retained_read_features or [])
        self.assertEqual(retained & self._release_boolean_keys(), flags)
        self.assertTrue(self._owned_by_later_applications(retained - flags))
        if self._installed_apps() == set(self.APP_BOOLEANS):
            self.assertEqual(retained & self._release_boolean_keys(), self._release_boolean_keys())
        first_revision = self.record.policy_revision
        self.record._liwan_initialize_legacy_policy(('liwan_pmo',))
        self.assertEqual(self.record.policy_revision, first_revision)
        if 'liwan_hr' in self._installed_apps():
            self.assertTrue(self.record.features['hr.enabled'])

    def test_legacy_missing_branch_preserves_feature_keys_and_input(self):
        legacy = {key: value for key, value in self.record.features.items()
                  if key != 'branches.extra_limit'}
        original = dict(legacy)
        cached = dict(self.record.features)
        cleaned = self.service._liwan_validate_features(legacy)
        self.assertEqual(cleaned, original)
        self.assertEqual(legacy, original)
        self.assertEqual(self.record.features, cached)
        self._operator().write({'features': legacy})
        self.record.invalidate_recordset(['features'])
        self.assertEqual(self.record.features, original)
        for key in ('users.limit', 'storage.limit_mb', self._readable_key()):
            with self.subTest(key=key), self.assertRaises(ValidationError):
                self.service._liwan_validate_features({k: v for k, v in legacy.items() if k != key})

    def test_branch_limit_values_remain_strict(self):
        for value in (True, False, 0.0, -1):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                self.service._liwan_validate_features({**self.record.features, 'branches.extra_limit': value})
        for value in (None, 0, 1):
            self.assertEqual(self.service._liwan_validate_features(
                {**self.record.features, 'branches.extra_limit': value},
            )['branches.extra_limit'], value)

    def test_customer_cannot_write_policy_fields(self):
        with self.assertRaises(AccessError):
            self.record.with_user(self.employee).write({'status': 'suspended'})
        with self.assertRaises(AccessError):
            self.record.write({'features': dict(self.record.features)})

    def test_unknown_and_invalid_feature_types_are_rejected(self):
        with self.assertRaises(ValidationError):
            self._operator().write({'features': {**self.record.features, 'unknown.enabled': True}})
        with self.assertRaises(ValidationError):
            self._operator().write({'features': {**self.record.features, self._readable_key(): 1}})
        with self.assertRaises(ValidationError):
            self._operator().write({'features': {**self.record.features, 'users.limit': -1}})
        with self.assertRaises(ValidationError):
            self._operator().write({'features': {**self.record.features, 'users.limit': True}})

    def test_withdrawn_feature_keeps_retained_read(self):
        self._require_app('liwan_meetings')
        self._operator().write({
            'features': {**self.record.features, 'meetings.enabled': False},
        })
        self.assertFalse(self.service.get('meetings.enabled'))
        self.assertIn('meetings.enabled', self.record.retained_read_features)
        self.service.require_read('meetings.enabled')
        with self.assertRaises(LiwanAccessRule) as error:
            self.service.require('meetings.enabled')
        self.assertEqual(error.exception.code, 'feature_not_included')
        self.assertEqual(error.exception.status, 403)

    def test_never_entitled_feature_is_not_readable(self):
        self._require_app('liwan_chat')
        self._operator().write({
            'features': {**self.record.features, 'chat.enabled': False},
            'retained_read_features': [
                key for key in self.record.retained_read_features if key != 'chat.enabled'
            ],
        })
        with self.assertRaises(LiwanAccessRule):
            self.service.require_read('chat.enabled')

    def test_expiry_clears_writes_but_keeps_reads(self):
        expiry = {'valid_until': datetime.now(timezone.utc).date() - timedelta(days=1)}
        if self.record.commercial_mode == 'non_saas':
            with self.assertRaises(ValidationError):
                self._operator().write(expiry)
            self.assertFalse(self.record.valid_until)
            self.assertEqual(self.service._liwan_effective_state(), 'active')
            self.service.require(self._readable_key())
            return
        self._operator().write(expiry)
        self.assertEqual(self.service._liwan_effective_state(), 'expired')
        key = self._readable_key()
        self.service.require_read(key)
        with self.assertRaises(LiwanAccessRule) as error:
            self.service.require(key)
        self.assertEqual(error.exception.code, 'tenant_read_only')

    def test_commercial_expiry_is_separate_from_the_classification_cutoff(self):
        if self.record.commercial_mode == 'non_saas':
            with self.assertRaises(ValidationError):
                self._operator().write({'commercial_valid_until': datetime.now(timezone.utc).date() + timedelta(days=1)})
            self.assertFalse(self.record.commercial_valid_until)
            return
        future = datetime.now(timezone.utc).date() + timedelta(days=3)
        self._operator().write({'commercial_valid_until': future})
        self.assertEqual(self.record.valid_until, False)
        self.assertEqual(self.service._liwan_effective_state(), 'active')
        self._operator().write({'commercial_valid_until': datetime.now(timezone.utc).date() - timedelta(days=1)})
        self.assertEqual(self.service._liwan_effective_state(), 'expired')
        self.service.require_read(self._readable_key())
        with self.assertRaises(LiwanAccessRule):
            self.service.require(self._readable_key())

    def test_xmlid_is_repaired_when_profile_row_survives(self):
        self.env['ir.model.data'].search([
            ('module', '=', 'liwan_platform'), ('name', '=', 'tenant_profile'),
        ]).unlink()
        repaired = self.tenant_profile._liwan_ensure_root_company()
        self.assertEqual(repaired, self.record)
        self.assertEqual(self.env.ref('liwan_platform.tenant_profile'), self.record)

    def test_registry_exposes_owned_keys_and_baseline_capabilities(self):
        apps = self._installed_apps()
        # Today's applications are exact; an application added later only adds
        # keys, and every key it adds belongs to an installed module.
        installed_modules = set(self.features._liwan_installed_module_ids())
        release = set(self.APP_BOOLEANS)
        module_map = set(self.features._liwan_module_map())
        self.assertEqual(module_map & release, apps)
        self.assertLessEqual(module_map, installed_modules | release)
        booleans = set(self.features._liwan_boolean_keys())
        self.assertEqual(booleans & self._release_boolean_keys(), self._installed_boolean_keys())
        self.assertTrue(self._owned_by_later_applications(booleans - self._release_boolean_keys()))
        limits = {'users.limit', 'storage.limit_mb', 'branches.extra_limit'}
        if 'liwan_pmo' in apps:
            limits.add('projects.max_projects')
        if 'liwan_inbox' in apps:
            limits |= {'inbox.channels', 'inbox.messages_out', 'inbox.campaign_recipients'}
        actual_limits = set(self.features._liwan_limit_keys())
        self.assertLessEqual(limits, actual_limits)
        if module_map <= release:
            self.assertEqual(actual_limits, limits)
        capability_map = self.env['liwan.access.service']._liwan_capability_map()
        self.assertTrue(set(capability_map) >= CAPABILITIES)
        release_map = {
            key: value for key, value in capability_map.items()
            if value['owner'] in self.RELEASE_CAPABILITY_OWNERS
        }
        # Capabilities may belong to foundations/shared services, not only
        # application modules in the feature registry's module map.
        installed_owners = set(self.env['ir.module.module'].search([('state', '=', 'installed')]).mapped('name'))
        for key, value in capability_map.items():
            self.assertTrue(value['owner'], key)
            if key not in release_map:
                self.assertIn(value['owner'], installed_owners, key)
        self.assertEqual(capability_map['settings.maintenance.manage']['owner'], 'liwan_platform')
        # 12 core capabilities (the VAT registration among them), plus 36 for HR (25, 6 payroll: its four keys, the audit reader
        # of owner decision D-7 and the finance mapping, and 5 for expense claims and custody), 9 for PMO (its finance reader
        # among them) and 4 for meetings (61), the fourth being meetings.settings.manage (#162). Document permissions belong
        # to the documents app.
        expected = 12 + 36 * ('liwan_hr' in apps) + 9 * ('liwan_pmo' in apps) + 4 * ('liwan_meetings' in apps)
        self.assertEqual(len(release_map), expected)
        if apps == set(self.APP_BOOLEANS):
            self.assertEqual(len(release_map), 61)
        self.assertNotIn('probe.inspect', capability_map)
        self.assertNotIn('probe.enabled', self.features._liwan_feature_map())

    def test_limit_null_is_unlimited_and_zero_is_closed(self):
        self.service.require_within_limit('users.limit', 1000)
        self._operator().write({'features': {**self.record.features, 'users.limit': 0}})
        with self.assertRaises(LiwanAccessRule) as error:
            self.service.require_within_limit('users.limit', 1)
        self.assertEqual(error.exception.details['reason'], 'limit')

    def _grow_registry(self, *extra):
        registry = type(self.features)
        definitions = registry._liwan_feature_definitions
        self.patch(registry, '_liwan_feature_definitions', lambda model: (*definitions(model), *extra))

    def test_closing_unlisted_keys_adds_only_closed_values_of_installed_apps(self):
        installed = self.features._liwan_installed_module_ids()
        if not installed:
            self.skipTest('needs an installed application')
        app = installed[0]
        self._grow_registry(
            {'key': 'zz_probe.enabled', 'type': 'boolean', 'owner': app, 'module': app},
            {'key': 'zz_probe.max_items', 'type': 'limit', 'owner': app, 'module': app},
            {'key': 'zz_probe.listed', 'type': 'limit', 'owner': app, 'module': app},
            {'key': 'zz_gone.enabled', 'type': 'boolean', 'owner': 'zz_not_installed', 'module': 'zz_not_installed'},
            {'key': 'zz_gone.max_items', 'type': 'limit', 'owner': 'zz_not_installed', 'module': 'zz_not_installed'},
        )
        given = {'users.limit': None, 'zz_probe.listed': 9}
        completed = self.service._liwan_close_unlisted_features(given)
        self.assertIs(completed['zz_probe.enabled'], False)
        self.assertEqual(completed['zz_probe.max_items'], 0)
        self.assertIs(type(completed['zz_probe.max_items']), int)
        self.assertEqual(completed['zz_probe.listed'], 9)  # a listed limit passes through
        self.assertIsNone(completed['users.limit'])
        self.assertNotIn('zz_gone.enabled', completed)  # an uninstalled app stays absent
        self.assertNotIn('zz_gone.max_items', completed)
        self.assertEqual(given, {'users.limit': None, 'zz_probe.listed': 9})
        # Every added key is a closed value: nothing is granted.
        for key in set(completed) - set(given):
            self.assertTrue(completed[key] is False or (type(completed[key]) is int and completed[key] == 0), key)

    def test_a_registered_limit_missing_from_the_payload_counts_as_zero(self):
        installed = self.features._liwan_installed_module_ids()
        if not installed:
            self.skipTest('needs an installed application')
        app = installed[0]
        self._grow_registry(
            {'key': 'zz_probe.max_items', 'type': 'limit', 'owner': app, 'module': app},
            {'key': 'zz_gone.max_items', 'type': 'limit', 'owner': 'zz_not_installed', 'module': 'zz_not_installed'},
        )
        self.assertNotIn('zz_probe.max_items', self.record.features)
        self.service.require_within_limit('zz_probe.max_items', 0)
        with self.assertRaises(LiwanAccessRule) as error:
            self.service.require_within_limit('zz_probe.max_items', 1)
        self.assertEqual(error.exception.details['limit_key'], 'zz_probe.max_items')
        # An uninstalled owner keeps the old behaviour: absent means no stored limit.
        self.service.require_within_limit('zz_gone.max_items', 1000)
        # A key that is not registered is still refused as before.
        with self.assertRaises(LiwanAccessRule) as error:
            self.service.require_within_limit('zz_unregistered.max_items', 0)
        self.assertEqual(error.exception.details['reason'], 'limit')
        # An explicit null stays unlimited.
        self._operator().write({'features': {**self.record.features, 'zz_probe.max_items': None}})
        self.service.require_within_limit('zz_probe.max_items', 1000)

    def test_a_missing_platform_limit_keeps_its_legacy_unlimited_meaning(self):
        features = dict(self.record.features)
        del features['storage.limit_mb']
        self.env.flush_all()
        self.env.cr.execute(
            'UPDATE liwan_tenant_profile SET features = %s WHERE id = %s',
            [Json(features), self.record.id],
        )
        self.record.invalidate_recordset()
        self.assertTrue(self.service._liwan_claim_storage(1))

    def _admin_role_probe(self):
        registry = self.features._liwan_feature_map()
        if 'pmo.enabled' not in registry or 'pmo_manager' not in self.env['liwan.access.service']._liwan_legacy_admin_roles():
            self.skipTest('needs liwan_pmo installed')
        closed = self.service._liwan_close_unlisted_features(
            {k: v for k, v in self.record.features.items() if k in ('users.limit', 'storage.limit_mb', 'branches.extra_limit')},
        )
        self._operator().write({'features': closed})
        before = self.service._liwan_entitled_admin_roles()
        self.assertNotIn('pmo_manager', before)
        self._operator().write({'features': {**closed, 'pmo.enabled': True}})
        return before

    def _assigned(self, user):
        return set(self.env['liwan.access.assignment'].search([
            ('user_id', '=', user.id), ('company_id', '=', self.record.root_company_id.id),
        ]).mapped('role_id.key'))

    def test_newly_opened_roles_go_to_the_enrolment_admin_only(self):
        before = self._admin_role_probe()
        other = new_test_user(self.env, login='other_internal', groups='liwan_core.group_employee')
        admin = new_test_user(self.env, login='enrolment_admin', groups='liwan_core.group_employee')
        granted = self._operator()._liwan_grant_opened_admin_roles('enrolment_admin', before)
        self.assertIn('pmo_manager', granted)
        self.assertIn('pmo_manager', self._assigned(admin))
        self.assertNotIn('pmo_manager', self._assigned(other))
        self.assertTrue(set(granted).isdisjoint(before))  # roles already open are not re-granted
        # Replays are idempotent and nothing is revoked when the app closes again.
        self._operator()._liwan_grant_opened_admin_roles('enrolment_admin', before)
        self.assertEqual(
            self.env['liwan.access.assignment'].search_count([
                ('user_id', '=', admin.id), ('role_id.key', '=', 'pmo_manager'),
            ]), 1,
        )
        self._operator().write({'features': self.service._liwan_close_unlisted_features(
            {k: v for k, v in self.record.features.items() if k in ('users.limit', 'storage.limit_mb', 'branches.extra_limit')},
        )})
        self.assertEqual(self._operator()._liwan_grant_opened_admin_roles('enrolment_admin', before), [])
        self.assertIn('pmo_manager', self._assigned(admin))

    def test_unregistered_domains_neither_open_nor_close_an_administrator_role(self):
        gate = 'zz_probe.enabled'
        app = 'liwan_platform'
        probe = {'key': gate, 'type': 'boolean', 'owner': app, 'module': app}
        registry = type(self.features)
        definitions = registry._liwan_feature_definitions
        self.patch(registry, '_liwan_feature_definitions', lambda model: (*definitions(model), probe))
        self.patch(
            type(self.env['liwan.access.service']), '_liwan_legacy_admin_roles',
            lambda model: ['zz_probe_role'],
        )
        permissions = self.env['liwan.access.permission']
        gated, ungated = (
            permissions.create({
                'key': f'{domain}.items.read', 'domain': domain, 'resource': 'items', 'action': 'read',
                'name_ar': domain, 'description_ar': domain, 'group_xmlid': 'liwan_core.group_employee',
            })
            for domain in ('zz_probe', 'zz_shared')
        )
        role = self.env['liwan.access.role'].create({
            'key': 'zz_probe_role', 'name_ar': 'zz probe role', 'permission_ids': [(6, 0, (gated | ungated).ids)],
        })
        self.patch(type(self.service), '_liwan_features_payload', lambda model: {gate: False})
        self.assertNotIn('zz_probe_role', self.service._liwan_entitled_admin_roles())
        self.patch(type(self.service), '_liwan_features_payload', lambda model: {gate: True})
        self.assertIn('zz_probe_role', self.service._liwan_entitled_admin_roles())
        role.permission_ids = ungated  # only an ungated domain: nothing closes it, not even the gate being off
        self.patch(type(self.service), '_liwan_features_payload', lambda model: {gate: False})
        self.assertIn('zz_probe_role', self.service._liwan_entitled_admin_roles())

    def test_the_first_administrator_is_always_an_employee_too(self):
        minimal = {k: v for k, v in self.record.features.items() if k in ('users.limit', 'storage.limit_mb', 'branches.extra_limit')}
        self._operator().write({'features': self.service._liwan_close_unlisted_features(minimal)})
        keys = self.service._liwan_entitled_admin_roles()
        self.assertEqual((keys.count('employee'), keys.count('system_admin')), (1, 1))

    def _listing_probe(self):
        """Two gated domains and an ungated one, with a permission in each; returns the permissions by domain."""
        app = 'liwan_platform'
        probes = tuple(
            {'key': f'{domain}.enabled', 'type': 'boolean', 'owner': app, 'module': app} for domain in ('zz_one', 'zz_two')
        )
        registry = type(self.features)
        definitions = registry._liwan_feature_definitions
        self.patch(registry, '_liwan_feature_definitions', lambda model: (*definitions(model), *probes))
        return {
            domain: self.env['liwan.access.permission'].create({
                'key': f'{domain}.items.read', 'domain': domain, 'resource': 'items', 'action': 'read',
                'name_ar': domain, 'description_ar': domain, 'group_xmlid': 'liwan_core.group_employee',
                'custom_role_allowed': True,
            })
            for domain in ('zz_one', 'zz_two', 'zz_shared')
        }

    def _grant(self, *domains):
        payload = {f'{domain}.enabled': domain in domains for domain in ('zz_one', 'zz_two')}
        self.patch(type(self.service), '_liwan_features_payload', lambda model: payload)

    def test_a_role_is_listed_when_the_policy_opens_one_of_its_applications(self):
        permissions = self._listing_probe()

        def role(key, *domains, **values):
            return self.env['liwan.access.role'].create({
                'key': key, 'name_ar': key, 'type': 'built_in',
                'permission_ids': [(6, 0, [permissions[domain].id for domain in domains])], **values,
            })

        one = role('zz_one_role', 'zz_one')
        both = role('zz_both_role', 'zz_one', 'zz_two')
        mixed = role('zz_mixed_role', 'zz_one', 'zz_shared')
        shared = role('zz_shared_role', 'zz_shared')
        disabled = role('zz_disabled_role', 'zz_one', active=False)
        custom = role('zz_custom_role', 'zz_one', type='custom', company_id=self.record.root_company_id.id)
        probes = one | both | mixed | shared | disabled | custom
        always = self.env.ref('liwan_core.role_employee') | self.env.ref('liwan_core.role_system_admin')
        for granted, unlisted in (
            ((), one | both | mixed | disabled),
            (('zz_two',), one | mixed | disabled),
            (('zz_one',), self.env['liwan.access.role']),
        ):
            with self.subTest(granted=granted):
                self._grant(*granted)
                hidden = self.service._liwan_unlisted_roles()
                self.assertEqual(hidden & probes, unlisted)
                self.assertFalse(hidden & always)

    def test_a_permission_is_listed_when_the_policy_opens_its_application(self):
        probes = self.env['liwan.access.permission'].union(*self._listing_probe().values())
        for granted, listed in (((), {'zz_shared'}), (('zz_two',), {'zz_shared', 'zz_two'})):
            with self.subTest(granted=granted):
                self._grant(*granted)
                self.assertEqual(set((self.service._liwan_listed_permissions() & probes).mapped('domain')), listed)

    def test_a_feature_kept_for_reading_only_lists_no_role_or_permission(self):
        permissions = self._listing_probe()
        role = self.env['liwan.access.role'].create({
            'key': 'zz_retained_role', 'name_ar': 'zz retained', 'type': 'built_in',
            'permission_ids': [(6, 0, permissions['zz_one'].ids)],
        })
        self._grant()
        self.patch(type(self.service), '_liwan_retained', lambda model, profile=None: ('zz_one.enabled',))
        self.assertIn(role, self.service._liwan_unlisted_roles())
        self.assertNotIn(permissions['zz_one'], self.service._liwan_listed_permissions())

    def test_no_login_or_unusable_login_grants_nothing(self):
        before = self._admin_role_probe()
        inactive = new_test_user(self.env, login='inactive_admin', groups='liwan_core.group_employee')
        inactive.active = False
        portal = new_test_user(self.env, login='portal_admin', groups='base.group_portal')
        with self.assertLogs('odoo.addons.liwan_platform.models.tenant_profile', level='INFO'):
            self.assertEqual(self._operator()._liwan_grant_opened_admin_roles(None, before), [])
        for login in ('inactive_admin', 'portal_admin', 'nobody_here'):
            self.assertEqual(self._operator()._liwan_grant_opened_admin_roles(login, before), [], login)
        self.assertNotIn('pmo_manager', self._assigned(inactive))
        self.assertNotIn('pmo_manager', self._assigned(portal))

    def test_granting_roles_needs_the_operator(self):
        with self.assertRaises(AccessError):
            self.record._liwan_grant_opened_admin_roles('enrolment_admin', [])
