# Part of Odoo. See LICENSE file for full copyright and licensing details.
from contextlib import closing
from unittest import mock

from odoo.fields import Command
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.base.models.ir_filters import IrFilters
from odoo.addons.liwan_core.models.access_service import (
    SUPPORT_APPROVAL_REFUSAL,
    LiwanAccessRule,
)
from odoo.addons.liwan_core.models.account_fence import ALL_FIELDS, LiwanAccountFence

ACTION = 'support.approval_settings_changed'
PROBE = 'ir.filters'


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestApprovalFence(TransactionCase):
    """The fence itself, on a stock model that plays an approval setting; each application tests its own fields."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.support = new_test_user(cls.env, login='approvals_support', groups='liwan_core.group_vendor_support')
        cls.person = new_test_user(cls.env, login='approvals_person', groups='base.group_user')
        cls.setting = cls.env[PROBE].create({
            'name': 'Limit', 'model_id': 'res.partner', 'domain': '[]', 'user_ids': [Command.set(cls.person.ids)],
        })

    def setUp(self):
        super().setUp()
        self.declare({'name', 'is_default', 'user_ids', 'domain'})

    def declare(self, names, model_class=None):
        names = names if names is ALL_FIELDS else frozenset(names)
        # A class of a stock addon does not carry the attribute itself: it inherits it only through the registry class.
        self.startPatcher(mock.patch.object(
            model_class or type(self.env[PROBE]), '_liwan_approval_fields', names, create=True,
        ))

    def allow(self, allowed=True):
        self.company.liwan_support_approval_settings = allowed

    def env_of(self, user, su=True):
        return self.env(user=user.id, su=su)

    def as_support(self, record, su=True):
        return record.with_env(self.env_of(self.support, su))

    def entries(self):
        return self.env['liwan.access.audit'].search([('action', '=', ACTION)], order='id')

    def assert_refused(self, call):
        with self.assertRaises(LiwanAccessRule) as caught:
            call()
        refusal = caught.exception
        self.assertEqual((refusal.code, refusal.status, refusal.message), ('forbidden', 403, SUPPORT_APPROVAL_REFUSAL))

    def test_support_writes_no_declared_value_also_under_sudo(self):
        for su in (False, True):
            setting = self.as_support(self.setting, su)
            for label, call in (
                ('scalar', lambda: setting.write({'name': 'Other'})),
                ('relation', lambda: setting.write({'user_ids': [Command.clear()]})),
                ('among other values', lambda: setting.write({'sort': '["name"]', 'is_default': True})),
                ('create', lambda: setting.create({'name': 'New', 'model_id': 'res.partner'})),
                ('delete', setting.unlink),
            ):
                with self.subTest(refused=label, sudo=su):
                    self.assert_refused(call)
        self.assertEqual(self.setting.name, 'Limit')
        self.assertFalse(self.entries())

    def test_support_writes_what_nobody_declared(self):
        self.as_support(self.setting).write({'sort': '["name"]'})
        self.assertEqual(self.setting.sort, '["name"]')

    def test_the_same_value_written_back_is_no_change(self):
        self.as_support(self.setting).write({
            'name': 'Limit', 'is_default': False, 'domain': '[]', 'user_ids': [Command.set(self.person.ids)],
        })
        self.assertFalse(self.entries())

    def test_a_create_that_keeps_the_baseline_is_no_change(self):
        self.declare({'is_default', 'domain'})
        create = self.as_support(self.env[PROBE]).create
        create({'name': 'Defaults', 'model_id': 'res.partner'})
        values = {'name': 'Company choice', 'model_id': 'res.partner', 'is_default': True}
        self.assert_refused(lambda: create(values))
        with mock.patch.object(type(self.env[PROBE]), '_liwan_approval_baseline', lambda record, name: record[name]):
            self.assertTrue(create(values).is_default)

    def test_a_model_says_which_of_its_rows_matter(self):
        seen = []

        def matters(record, changes):
            seen.append((record.id, changes))
            return False
        with mock.patch.object(type(self.env[PROBE]), '_liwan_approval_matters', matters):
            self.as_support(self.setting).write({'name': 'Harmless'})
        self.assertEqual(seen, [(self.setting.id, {'name': ('Limit', 'Harmless')})])
        self.assertFalse(self.entries())

    def test_two_addons_declaring_one_model_are_both_enforced(self):
        self.declare({'name'}, IrFilters)
        self.declare({'is_default'})
        self.assertEqual(self.env[PROBE]._liwan_approval_declared(), {'name', 'is_default', 'active'})
        setting = self.as_support(self.setting)
        for vals in ({'name': 'Other'}, {'is_default': True}):
            with self.subTest(vals=vals):
                self.assert_refused(lambda: setting.write(vals))
        setting.write({'domain': '[("id", "=", 1)]'})
        self.declare(ALL_FIELDS, IrFilters)
        self.assertIs(self.env[PROBE]._liwan_approval_declared(), ALL_FIELDS)
        self.assert_refused(lambda: setting.write({'domain': '[]'}))

    def test_a_customer_and_the_system_identity_are_never_asked(self):
        compared = mock.patch.object(LiwanAccountFence, '_liwan_declared_changes', side_effect=AssertionError('compared'))
        with compared:
            self.setting.write({'name': 'By the system'})
            self.setting.with_env(self.env_of(self.person)).write({'name': 'By a person'})
            with self.assertRaisesRegex(AssertionError, 'compared'):
                self.as_support(self.setting).write({'name': 'By support'})
        self.assertFalse(self.entries())

    def declare_reasons(self, attribute, reasons, model_class=None):
        self.startPatcher(mock.patch.object(model_class or type(self.env[PROBE]), attribute, reasons, create=True))

    def test_archiving_a_row_counts_unless_the_model_says_why_not(self):
        for su in (False, True):
            with self.subTest(sudo=su):
                self.assert_refused(lambda: self.as_support(self.setting, su).write({'active': False}))
        # One addon opens it for all of them.
        self.declare_reasons('_liwan_approval_open', {'active': 'An archived filter keeps its users.'}, IrFilters)
        self.declare_reasons('_liwan_approval_open', {})
        self.assertNotIn('active', self.env[PROBE]._liwan_approval_declared())
        self.as_support(self.setting).write({'active': False})
        self.assertFalse(self.setting.active)
        self.assertFalse(self.entries())

    def test_support_names_itself_only_where_the_model_opens_the_field(self):
        naming = {'user_ids': [Command.link(self.support.id)]}
        for su in (False, True):
            with self.subTest(sudo=su):
                self.assert_refused(lambda: self.as_support(self.setting, su).write(naming))
        self.setting.write(naming)
        setting = self.as_support(self.setting)
        # Leaving hands nothing to anybody.
        setting.write({'user_ids': [Command.unlink(self.support.id)]})
        self.assertEqual(self.setting.user_ids, self.person)
        self.declare_reasons('_liwan_approval_self_open', {'user_ids': 'A user of a filter decides nothing.'})
        setting.write(naming)
        self.assertIn(self.support, self.setting.user_ids)
        self.assert_refused(lambda: setting.write({'user_ids': [Command.set(self.support.ids)]}))
        self.assertFalse(self.entries())

    def test_the_switch_lets_the_change_through_and_records_before_and_after(self):
        self.allow()
        self.as_support(self.setting).write({
            'name': 'Raised', 'domain': '[("id", "=", 1)]', 'user_ids': [Command.clear()], 'sort': '["name"]',
        })
        entry = self.entries()
        self.assertEqual(entry.actor_id, self.support)
        self.assertEqual((entry.company_id, entry.target_type, entry.target_id), (self.company, 'company', self.company.id))
        row = {'model': PROBE, 'record_id': self.setting.id}
        self.assertEqual(entry.before, {**row, 'values': {'name': 'Limit', 'domain': None, 'user_ids': self.person.ids}})
        self.assertEqual(entry.after, {**row, 'values': {'name': 'Raised', 'domain': None, 'user_ids': []}})
        self.assertEqual(self.setting.name, 'Raised')

        self.allow(False)
        self.assert_refused(lambda: self.as_support(self.setting).write({'name': 'Again'}))

    def test_a_created_and_a_deleted_row_are_recorded_with_what_they_carry(self):
        self.declare(ALL_FIELDS)
        self.allow()
        created = self.as_support(self.env[PROBE]).create({
            'name': 'Second approver', 'model_id': 'res.partner', 'user_ids': [Command.set(self.person.ids)],
        })
        record_id = created.id
        entry = self.entries()
        self.assertIsNone(entry.before or None)
        self.assertEqual((entry.after['model'], entry.after['record_id']), (PROBE, record_id))
        values = entry.after['values']
        self.assertEqual((values['name'], values['user_ids']), ('Second approver', self.person.ids))
        created.unlink()
        entry = self.entries() - entry
        self.assertIsNone(entry.after or None)
        self.assertEqual((entry.before['record_id'], entry.before['values']['user_ids']), (record_id, self.person.ids))

    def test_an_audit_row_survives_a_later_savepoint_rollback(self):
        self.allow()
        self.as_support(self.setting).write({'name': 'Kept'})
        with closing(self.env.cr.savepoint()):
            self.as_support(self.setting).write({'is_default': True})
        self.env.invalidate_all()
        self.assertEqual(self.setting.name, 'Kept')
        self.assertEqual([entry.after['values'] for entry in self.entries()], [{'name': 'Kept'}])

    def test_a_branch_follows_the_switch_of_its_root_and_its_log(self):
        branch = self.env['res.company'].create({'name': 'Approvals branch', 'parent_id': self.company.id})
        self.support.company_ids |= branch
        branch.liwan_support_approval_settings = True
        for su in (False, True):
            in_branch = self.setting.with_env(self.env_of(self.support, su)).with_context(allowed_company_ids=branch.ids)
            with self.subTest(sudo=su):
                self.allow(False)
                self.assert_refused(lambda: in_branch.write({'name': 'From the branch'}))
                self.allow()
                before = self.entries()
                in_branch.write({'name': f'From the branch {su}'})
                entry = self.entries() - before
                self.assertEqual((entry.company_id, entry.target_id), (self.company, branch.id))

    def test_support_changes_no_name_or_phone_of_an_account_contact(self):
        """Stock writes both onto a contact with sudo(), from an applicant and from an employee."""
        plain = self.env['res.partner'].create({'name': 'Contact', 'phone': '+966110000000'})
        person = self.person.partner_id
        person.phone = '+966110000001'
        for su in (False, True):
            for vals in ({'name': 'Somebody else'}, {'phone': '+966110000009'}, {'phone': False}):
                with self.subTest(vals=vals, sudo=su):
                    self.assert_refused(lambda: self.as_support(person, su).write(vals))
        self.assertEqual((person.name, person.phone), (self.person.name, '+966110000001'))
        self.as_support(person).write({'name': person.name, 'phone': '+966110000001'})
        self.as_support(plain).write({'name': 'Renamed', 'phone': '+966110000002'})
        self.as_support(self.env['res.partner']).create({'name': 'New contact', 'phone': '+966110000003'})
        self.as_support(self.support.partner_id).write({'name': 'Support', 'phone': '+966110000004'})
        self.assertEqual((plain.name, self.support.partner_id.name), ('Renamed', 'Support'))
        self.assertFalse(self.entries())
        self.allow()
        self.as_support(person).write({'phone': '+966110000009'})
        self.assertEqual(self.entries().after['values'], {'phone': '+966110000009'})

    def test_a_declaration_names_real_fields_and_is_no_exemption(self):
        for name in self.env.registry:
            model = self.env[name]
            declared = model._liwan_approval_declared()
            if not declared:
                continue
            with self.subTest(model=name):
                self.assertFalse(model._liwan_approval_exempt)
                if declared is not ALL_FIELDS:
                    self.assertLessEqual(declared, set(model._fields))
