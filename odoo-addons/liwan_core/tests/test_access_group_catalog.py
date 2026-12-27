# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest import mock

from odoo.fields import Command
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install', 'liwan', 'liwan_access', 'liwan_group_catalog')
class TestAccessGroupCatalog(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.parent = cls.env.company
        cls.branch = cls.env['res.company'].create({'name': 'Catalog branch', 'parent_id': cls.parent.id})
        cls.groups = cls.env['res.groups'].create([
            {'name': f'Catalog probe {index}'} for index in range(12)
        ])
        cls.xmlids = [f'liwan_core.catalog_probe_{group.id}' for group in cls.groups]
        cls.metadata = cls.env['ir.model.data'].create([
            {'module': 'liwan_core', 'name': xmlid.split('.', 1)[1], 'model': 'res.groups', 'res_id': group.id}
            for group, xmlid in zip(cls.groups, cls.xmlids)
        ])
        cls.permissions = cls.env['liwan.access.permission'].create([
            {'key': f'catalog_probe.items.read_{index}', 'name_ar': f'catalog {index}',
             'domain': 'catalog_probe', 'resource': 'items', 'action': f'read_{index}',
             'description_ar': 'Catalog query probe', 'group_xmlid': xmlid}
            for index, xmlid in enumerate(cls.xmlids)
        ])
        cls.permission = cls.permissions[0]
        cls.reader = cls.env['liwan.access.role'].create({
            'key': 'catalog_probe_reader', 'type': 'built_in', 'name_ar': 'Catalog reader',
            'permission_ids': [Command.set(cls.permission.ids)],
        })
        cls.acl = cls.env['ir.model.access'].create({
            'name': 'catalog probe reader', 'model_id': cls.env['ir.model']._get_id('res.partner'),
            'group_id': cls.groups[0].id, 'perm_read': True,
            'perm_write': False, 'perm_create': False, 'perm_unlink': False,
        })
        cls.user = new_test_user(cls.env, login='catalog_probe_reader', groups='base.group_user',
                                 company_id=cls.parent.id, company_ids=[Command.set((cls.parent | cls.branch).ids)])
        cls.denied = new_test_user(cls.env, login='catalog_probe_denied', groups='base.group_user',
                                   company_id=cls.parent.id, company_ids=[Command.set((cls.parent | cls.branch).ids)])
        cls.assignment = cls.env['liwan.access.assignment'].create({
            'user_id': cls.user.id, 'company_id': cls.branch.id, 'role_id': cls.reader.id,
        })
        cls.service = cls.env['liwan.access.service'].with_user(cls.user).with_context(
            allowed_company_ids=[cls.parent.id, cls.branch.id],
            liwan_capability_scope=(((cls.permission.key,), 'all'),),
        )

    def test_cold_catalog_group_selects_are_bounded_with_many_xmlids(self):
        # Warm native definitions only; the next projection must rebuild the transaction catalog.
        self.assertIn(self.branch.id, self.service._liwan_model_company_ids('res.partner', 'read'))
        self.service._liwan_clear_branch_cache()
        queries = []
        execute = self.env.cr.execute

        def counted(query, *args, **kwargs):
            statement = query.code if hasattr(query, 'code') else str(query)
            if statement.lstrip().upper().startswith('SELECT') and 'FROM "res_groups"' in statement:
                queries.append(statement)
            return execute(query, *args, **kwargs)

        with mock.patch.object(self.env.cr, 'execute', side_effect=counted):
            self.assertIn(self.branch.id, self.service._liwan_model_company_ids('res.partner', 'read'))
        self.assertTrue(queries, 'the cold catalog must verify persisted group existence')
        self.assertLessEqual(len(queries), 3, 'existence reads must be batched, independent of catalog size')

    def test_catalog_projection_keeps_operation_and_actor_denials(self):
        self.assertIn(self.branch.id, self.service._liwan_model_company_ids('res.partner', 'read'))
        self.assertNotIn(self.branch.id, self.service._liwan_model_company_ids('res.partner', 'write'))
        self.assertNotIn(self.branch.id, self.service._liwan_model_company_ids('res.partner', 'unlink'))
        self.assertNotIn(self.branch.id, self.service.with_user(self.denied)._liwan_model_company_ids('res.partner', 'read'))
        self.assertIn(self.branch.id, self.service._liwan_model_company_ids('res.partner', 'read'))

    def test_warmed_catalog_observes_permission_remap_and_acl_changes(self):
        self.assertIn(self.branch.id, self.service._liwan_model_company_ids('res.partner', 'read'))
        self.permission.write({'group_xmlid': self.xmlids[1]})
        self.assertNotIn(self.branch.id, self.service._liwan_model_company_ids('res.partner', 'read'))
        self.permission.write({'group_xmlid': self.xmlids[0]})
        self.assertIn(self.branch.id, self.service._liwan_model_company_ids('res.partner', 'read'))
        self.acl.write({'perm_read': False})
        self.assertNotIn(self.branch.id, self.service._liwan_model_company_ids('res.partner', 'read'))
        self.acl.write({'perm_read': True})
        self.assertIn(self.branch.id, self.service._liwan_model_company_ids('res.partner', 'read'))

    def test_warmed_catalog_observes_native_xmlid_remap(self):
        self.assertIn(self.branch.id, self.service._liwan_model_company_ids('res.partner', 'read'))
        self.metadata[0].write({'res_id': self.groups[1].id})
        self.assertNotIn(self.branch.id, self.service._liwan_model_company_ids('res.partner', 'read'))
        self.metadata[0].write({'res_id': self.groups[0].id})
        self.assertIn(self.branch.id, self.service._liwan_model_company_ids('res.partner', 'read'))

    def test_invalid_catalog_resolution_fails_closed_without_mutating_metadata(self):
        resolve = type(self.env['ir.model.data'])._xmlid_to_res_model_res_id
        missing_id = max(self.groups.ids) + 1000000
        for invalid in ((False, False), ('res.groups', missing_id), ('res.partner', self.groups[0].id)):
            with self.subTest(resolution=invalid):
                self.service._liwan_clear_branch_cache()

                def resolved(metadata, xmlid, raise_if_not_found=False):
                    if xmlid == self.xmlids[0]:
                        return invalid
                    return resolve(metadata, xmlid, raise_if_not_found=raise_if_not_found)

                with mock.patch.object(type(self.env['ir.model.data']), '_xmlid_to_res_model_res_id', resolved):
                    with self.assertRaises(ValueError):
                        self.service._liwan_model_company_ids('res.partner', 'read')
        self.service._liwan_clear_branch_cache()
        self.assertEqual(self.permission.group_xmlid, self.xmlids[0])
        self.assertIn(self.branch.id, self.service._liwan_model_company_ids('res.partner', 'read'))
