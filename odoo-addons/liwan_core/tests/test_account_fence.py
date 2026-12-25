# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest import mock

from odoo import api
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_core.models.account_fence import ALL_FIELDS, LiwanAccountFence
from odoo.addons.liwan_core.models.approval_fence import LiwanApprovalFence

FAMILIES = ('liwan.access.', 'liwan.login.', 'liwan.account.')
# The relation tables that say who is in which group and company, what a group implies and what a role grants.
IDENTITY_RELATIONS = {
    'res_groups_users_rel', 'res_company_users_rel', 'res_groups_implied_rel', 'liwan_access_role_permission_rel',
    'rule_group_rel',
}
# The models known to hold account identity: the census above sees only the families and relation tables it names.
DECLARING_MODELS = (
    'ir.model.access', 'ir.rule', 'liwan.access.assignment', 'liwan.access.branch.rule', 'liwan.access.branch.strict',
    'liwan.access.permission', 'liwan.access.role', 'liwan.account.token', 'liwan.login.code', 'liwan.login.device',
    'res.company', 'res.groups', 'res.partner', 'res.users', 'res.users.apikeys', 'res.users.deletion',
)


def undeclared(env):
    """What the registry stores of accounts and roles without saying so: the models and fields the fence would miss."""
    missing = []
    for name in env.registry:
        model = env[name]
        if model._abstract:
            continue
        declared = model._liwan_account_fields
        if declared is ALL_FIELDS:
            continue
        if declared is None and name.startswith(FAMILIES) and not (model._liwan_account_exempt or '').strip():
            missing.append(name)
        missing.extend(
            f'{name}.{field.name}' for field in model._fields.values()
            if field.type == 'many2many' and field.store and field.relation in IDENTITY_RELATIONS
            and field.name not in (declared or ())
        )
    return sorted(missing)


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestAccountFence(TransactionCase):
    """What the fence covers and what it costs; what it refuses is in ``test_support_account_administration``."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.support = new_test_user(cls.env, login='fence_support', groups='liwan_core.group_vendor_support')

    def test_every_store_of_accounts_and_roles_is_declared_or_exempt_with_a_reason(self):
        self.assertFalse(
            undeclared(self.env),
            'Set _liwan_account_fields on the model, or _liwan_account_exempt with the reason (liwan_core/README.md).',
        )

    def test_every_known_store_of_identity_declares(self):
        for name in DECLARING_MODELS:
            with self.subTest(model=name):
                self.assertIsNotNone(self.env[name]._liwan_account_fields)

    def test_the_census_reports_a_model_that_stops_declaring(self):
        for name, reported in (
            ('liwan.access.assignment', ['liwan.access.assignment']),
            ('liwan.access.role', ['liwan.access.role', 'liwan.access.role.permission_ids']),
            ('res.users', ['res.users.company_ids', 'res.users.group_ids']),
            ('res.groups', [
                'res.groups.implied_by_ids', 'res.groups.implied_ids', 'res.groups.rule_groups', 'res.groups.user_ids',
            ]),
            ('res.company', ['res.company.user_ids']),
        ):
            with self.subTest(model=name), mock.patch.object(type(self.env[name]), '_liwan_account_fields', None):
                self.assertEqual(undeclared(self.env), reported)
        with mock.patch.object(type(self.env['liwan.access.audit']), '_liwan_account_exempt', ' '):
            self.assertEqual(undeclared(self.env), ['liwan.access.audit'])

    def test_a_declaration_names_real_fields_and_is_no_exemption(self):
        for name in self.env.registry:
            model = self.env[name]
            declared = model._liwan_account_fields
            if declared is None:
                continue
            with self.subTest(model=name):
                self.assertFalse(model._liwan_account_exempt)
                if declared is not ALL_FIELDS:
                    self.assertLessEqual(declared, set(model._fields))
                if model._liwan_account_owner:
                    self.assertEqual(model._fields[model._liwan_account_owner].comodel_name, 'res.users')

    def test_a_model_that_declares_nothing_pays_no_query(self):
        Category = self.env['res.partner.category'].with_user(self.support).sudo()
        self.assertIsNone(Category._liwan_account_fields)
        self.assertIsNone(Category._liwan_approval_fields)

        def queries(label):
            """The queries of one create, write and delete, flushed."""
            self.env.flush_all()
            start = self.env.cr.sql_log_count
            category = Category.create({'name': f'Fence {label}'})
            category.flush_recordset()
            category.write({'name': f'Fence {label} renamed'})
            category.flush_recordset()
            category.unlink()
            return self.env.cr.sql_log_count - start

        # The first runs fill the access caches.
        for label in ('warm', 'warmer'):
            queries(label)
        asked = AssertionError('asked')
        with (
            mock.patch.object(LiwanAccountFence, '_liwan_fence_accounts', side_effect=asked),
            mock.patch.object(LiwanApprovalFence, '_liwan_fence_approvals', side_effect=asked),
        ):
            fenced = queries('fenced')
        with mock.patch.multiple(
            LiwanAccountFence,
            create=api.model_create_multi(lambda model, vals_list: super(LiwanAccountFence, model).create(vals_list)),
            write=lambda model, vals: super(LiwanAccountFence, model).write(vals),
            unlink=lambda model: super(LiwanAccountFence, model).unlink(),
        ):
            stock = queries('stock')
        self.assertGreater(stock, 0)
        self.assertEqual(fenced, stock)

    def test_a_declaring_model_compares_values_for_support_alone(self):
        contact = self.env['res.partner'].create({'name': 'Contact', 'email': 'contact@example.com'})
        person = new_test_user(self.env, login='fence_person', groups='base.group_user')
        compared = mock.patch.object(LiwanAccountFence, '_liwan_declared_changes', side_effect=AssertionError('compared'))
        with compared:
            contact.write({'email': 'system@example.com'})
            contact.with_user(person).sudo().write({'email': 'person@example.com'})
            with self.assertRaisesRegex(AssertionError, 'compared'):
                contact.with_user(self.support).sudo().write({'email': 'support@example.com'})
