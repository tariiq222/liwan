# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest import mock

from odoo.fields import Command
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule


def undeclared_sign_in_stores(env):
    """The tables of the stock sign-in modules (``auth_*``) that the account fence would miss."""
    return sorted(
        name for name in env.registry
        if (env[name]._original_module or '').startswith('auth_') and not env[name]._abstract
        # A wizard or a counter kept for minutes changes an account only through the models that declare.
        and not env[name]._transient
        and env[name]._liwan_account_fields is None and not (env[name]._liwan_account_exempt or '').strip()
    )


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestSupportSignInKeys(TransactionCase):
    """Vendor support changes no sign-in key (passkey) of another person; its holder and an administrator still do."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.support = new_test_user(cls.env, login='keys_support', groups='liwan_core.group_vendor_support')
        cls.person = new_test_user(cls.env, login='keys_person', groups='base.group_user')
        cls.admin = new_test_user(cls.env, login='keys_admin', groups='base.group_user,base.group_erp_manager')
        cls.key = cls.key_of(cls.person, 'person key')

    @classmethod
    def key_of(cls, user, name):
        """A passkey of USER; its public key (raw SQL in the stock ceremony) stays empty."""
        return cls.env['auth.passkey.key'].with_user(user).sudo().create({
            'name': name, 'credential_identifier': name,
        }).with_env(cls.env)

    def assert_refused(self, call):
        with self.assertRaises(LiwanAccessRule) as caught:
            call()
        self.assertEqual((caught.exception.code, caught.exception.status), ('forbidden', 403))

    def keys(self):
        self.env.flush_all()
        self.env.cr.execute('SELECT * FROM auth_passkey_key ORDER BY id')
        return self.env.cr.dictfetchall()

    def test_every_store_of_the_stock_sign_in_modules_is_declared_or_exempt(self):
        self.assertFalse(
            undeclared_sign_in_stores(self.env),
            'Set _liwan_account_fields on the model, or _liwan_account_exempt with the reason (liwan_core/README.md).',
        )
        with mock.patch.object(type(self.env['auth.passkey.key']), '_liwan_account_fields', None):
            self.assertEqual(undeclared_sign_in_stores(self.env), ['auth.passkey.key'])

    def test_support_changes_no_key_of_another_person(self):
        own = self.key_of(self.support, 'support key')
        values = {'name': 'planted', 'credential_identifier': 'planted'}
        before = self.keys()
        for su in (False, True):
            env = self.env(user=self.support.id, su=su)
            key, person = self.key.with_env(env), self.person.with_env(env)
            for label, call in (
                ('create', lambda: person.write({'auth_passkey_key_ids': [Command.create(values)]})),
                ('rename', lambda: key.write({'name': 'renamed'})),
                ('replace', lambda: key.write({'credential_identifier': 'replaced'})),
                ('hand over', lambda: own.with_env(env).write({'create_uid': self.person.id})),
                ('unlink', key.unlink),
                ('unlink through the account', lambda: person.write({'auth_passkey_key_ids': [Command.delete(key.id)]})),
            ):
                with self.subTest(refused=label, sudo=su):
                    self.assert_refused(call)
                    self.assertEqual(self.keys(), before)

    def test_a_key_support_creates_is_its_own(self):
        """Stock drops a given ``create_uid``, so a direct create plants nothing on another person."""
        key = self.env['auth.passkey.key'].with_user(self.support).sudo().create({
            'name': 'planted', 'credential_identifier': 'planted', 'create_uid': self.person.id,
        })
        self.assertEqual(key.create_uid, self.support)
        self.assertEqual(self.person.auth_passkey_key_ids, self.key)
        key.write({'name': 'renamed'})
        key.unlink()
        self.assertFalse(key.exists())

    def test_the_holder_and_an_administrator_manage_keys_as_stock_allows(self):
        self.key.with_user(self.person).write({'name': 'renamed by its holder'})
        self.assertEqual(self.key.name, 'renamed by its holder')
        # The stock way to delete one's own key (``action_delete_passkey``).
        self.env(user=self.person.id).user.write({'auth_passkey_key_ids': [Command.delete(self.key.id)]})
        self.assertFalse(self.key.exists())
        other = self.key_of(self.person, 'second key')
        other.with_user(self.admin).unlink()
        self.assertFalse(other.exists())
