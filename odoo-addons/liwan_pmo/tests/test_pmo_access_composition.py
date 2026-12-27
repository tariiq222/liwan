# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.liwan_api.serializers.access import dump_permission
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT
from odoo.addons.liwan_pmo.models.access_service import (
    EMPLOYEE_PMO_PERMISSIONS,
    PMO_PERMISSIONS,
    PROJECT_CONTEXTUAL_PERMISSIONS,
)


class PmoAccessCompositionCase(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.service = cls.env['liwan.access.service']
        cls.Permission = cls.env['liwan.access.permission']
        cls.company = cls.env.company
        cls.owner = new_test_user(cls.env, login='pmo_comp_owner', groups='liwan_core.group_employee')
        cls.other = new_test_user(cls.env, login='pmo_comp_other', groups='liwan_core.group_employee')
        cls.owned = cls.env['project.project'].create({
            'name': 'Composition owned', 'user_id': cls.owner.id, 'company_id': cls.company.id,
        })
        cls.foreign = cls.env['project.project'].create({
            'name': 'Composition foreign', 'user_id': cls.other.id, 'company_id': cls.company.id,
        })
        cls.owned_task = cls.env['project.task'].create({'name': 'Owned', 'project_id': cls.owned.id})
        cls.foreign_task = cls.env['project.task'].create({'name': 'Foreign', 'project_id': cls.foreign.id})


@tagged('liwan', 'liwan_access')
class TestPmoAccessComposition(PmoAccessCompositionCase):
    """PMO owns its nine capabilities and registers them without other applications."""

    def _keys(self, role_xmlid):
        return set(self.env.ref(role_xmlid).permission_ids.mapped('key'))

    def test_pmo_owns_nine_capabilities_and_their_groups(self):
        catalog = self.service._liwan_capability_map()
        self.assertEqual(len(PMO_PERMISSIONS), 9)
        self.assertEqual({key for key, item in catalog.items() if item['owner'] == 'liwan_pmo'}, set(PMO_PERMISSIONS))
        permissions = self.Permission.search([('key', 'in', sorted(PMO_PERMISSIONS))])
        self.assertEqual(len(permissions), 9)
        xmlids = permissions.get_external_id()
        for permission in permissions:
            self.assertTrue(xmlids[permission.id].startswith('liwan_pmo.permission_'), permission.key)
            self.assertTrue(permission.group_xmlid.startswith('liwan_pmo.group_cap_'), permission.key)
            self.assertTrue(self.env.ref(permission.group_xmlid, raise_if_not_found=False), permission.key)

    def test_pmo_manager_role_is_unique_and_core_roles_get_pmo_grants(self):
        role = self.env.ref('liwan_pmo.role_pmo_manager')
        self.assertEqual((role.key, role.type, role.protected), ('pmo_manager', 'built_in', True))
        self.assertEqual(self.env['liwan.access.role'].search_count([('key', '=', 'pmo_manager')]), 1)
        self.assertFalse(self.env.ref('liwan_core.role_pmo_manager', raise_if_not_found=False))
        self.assertFalse(self.env.ref('liwan_core.group_pmo_manager', raise_if_not_found=False))
        self.assertEqual(self._keys('liwan_pmo.role_pmo_manager'), set(PMO_PERMISSIONS))
        self.assertTrue(self._keys('liwan_core.role_employee') >= EMPLOYEE_PMO_PERMISSIONS)
        self.assertEqual(self._keys('liwan_core.role_vendor_support') & PMO_PERMISSIONS, set(PMO_PERMISSIONS))

    def test_pmo_links_reach_core_groups(self):
        self.assertIn(
            self.env.ref('project.group_project_user'),
            self.env.ref('liwan_core.group_employee').all_implied_ids,
        )
        vendor = self.env.ref('liwan_core.group_vendor_support')
        permissions = self.Permission.search([('key', 'in', sorted(PMO_PERMISSIONS))])
        self.assertEqual(
            {xmlid for xmlid in vendor.implied_ids.get_external_id().values() if xmlid.startswith('liwan_pmo.')},
            set(permissions.mapped('group_xmlid')),
        )
        self.assertNotIn(self.env.ref('liwan_pmo.group_pmo_manager'), vendor.all_implied_ids)
        self.assertNotIn(self.env.ref('project.group_project_manager'), vendor.all_implied_ids)

    def test_pmo_registers_the_project_scope_kind(self):
        kinds = self.service._liwan_scope_kind_map()
        self.assertEqual(kinds['project']['owner'], 'liwan_pmo')
        self.assertEqual(set(kinds['project']['permissions']), {'pmo.projects.manage', 'pmo.tasks.write', 'pmo.tasks.approve', 'pmo.finance.read'})
        self.assertEqual(set(kinds['project']['roles']), {'project_owner', 'project_creation_policy'})
        self.assertEqual(set(kinds['project']['roles']['project_owner']['grants']), set(PROJECT_CONTEXTUAL_PERMISSIONS))
        self.assertEqual(set(kinds['project']['roles']['project_creation_policy']['grants']), {'pmo.projects.create'})
        for permission in self.Permission.search([('key', 'in', sorted(PMO_PERMISSIONS))]):
            expected = [{'kind': 'company', 'assignable': True}]
            if permission.key in PROJECT_CONTEXTUAL_PERMISSIONS:
                expected.append({'kind': 'project', 'assignable': False})
            self.assertEqual(dump_permission(permission, kinds)['scopes'], expected, permission.key)
        owner_role = next(role for role in self.service._liwan_identity(self.owner)['roles'] if role['key'] == 'project_owner')
        self.assertEqual(owner_role, {
            'id': None, 'key': 'project_owner', 'name': {'ar': 'مسؤول مشروع', 'en': 'Project owner'},
            'type': 'contextual', 'protected': True, 'source': 'contextual',
        })

    def test_project_scope_is_never_assignable(self):
        with self.assertRaisesRegex(ValidationError, 'unsupported_scope'):
            self.service._liwan_replace_assignments(self.owner, [
                {'role_id': self.env.ref('liwan_core.role_employee').id, 'scope': {'kind': 'project', 'id': self.owner.company_id.id}},
            ])

    def test_record_without_company_uses_its_project_company(self):
        company_b = self.env['res.company'].create({'name': 'Composition company B'})
        project_b = self.env['project.project'].create({
            'name': 'Composition B', 'company_id': company_b.id, 'user_id': self.owner.id,
        })
        milestone = self.env['project.milestone'].create({'name': 'B milestone', 'project_id': project_b.id})
        self.assertNotIn('company_id', milestone._fields)
        self.assertEqual(self.service._liwan_record_company(milestone), company_b)
        self.assertFalse(self.service._liwan_has_capability(self.owner, 'pmo.projects.manage', record=milestone))

    def test_legacy_pmo_groups_still_grant_pmo_capabilities(self):
        liwan_group = new_test_user(self.env, login='pmo_comp_liwan_group', groups='liwan_pmo.group_pmo_manager')
        odoo_group = new_test_user(
            self.env, login='pmo_comp_odoo_group', groups='base.group_user,project.group_project_manager',
        )
        self.assertTrue(self.service._liwan_capability_keys(liwan_group) >= PMO_PERMISSIONS)
        self.assertTrue(self.service._liwan_capability_keys(odoo_group) >= PMO_PERMISSIONS)
        self.assertTrue(self.service._liwan_capability_keys(self.other) >= EMPLOYEE_PMO_PERMISSIONS)
        self.assertIn('pmo_manager', self.service._liwan_legacy_admin_roles())


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestPmoContextualAccessComposition(PmoAccessCompositionCase):
    """Task access checks need every installed extension referenced by persisted rules on upgrade."""

    def test_project_owner_grant_needs_the_pmo_hook(self):
        held = self.service._liwan_capability_keys(self.owner)
        self.assertNotIn('pmo.projects.manage', held)
        self.assertNotIn('pmo.tasks.approve', held)
        for key in ('pmo.projects.manage', 'pmo.tasks.write', 'pmo.tasks.approve'):
            self.assertTrue(self.service._liwan_has_capability(self.owner, key, record=self.owned_task), key)
            self.assertTrue(self.service._liwan_has_capability(self.owner, key, record=self.owned), key)
        for key in ('pmo.projects.manage', 'pmo.tasks.approve'):
            self.assertFalse(self.service._liwan_has_capability(self.owner, key, record=self.foreign_task), key)
        self.assertFalse(self.service._liwan_has_capability(self.owner, 'pmo.settings.manage', record=self.owned))
        identity = self.service._liwan_identity(self.owner)
        self.assertIn('project_owner', {role['key'] for role in identity['roles']})
        self.assertTrue({'pmo.projects.manage', 'pmo.tasks.write', 'pmo.tasks.approve'} <= set(identity['capabilities']))

    def test_a_milestone_in_a_read_only_branch_keeps_its_details(self):
        profile = self.env['liwan.entitlement.service']._liwan_profile().with_context(**{OPERATOR_CONTEXT: True})
        company_id = profile._liwan_apply_branches(
            'pmo-branch-op', 'pmo-rev', [{'branch_id': 'pmo-seat-branch', 'name': 'PMO branch'}],
        )[0]['odoo_company_id']
        project = self.env['project.project'].create({
            'name': 'Branch planning', 'company_id': company_id, 'allow_milestones': True,
        })
        milestone = self.env['project.milestone'].create({'name': 'Original', 'project_id': project.id})
        branch = self.env['liwan.tenant.branch'].search([('company_id', '=', company_id)])
        self.env['liwan.entitlement.service']._liwan_apply_flags(branch, {'read_only': True})
        with self.assertRaises(LiwanAccessRule) as caught:
            milestone.with_user(self.owner).sudo().write({'name': 'Edited'})
        self.assertEqual(caught.exception.code, 'branch_read_only')
        self.assertEqual(milestone.name, 'Original')
