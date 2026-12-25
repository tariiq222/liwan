# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""What every settings page with an approval setting promises about the vendor support account.

An application's test class takes ``SupportSettingsMixin`` before its own ``HttpCase`` fixture and names its settings; the
rules themselves are the same for all of them.
"""
from odoo.exceptions import AccessError
from odoo.fields import Command
from odoo.tests import new_test_user

from odoo.addons.liwan_core.models.access_service import (
    SUPPORT_APPROVAL_REFUSAL,
    LiwanAccessRule,
)
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

PASSWORD = 'support_settings_pass_123'
AUDIT_ACTION = 'support.approval_settings_changed'


def allow_support_approvals(env, allowed=True):
    """The customer's switch: whether vendor support may change approval settings."""
    env['liwan.access.service']._liwan_policy_company().liwan_support_approval_settings = allowed
    env.flush_all()


def open_support_access(env):
    env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True}).write({'support_access_enabled': True})


class SupportApprovalAsserts:
    """How a refused approval setting looks from the outside and from the ORM."""

    def assert_approval_refused(self, response, label=None):
        body = response.json()
        self.assertEqual(
            (response.status_code, body.get('code'), body.get('message')), (403, 'forbidden', SUPPORT_APPROVAL_REFUSAL), label,
        )

    def assert_approval_refused_in_orm(self, call, label=None):
        with self.assertRaises(LiwanAccessRule, msg=label) as caught:
            call()
        self.assertEqual(
            (caught.exception.code, caught.exception.message), ('forbidden', SUPPORT_APPROVAL_REFUSAL), label,
        )

    def support_entries(self):
        return self.env['liwan.access.audit'].search([('action', '=', AUDIT_ACTION)])


class SupportSettingsMixin(SupportApprovalAsserts):
    settings_path = None
    settings_model = None
    manage_capability = None
    # ``{key: another value}``: an API key is the field of the same name.
    protected_settings = {}
    open_settings = {}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        open_support_access(cls.env)
        company = cls.env.company

        def member(login, groups):
            return new_test_user(
                cls.env, login=login, password=PASSWORD, groups=groups, company_id=company.id,
                company_ids=[Command.set(company.ids)],
            )
        cls.settings_support = member('settings_support', 'liwan_core.group_vendor_support')
        cls.settings_manager = member('settings_manager', 'liwan_core.group_employee')
        permissions = cls.env['liwan.access.permission'].search([('key', '=', cls.manage_capability)])
        while missing := permissions.dependency_ids - permissions:
            permissions |= missing
        role = cls.env['liwan.access.role'].create({
            'name_ar': 'مدير الإعدادات', 'type': 'custom', 'company_id': company.id,
            'permission_ids': [Command.set(permissions.ids)],
        })
        cls.env['liwan.access.service']._liwan_replace_assignments(
            cls.settings_manager, [{'role_id': role.id, 'company_id': company.id}],
        )

    def stored_settings(self):
        """The settings record, made with its defaults where the application makes it on the first save."""
        self.env.invalidate_all()
        model = self.env[self.settings_model]
        return model._liwan_current() or model.create({'company_id': self.env.company.id})

    def settings_state(self):
        response = self.api('GET', self.settings_path)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def settings_body(self, values, state):
        """The PATCH body that sends VALUES over the read STATE."""
        return {**values, 'revision': state['revision']}

    def settings_vals(self, record, values):
        """The ORM values of the same change of RECORD."""
        return values

    def save_settings(self, user, values):
        self.authenticate(user.login, PASSWORD)
        return self.api('PATCH', self.settings_path, self.settings_body(values, self.settings_state()))

    def stored_values(self, names):
        record = self.stored_settings()
        return {name: record[name] for name in names}

    def test_support_changes_no_protected_setting_while_the_switch_is_off(self):
        everything = {**self.protected_settings, **self.open_settings}
        before = self.stored_values(everything)
        for name, value in self.protected_settings.items():
            self.assertNotEqual(before[name], value, 'the test must change the setting')
            with self.subTest(setting=name, path='route'):
                # The harmless settings of the same form are not saved either.
                self.assert_approval_refused(self.save_settings(self.settings_support, {**self.open_settings, name: value}))
            for su in (False, True):
                record = self.stored_settings().with_env(self.env(user=self.settings_support.id, su=su))
                with self.subTest(setting=name, path='orm', sudo=su):
                    self.assert_approval_refused_in_orm(lambda: record.write(self.settings_vals(record, {name: value})))
        self.assertEqual(self.stored_values(everything), before)
        self.assertFalse(self.support_entries())

    def test_support_deletes_no_stored_protected_setting(self):
        """Without the row the application falls back to its defaults, or makes the row again with them."""
        record = self.stored_settings()
        record.write(self.protected_settings)
        self.assert_approval_refused_in_orm(record.with_env(self.env(user=self.settings_support.id, su=True)).unlink)
        self.assertEqual(self.stored_values(self.protected_settings), self.protected_settings)
        self.assertFalse(self.support_entries())

    def test_support_moves_no_settings_row_to_another_company(self):
        """The company it leaves would fall back to the defaults. A row of the whole tenant has no company to leave."""
        record = self.stored_settings()
        for name in {'company_id'} & set(record._fields):
            record.write(self.protected_settings)
            other = self.env['res.company'].create({'name': 'Takes the settings'})
            self.env.flush_all()
            as_support = record.with_user(self.settings_support)
            # Without sudo the settings model itself may refuse the write first.
            with self.assertRaises(AccessError):
                as_support.write(self.settings_vals(as_support, {name: other.id}))
            self.assert_approval_refused_in_orm(lambda: as_support.sudo().write({name: other.id}))
            self.env.invalidate_all()
            self.assertEqual(record[name], self.env.company)
        self.assertFalse(self.support_entries())

    def test_support_still_saves_the_other_settings(self):
        protected = self.stored_values(self.protected_settings)
        # The form sends the protected ones back as it read them.
        response = self.save_settings(self.settings_support, {**protected, **self.open_settings})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.stored_values(self.open_settings), self.open_settings)
        self.assertEqual(self.stored_values(protected), protected)
        self.assertFalse(self.support_entries())

    def test_support_changes_a_protected_setting_while_the_switch_is_on(self):
        allow_support_approvals(self.env)
        before = self.stored_values(self.protected_settings)
        response = self.save_settings(self.settings_support, self.protected_settings)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.stored_values(self.protected_settings), self.protected_settings)
        entry = self.support_entries()
        self.assertEqual((len(entry), entry.actor_id), (1, self.settings_support))
        self.assertEqual((entry.before['values'], entry.after['values']), (before, self.protected_settings))

    def test_the_manager_is_unaffected(self):
        response = self.save_settings(self.settings_manager, {**self.protected_settings, **self.open_settings})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.stored_values(self.protected_settings), self.protected_settings)
        self.assertFalse(self.support_entries())

    def test_support_reads_the_settings(self):
        self.authenticate(self.settings_support.login, PASSWORD)
        self.settings_state()
