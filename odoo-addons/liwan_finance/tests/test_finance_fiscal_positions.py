# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.tests import new_test_user, tagged

from .write_common import INVOICES, PARTNERS, PASSWORD, LiwanFinanceWriteCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_finance.models.fiscal_position import (
    SA_FPOS_GCC,
    SA_FPOS_KSA,
    SA_TAX_EXPORT_GOODS_0,
    SA_TAX_IMPORT_BASE,
    SA_TAX_IMPORT_VAT,
    SA_TAX_RCP_15,
    SA_TAX_SALES_15,
    resolve_template_record,
)

FPOS = '/api/v1/finance/fiscal-positions'
TAXES = '/api/v1/finance/taxes'
LIST_KEYS = {'id', 'name', 'active', 'company', 'auto_apply', 'protected', 'revision'}
DETAIL_KEYS = LIST_KEYS | {'mappings', 'member_taxes'}


@tagged('post_install', '-at_install', 'liwan')
class TestFinanceFiscalPositions(LiwanFinanceWriteCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.sa = cls.env.ref('base.sa')
        cls.gb = cls.env.ref('base.uk')
        cls.ksa = resolve_template_record(cls.env, cls.company, SA_FPOS_KSA)
        cls.gcc = resolve_template_record(cls.env, cls.company, SA_FPOS_GCC)
        cls.sa_sales_15 = resolve_template_record(cls.env, cls.company, SA_TAX_SALES_15)
        cls.sa_export_0 = resolve_template_record(cls.env, cls.company, SA_TAX_EXPORT_GOODS_0)
        cls.sa_rcp_15 = resolve_template_record(cls.env, cls.company, SA_TAX_RCP_15)
        cls.sa_import_base = resolve_template_record(cls.env, cls.company, SA_TAX_IMPORT_BASE)
        cls.sa_import_vat = resolve_template_record(cls.env, cls.company, SA_TAX_IMPORT_VAT)

    def _vat_account(self, company=None):
        company = company or self.company
        Account = self.env['account.account'].with_company(company)
        return Account.search([('code', '=', '201995'), ('company_ids', 'in', company.ids)], limit=1) or Account.create({
            'code': '201995', 'name': 'FP Test VAT', 'account_type': 'liability_current',
            'company_ids': [Command.set(company.ids)],
        })

    def _new_tax(self, name, use='sale', amount=0.0, company=None):
        company = company or self.company
        account = self._vat_account(company)
        tax = self.env['account.tax'].with_company(company).create({
            'name': name, 'company_id': company.id, 'type_tax_use': use, 'amount_type': 'percent', 'amount': amount,
        })
        tax.invoice_repartition_line_ids.filtered(lambda line: line.repartition_type == 'tax').account_id = account
        tax.refund_repartition_line_ids.filtered(lambda line: line.repartition_type == 'tax').account_id = account
        return tax

    def _create_fpos(self, name='Manual Position', mappings=()):
        res = self.api('POST', FPOS, json={'name': name, 'mappings': list(mappings)})
        self.assertEqual(res.status_code, 201, res.text)
        return res.json()

    def _assert_reason(self, response, reason, field=None):
        self.assertEqual(response.status_code, 422, response.text)
        body = response.json()
        self.assertEqual(body['code'], 'invalid')
        self.assertEqual(body.get('details', {}).get('reason'), reason, body)
        if field is not None:
            self.assertEqual(body.get('field'), field, body)

    def test_automatic_sa_positions_are_listed_protected_and_separate_members(self):
        listing = self.api('GET', FPOS)
        self.assertEqual(listing.status_code, 200, listing.text)
        items = {row['id']: row for row in listing.json()['items']}
        self.assertIn(self.ksa.id, items)
        self.assertIn(self.gcc.id, items)
        for pos_id in (self.ksa.id, self.gcc.id):
            self.assertEqual(set(items[pos_id]), LIST_KEYS)
            self.assertTrue(items[pos_id]['auto_apply'])
            self.assertTrue(items[pos_id]['protected'])

        detail = self.api('GET', f'{FPOS}/{self.gcc.id}')
        self.assertEqual(detail.status_code, 200, detail.text)
        body = detail.json()
        self.assertEqual(set(body), DETAIL_KEYS)
        export_edges = [
            edge for edge in body['mappings']
            if edge['source']['id'] == self.sa_sales_15.id and edge['destination']['id'] == self.sa_export_0.id
        ]
        self.assertEqual(len(export_edges), 1)
        self.assertTrue(export_edges[0]['protected'])
        member_ids = {tax['id'] for tax in body['member_taxes']}
        self.assertIn(self.sa_rcp_15.id, member_ids)
        self.assertIn(self.sa_import_base.id, member_ids)
        self.assertIn(self.sa_import_vat.id, member_ids)

    def test_crud_fanout_cache_invalidation_revision_cas_and_audit(self):
        dst1 = self._new_tax('Dest VAT 5%', 'sale', 5.0)
        dst2 = self._new_tax('Dest VAT 0%', 'sale', 0.0)
        created = self._create_fpos(
            'Export Special',
            [{'source_tax_id': self.sa_sales_15.id, 'destination_tax_id': dst1.id}],
        )
        self.assertEqual(set(created), DETAIL_KEYS)
        self.assertFalse(created['auto_apply'])
        self.assertFalse(created['protected'])
        self.assertEqual(len(created['mappings']), 1)
        pos = self.env['account.fiscal.position'].browse(created['id'])
        self.assertEqual(pos.map_tax(self.sa_sales_15), dst1)

        # Fan-out via distinct destinations + cache invalidation verified in same tx.
        patched = self.api('PATCH', f'{FPOS}/{created["id"]}', json={
            'revision': created['revision'],
            'name': 'Export Fanout',
            'mappings': [
                {'source_tax_id': self.sa_sales_15.id, 'destination_tax_id': dst1.id},
                {'source_tax_id': self.sa_sales_15.id, 'destination_tax_id': dst2.id},
            ],
        })
        self.assertEqual(patched.status_code, 200, patched.text)
        body = patched.json()
        self.assertNotEqual(body['revision'], created['revision'])
        self.assertEqual(body['name'], 'Export Fanout')
        pos.invalidate_recordset(['tax_map', 'tax_ids'])
        self.assertEqual(pos.map_tax(self.sa_sales_15), dst1 | dst2)

        # Stale revision -> 409 conflict.
        stale = self.api('PATCH', f'{FPOS}/{created["id"]}', json={
            'revision': created['revision'], 'name': 'Stale Rename',
        })
        self.assertEqual((stale.status_code, stale.json()['code']), (409, 'conflict'))

        # Archive keeps tax_ids links, then unarchive restores.
        archived = self.api('POST', f'{FPOS}/{created["id"]}/archive', json={'revision': body['revision']})
        self.assertEqual(archived.status_code, 200, archived.text)
        self.assertFalse(archived.json()['active'])
        pos_raw = self.env['account.fiscal.position'].with_context(active_test=False).browse(created['id'])
        self.assertEqual(set(pos_raw.tax_ids.with_context(active_test=False).ids), {dst1.id, dst2.id})

        restored = self.api('POST', f'{FPOS}/{created["id"]}/unarchive', json={'revision': archived.json()['revision']})
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertTrue(restored.json()['active'])

        events = self.env['liwan.finance.audit.event'].search([
            ('res_model', '=', 'account.fiscal.position'), ('res_id', '=', created['id']),
        ], order='id')
        self.assertEqual(events.mapped('action'), [
            'fiscal_position_created', 'fiscal_position_changed',
            'fiscal_position_archived', 'fiscal_position_unarchived',
        ])

    def test_protected_positions_edges_and_shared_destination_guards(self):
        gcc_detail = self.api('GET', f'{FPOS}/{self.gcc.id}').json()
        rev = gcc_detail['revision']
        before_events = self.env['liwan.finance.audit.event'].search_count([('res_model', '=', 'account.fiscal.position')])

        # Cannot rename, archive, or strip stock export edge on automatic position.
        self._assert_reason(
            self.api('PATCH', f'{FPOS}/{self.gcc.id}', json={'revision': rev, 'name': 'Hacked GCC'}),
            'protected_position', 'name',
        )
        self._assert_reason(
            self.api('POST', f'{FPOS}/{self.gcc.id}/archive', json={'revision': rev}),
            'protected_position',
        )
        self._assert_reason(
            self.api('PATCH', f'{FPOS}/{self.gcc.id}', json={'revision': rev, 'mappings': []}),
            'protected_position', 'mappings',
        )
        # Adding an unrelated custom mapping to automatic position preserves protected export edge & member_taxes.
        src_custom = self._new_tax('Custom Domestic Sale 2%', 'sale', 2.0)
        dst_custom = self._new_tax('Custom GCC Sale 0%', 'sale', 0.0)
        added = self.api('PATCH', f'{FPOS}/{self.gcc.id}', json={
            'revision': rev,
            'mappings': [
                {'source_tax_id': self.sa_sales_15.id, 'destination_tax_id': self.sa_export_0.id},
                {'source_tax_id': src_custom.id, 'destination_tax_id': dst_custom.id},
            ],
        })
        self.assertEqual(added.status_code, 200, added.text)
        self.assertIn(self.sa_rcp_15.id, {t['id'] for t in added.json()['member_taxes']})

        # Shared destination tax: identical originals allowed; different originals refused; used unrestricted tax refused.
        dst_shared = self._new_tax('Shared Dest 0%', 'sale', 0.0)
        self._create_fpos('Pos One', [{'source_tax_id': self.sa_sales_15.id, 'destination_tax_id': dst_shared.id}])
        p2 = self._create_fpos('Pos Two', [{'source_tax_id': self.sa_sales_15.id, 'destination_tax_id': dst_shared.id}])
        self.assertEqual(len(p2['mappings']), 1)
        self._assert_reason(
            self.api('POST', FPOS, json={
                'name': 'Pos Conflict',
                'mappings': [{'source_tax_id': src_custom.id, 'destination_tax_id': dst_shared.id}],
            }),
            'shared_tax_mapping', 'mappings',
        )
        # Used unrestricted tax cannot be stolen as destination.
        used_tax = self._new_tax('Used Domestic 8%', 'sale', 8.0)
        self.posted_invoice(self.invoice_body(lines=[{'name': 'Svc', 'price_unit': 100, 'tax_ids': [used_tax.id]}]))
        self._assert_reason(
            self.api('POST', FPOS, json={
                'name': 'Steal Used',
                'mappings': [{'source_tax_id': self.sa_sales_15.id, 'destination_tax_id': used_tax.id}],
            }),
            'shared_tax_mapping', 'mappings',
        )

        # Invalid edges: duplicate, self-map, cycle, mismatched use, import/RCM remap, unknown fields.
        dst_purchase = self._new_tax('Purchase Dest 0%', 'purchase', 0.0)
        for bad_mappings, reason in (
            ([{'source_tax_id': self.sa_sales_15.id, 'destination_tax_id': dst_custom.id},
              {'source_tax_id': self.sa_sales_15.id, 'destination_tax_id': dst_custom.id}], 'invalid_tax_mapping'),
            ([{'source_tax_id': self.sa_sales_15.id, 'destination_tax_id': self.sa_sales_15.id}], 'invalid_tax_mapping'),
            ([{'source_tax_id': self.sa_sales_15.id, 'destination_tax_id': dst_purchase.id}], 'invalid_tax_mapping'),
            ([{'source_tax_id': self.purchase_vat.id, 'destination_tax_id': self.sa_rcp_15.id}], 'invalid_tax_mapping'),
            ([{'source_tax_id': self.purchase_vat.id, 'destination_tax_id': self.sa_import_base.id}], 'invalid_tax_mapping'),
        ):
            self._assert_reason(
                self.api('POST', FPOS, json={'name': 'Bad', 'mappings': bad_mappings}),
                reason, 'mappings',
            )
        # Reject unknown fields (auto_apply, company_id).
        self.assertRefused(self.api('POST', FPOS, json={'name': 'Auto', 'mappings': [], 'auto_apply': True}), 422, 'invalid', 'auto_apply')
        self.assertRefused(self.api('POST', FPOS, json={'name': 'Co', 'mappings': [], 'company_id': self.company.id}), 422, 'invalid', 'company_id')
        # Failed calls left no extra audit rows (only the 3 successful writes: gcc patch, p1, p2).
        after_events = self.env['liwan.finance.audit.event'].search_count([('res_model', '=', 'account.fiscal.position')])
        self.assertEqual(after_events - before_events, 3)

    def test_archive_refused_for_active_archived_partner_draft_and_unreadable_branch(self):
        pos = self._create_fpos('Assigned Position')
        partner = self.api('POST', PARTNERS, json={
            'name': 'Assigned Party', 'country_id': self.sa.id, 'fiscal_position_id': pos['id'],
        }).json()
        self._assert_reason(
            self.api('POST', f'{FPOS}/{pos["id"]}/archive', json={'revision': pos['revision']}),
            'position_in_use',
        )
        # Archiving the partner STILL blocks archiving the fiscal position.
        self.assertEqual(self.api('POST', f'{PARTNERS}/{partner["id"]}/archive', json={}).status_code, 200)
        self._assert_reason(
            self.api('POST', f'{FPOS}/{pos["id"]}/archive', json={'revision': pos['revision']}),
            'position_in_use',
        )
        # Clear override on partner -> open draft referencing position still blocks archive.
        self.assertEqual(self.api('POST', f'{PARTNERS}/{partner["id"]}/unarchive', json={}).status_code, 200)
        draft = self.create_invoice(self.invoice_body(partner_id=partner['id'], lines=[{'name': 'Svc', 'price_unit': 100, 'tax_ids': []}]))
        self.assertEqual(draft['fiscal_position']['id'], pos['id'])
        self.assertEqual(self.api('PATCH', f'{PARTNERS}/{partner["id"]}', json={'fiscal_position_id': None}).status_code, 200)
        self._assert_reason(
            self.api('POST', f'{FPOS}/{pos["id"]}/archive', json={'revision': pos['revision']}),
            'position_in_use',
        )
        self.assertEqual(self.api('DELETE', f'{INVOICES}/{draft["id"]}').status_code, 204)

        # Unreadable child branch blocks archive (refuse rather than infer unused).
        branch = self.env['res.company'].create({
            'name': 'Hidden Branch', 'parent_id': self.company.id, 'country_id': self.sa.id,
        })
        self.assertTrue(branch.id not in self.manager.company_ids.ids)
        self._assert_reason(
            self.api('POST', f'{FPOS}/{pos["id"]}/archive', json={'revision': pos['revision']}),
            'position_in_use',
        )

    def test_partner_override_capabilities_commercial_sync_child_reject_and_branch_isolation(self):
        pos = self._create_fpos('Partner Manual Pos')
        # Partner-only manager (no finance.taxes.manage) fails mixed PATCH with rollback even on null clear.
        partner = self.api('POST', PARTNERS, json={
            'name': 'Commercial Co', 'country_id': self.sa.id, 'is_company': True, 'fiscal_position_id': pos['id'],
        }).json()
        self.assertEqual(partner['fiscal_position_override']['id'], pos['id'])
        self.assertEqual(partner['effective_fiscal_position']['id'], pos['id'])

        # Commercial sync propagates to child contacts under guard; direct child write rejected.
        child = self.env['res.partner'].create({
            'name': 'Child Contact', 'parent_id': partner['id'], 'liwan_party': True, 'type': 'contact',
        })
        self.assertEqual(child.commercial_partner_id.id, partner['id'])
        cleared = self.api('PATCH', f'{PARTNERS}/{partner["id"]}', json={'fiscal_position_id': None})
        self.assertEqual(cleared.status_code, 200, cleared.text)
        self.assertIsNone(cleared.json()['fiscal_position_override'])
        self.assertEqual(cleared.json()['effective_fiscal_position']['id'], self.ksa.id)
        self.assertRefused(
            self.api('PATCH', f'{PARTNERS}/{child.id}', json={'fiscal_position_id': pos['id']}),
            422, 'invalid', 'fiscal_position_id',
        )

        # User with partners.manage only (no taxes.read / taxes.manage): hidden in GET detail, 403 + rollback on mixed PATCH.
        self.user_with('partner_only', ['finance.partners.read', 'finance.partners.manage'])
        self.authenticate('partner_only', PASSWORD)
        detail = self.api('GET', f'{PARTNERS}/{partner["id"]}').json()
        self.assertIsNone(detail['fiscal_position_override'])
        self.assertIsNone(detail['effective_fiscal_position'])
        for fp_val in (pos['id'], None):
            refused = self.api('PATCH', f'{PARTNERS}/{partner["id"]}', json={'city': 'Dammam', 'fiscal_position_id': fp_val})
            self.assertEqual((refused.status_code, refused.json()['code']), (403, 'forbidden'))
            self.assertNotEqual(self.env['res.partner'].browse(partner['id']).city, 'Dammam')

        # Read-only taxes role can GET fiscal positions, cannot mutate.
        self.user_with('taxes_reader', ['finance.taxes.read'])
        self.authenticate('taxes_reader', PASSWORD)
        self.assertEqual(self.api('GET', FPOS).status_code, 200)
        self.assertEqual(self.api('GET', f'{FPOS}/{self.gcc.id}').status_code, 200)
        self.assertEqual(self.api('POST', FPOS, json={'name': 'Nope', 'mappings': []}).status_code, 403)
        self.assertEqual(self.api('PATCH', f'{FPOS}/{pos["id"]}', json={'revision': pos['revision'], 'name': 'X'}).status_code, 403)

        # Branch user can read ancestor position, cannot mutate ancestor position (403).
        branch = self.env['res.company'].create({
            'name': 'Tax Branch', 'parent_id': self.company.id, 'country_id': self.sa.id,
        })
        branch_user = new_test_user(
            self.env, login='branch_tax_mgr', password=PASSWORD, name='Branch Tax Mgr',
            groups='liwan_core.group_employee', company_id=branch.id, company_ids=[Command.set(branch.ids)],
        )
        self.env['liwan.access.service']._liwan_replace_assignments(branch_user, [{
            'role_id': self.env.ref('liwan_finance.role_finance_manager').id, 'company_id': branch.id,
        }])
        self.authenticate('branch_tax_mgr', PASSWORD)
        self.assertEqual(self.api('GET', f'{FPOS}/{pos["id"]}').status_code, 200)
        self.assertEqual(
            self.api('PATCH', f'{FPOS}/{pos["id"]}', json={'revision': pos['revision'], 'name': 'Branch Hack'}).status_code,
            403,
        )
        # Branch can set its own per-company partner override independently of parent.
        branch_override = self.api('PATCH', f'{PARTNERS}/{partner["id"]}', json={'fiscal_position_id': pos['id']})
        self.assertEqual(branch_override.status_code, 200, branch_override.text)
        self.assertEqual(branch_override.json()['fiscal_position_override']['id'], pos['id'])
        partner_rec = self.env['res.partner'].browse(partner['id'])
        self.assertFalse(partner_rec.with_company(self.company).property_account_position_id)
        self.assertEqual(partner_rec.with_company(branch).property_account_position_id.id, pos['id'])

    def test_protected_taxes_and_division_read_guards(self):
        # Reading division customs VAT tax succeeds with amount_type == 'division'.
        res = self.api('GET', f'{TAXES}/{self.sa_import_vat.id}')
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()['amount_type'], 'division')
        # Generic division create is refused.
        self.assertRefused(
            self.api('POST', TAXES, json={
                'name': 'Bad Div', 'type_tax_use': 'purchase', 'amount_type': 'division',
                'amount': 100, 'tax_account_id': self._vat_account().id,
            }),
            422, 'invalid', 'amount_type',
        )
        # Editing multi-leg reverse charge tax account or archiving protected import/RCM tax is refused.
        self._assert_reason(
            self.api('PATCH', f'{TAXES}/{self.sa_rcp_15.id}', json={'tax_account_id': self._vat_account().id}),
            'protected_position', 'tax_account_id',
        )
        self._assert_reason(
            self.api('POST', f'{TAXES}/{self.sa_rcp_15.id}/archive', json={}),
            'protected_position',
        )
        self._assert_reason(
            self.api('POST', f'{TAXES}/{self.sa_import_vat.id}/archive', json={}),
            'protected_position',
        )
        # Tax referenced by an active fiscal position cannot be archived.
        dst = self._new_tax('Mapped Dest 0%', 'sale', 0.0)
        self._create_fpos('Active Map', [{'source_tax_id': self.sa_sales_15.id, 'destination_tax_id': dst.id}])
        self._assert_reason(self.api('POST', f'{TAXES}/{dst.id}/archive', json={}), 'position_in_use')

    def test_non_saas_mode_keeps_fiscal_position_routes_working(self):
        set_probe_feature(self, key='finance.enabled', enabled=True)
        self.env['ir.config_parameter'].sudo().set_param('liwan.hosting_mode', 'non_saas')
        created = self._create_fpos('Non-SaaS Position')
        self.assertEqual(self.api('GET', f'{FPOS}/{created["id"]}').status_code, 200)
