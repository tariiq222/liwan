# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import datetime

from odoo import Command
from odoo.exceptions import AccessDenied
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_ai.models import consent_text
from odoo.addons.liwan_ai.models.access_service import AI_SETTINGS_MANAGE
from odoo.addons.liwan_api.tests.common import LiwanApiCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

SUPPORT_PASSWORD = 'ai_support_live_pass_123'
ADMIN_PASSWORD = 'ai_support_admin_pass_123'
SUPPORT_CODE = 'support_cannot_decide'
SIGNATURE = {'text_version': consent_text.CONSENT_VERSION, 'text_hash': consent_text.CONSENT_TEXT_HASH}
CONSENT = '/api/v1/ai/consent'
REVOKE = '/api/v1/ai/consent/revoke'
SETTINGS = '/api/v1/ai/settings'
AUTHORIZE = '/api/v1/ai/config/authorize'
COMPANY_MEMORY = '/api/v1/ai/company-memory/authorize'


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestAiVendorSupport(LiwanApiCase):
    """Vendor support administers the AI settings while the tenant keeps support access on, and decides nothing for it."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.tenant_profile = cls.env.ref('liwan_platform.tenant_profile')
        cls.write_profile(support_access_enabled=True, features={**cls.tenant_profile.features, 'ai.enabled': True})
        cls.support = new_test_user(
            cls.env, login='ai_support_live', password=SUPPORT_PASSWORD, groups='liwan_core.group_vendor_support',
            company_id=cls.company.id, company_ids=[Command.set(cls.company.ids)],
        )
        cls.admin = new_test_user(
            cls.env, login='ai_support_admin', password=ADMIN_PASSWORD, groups='liwan_core.group_employee',
        )
        cls.env['liwan.access.service']._liwan_replace_assignments(cls.admin, [
            {'role_id': cls.env.ref('liwan_core.role_system_admin').id, 'company_id': cls.company.id},
        ])

    @classmethod
    def write_profile(cls, **values):
        cls.tenant_profile.with_context(**{OPERATOR_CONTEXT: True}).write(values)

    def as_support(self):
        self.authenticate(self.support.login, SUPPORT_PASSWORD)

    def as_admin(self):
        self.authenticate(self.admin.login, ADMIN_PASSWORD)

    def consent_values(self):
        return {'user_id': self.admin.id, 'signed_at': datetime(2026, 12, 1), **SIGNATURE}

    def refused(self, method, path, payload=None):
        response = self.api(method, path, payload)
        self.assertEqual((response.status_code, response.json()['code']), (403, SUPPORT_CODE), response.text)

    def refused_in_sudo(self, operation):
        with self.assertRaises(LiwanAccessRule) as caught:
            operation()
        self.assertEqual((caught.exception.status, caught.exception.code), (403, SUPPORT_CODE))

    def test_support_holds_the_settings_key_alone(self):
        service = self.env['liwan.access.service']
        owned = {key for key, item in service._liwan_capability_map().items() if item['owner'] == 'liwan_ai'}
        self.assertEqual(service._liwan_capability_keys(self.support) & owned, {AI_SETTINGS_MANAGE})

    def test_the_group_implies_the_settings_group_alone(self):
        implied = self.env.ref('liwan_core.group_vendor_support').implied_ids.get_external_id().values()
        self.assertEqual({xmlid for xmlid in implied if xmlid.startswith('liwan_ai.')}, {'liwan_ai.group_cap_ai_settings_manage'})
        self.assertFalse(self.support.has_group('liwan_ai.group_cap_ai_use'))

    def test_support_changes_the_settings_and_an_agent(self):
        self.as_support()
        current = self.api('GET', SETTINGS).json()
        saved = self.api('PATCH', SETTINGS, {'input_tokens_per_run': 50_000, 'revision': current['revision']})
        self.assertEqual((saved.status_code, saved.json()['input_tokens_per_run']), (200, 50_000), saved.text)
        for path in ('/api/v1/ai/monitoring', '/api/v1/ai/agents', COMPANY_MEMORY):
            self.assertEqual(self.api('GET', path).status_code, 200, path)

    def test_support_does_not_use_the_assistant(self):
        self.as_support()
        self.assertEqual(self.api('GET', '/api/v1/ai/setup/settings').status_code, 403)

    def test_support_does_not_sign_the_acknowledgement(self):
        Consent = self.env['liwan.ai.consent']
        self.as_support()
        self.refused('POST', CONSENT, SIGNATURE)
        self.refused_in_sudo(lambda: Consent.with_user(self.support).sudo().create(self.consent_values()))
        self.assertFalse(Consent._liwan_valid_all())
        self.as_admin()
        signed = self.api('POST', CONSENT, SIGNATURE)
        self.assertEqual(signed.status_code, 200, signed.text)
        self.assertEqual(Consent._liwan_valid().user_id, self.admin)

    def test_support_does_not_withdraw_the_acknowledgement(self):
        consent = self.env['liwan.ai.consent'].create(self.consent_values())
        self.as_support()
        self.refused('POST', REVOKE)
        self.refused_in_sudo(lambda: consent.with_user(self.support).sudo().write({
            'revoked_at': datetime(2026, 12, 2), 'revoked_by_id': self.admin.id,
        }))
        self.assertFalse(consent.revoked_at)
        # The tenant's own withdrawal keeps working while the tenant is read-only; support stays refused there too.
        self.write_profile(status='suspended', suspension_reason='non_payment')
        self.refused('POST', REVOKE)
        self.as_admin()
        withdrawn = self.api('POST', REVOKE)
        self.assertEqual(withdrawn.status_code, 200, withdrawn.text)
        consent.invalidate_recordset()
        self.assertEqual(consent.revoked_by_id, self.admin)

    def test_support_does_not_choose_the_provider(self):
        settings = self.env['liwan.ai.settings']._liwan_current()
        self.assertEqual(settings.provider_mode, 'platform')
        for current, other in (('platform', 'tenant_key'), ('tenant_key', 'platform')):
            with self.subTest(current=current):
                settings.provider_mode = current
                self.as_support()
                revision = settings.revision
                self.refused('PATCH', SETTINGS, {'provider_mode': other, 'input_tokens_per_run': 60_000, 'revision': revision})
                self.refused_in_sudo(lambda other=other: settings.with_user(self.support).sudo().write({'provider_mode': other}))
                settings.invalidate_recordset()
                self.assertEqual((settings.provider_mode, settings.revision), (current, revision))
                self.assertNotEqual(settings.input_tokens_per_run, 60_000)
                # A form that sends the provider back as it read it changes nothing about it.
                resent = self.api('PATCH', SETTINGS, {'provider_mode': current, 'input_tokens_per_run': 50_000, 'revision': revision})
                self.assertEqual((resent.status_code, resent.json()['input_tokens_per_run']), (200, 50_000), resent.text)
                self.as_admin()
                chosen = self.api('PATCH', SETTINGS, {'provider_mode': other, 'revision': revision + 1})
                self.assertEqual((chosen.status_code, chosen.json()['provider_mode']), (200, other), chosen.text)
                settings.invalidate_recordset()

    def test_support_changes_the_retention_and_never_the_provider_key(self):
        self.as_support()
        self.refused('POST', AUTHORIZE, {'part': 'key'})
        self.assertEqual(self.api('POST', AUTHORIZE, {'part': 'retention'}).json(), {'ok': True})
        self.as_admin()
        for part in ('key', 'retention'):
            self.assertEqual(self.api('POST', AUTHORIZE, {'part': part}).json(), {'ok': True}, part)

    def test_support_reads_the_company_notes_and_decides_none(self):
        self.as_support()
        self.assertEqual(self.api('GET', COMPANY_MEMORY).json(), {'company_id': self.company.id})
        self.refused('POST', COMPANY_MEMORY)
        self.as_admin()
        self.assertEqual(self.api('POST', COMPANY_MEMORY).json(), {'company_id': self.company.id})

    def test_support_is_not_counted_among_the_users_without_a_role(self):
        readiness = self.env['liwan.ai.readiness'].with_user(self.admin)
        before = readiness._liwan_ai_user_items()
        new_test_user(self.env, login='ai_support_second', groups='liwan_core.group_vendor_support')
        self.assertEqual(readiness._liwan_ai_user_items(), before)
        new_test_user(self.env, login='ai_support_roleless', groups='base.group_user')
        self.assertNotEqual(readiness._liwan_ai_user_items(), before)

    def test_support_creates_a_branch_and_the_machine_accounts_join_it(self):
        self.write_profile(features={**self.tenant_profile.features, 'branches.extra_limit': 1})
        # Fixture-only conversion; production ORM conversion is deliberately forbidden.
        self.env.cr.execute(
            "UPDATE liwan_tenant_profile SET commercial_mode='non_saas', entitlement_source='local_policy', valid_until=NULL WHERE id=%s",
            [self.tenant_profile.id],
        )
        self.tenant_profile.invalidate_recordset()
        self.as_support()
        created = self.api('POST', '/api/v1/admin/branches', {'name': 'Support branch'})
        self.assertEqual(created.status_code, 200, created.text)
        for xmlid in ('liwan_ai.user_ai_indexer', 'liwan_ai.user_ai_usage'):
            account = self.env.ref(xmlid)
            account.invalidate_recordset()
            self.assertIn(created.json()['id'], account.company_ids.ids, xmlid)

    def test_without_support_access_the_login_is_refused(self):
        self.write_profile(support_access_enabled=False)
        with self.assertRaises(AccessDenied):
            self.as_support()

    def test_every_approval_field_is_a_field(self):
        for name in ('liwan.ai.settings', 'liwan.ai.tool.setting', 'liwan.ai.agent.setting'):
            model = self.env[name]
            self.assertTrue(model._liwan_approval_fields, name)
            self.assertLessEqual(model._liwan_approval_fields, set(model._fields), name)
