# Part of Odoo. See LICENSE file for full copyright and licensing details.
import importlib.util
from pathlib import Path
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError, LockError
from odoo.tests import new_test_user, tagged

from .common import MANAGER_LOGIN, MANAGER_PASSWORD
from .write_common import INVOICES, PARTNERS, PASSWORD, LiwanFinanceWriteCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_finance.hooks import post_init_hook
from odoo.addons.liwan_finance.models.fiscal_position import (
    SA_FPOS_GCC,
    SA_FPOS_KSA,
    SA_TAX_EXPORT_GOODS_0,
    SA_TAX_IMPORT_BASE,
    SA_TAX_IMPORT_VAT,
    SA_TAX_RCP_15,
    SA_TAX_SALES_15,
    compute_revision,
    resolve_template_record,
)

FPOS = '/api/v1/finance/fiscal-positions'
TAXES = '/api/v1/finance/taxes'
LIST_KEYS = {'id', 'name', 'active', 'company', 'auto_apply', 'protected', 'revision'}
DETAIL_KEYS = LIST_KEYS | {'mappings', 'member_taxes'}
MIGRATION = Path(__file__).parents[1] / 'migrations' / '19.0.1.33.0' / 'post-fiscal-position-arabic-names.py'
ARABIC_NAMES = ['المملكة العربية السعودية', 'خارج المملكة العربية السعودية']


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

    def _names(self, lang):
        return [position.with_context(lang=lang).name for position in (self.ksa, self.gcc)]

    def _without_arabic_names(self):
        """The chart as a version before 19.0.1.33.0 loaded it: the Saudi positions have no Arabic name."""
        self.env['res.lang']._activate_lang('ar_001')
        for position in (self.ksa, self.gcc):
            position.update_field_translations('name', {'ar_001': False})
        self.assertEqual(self._names('ar_001'), self._names('en_US'))

    def _migrate(self, version='19.0.1.32.0'):
        spec = importlib.util.spec_from_file_location('post_fiscal_position_arabic_names', MIGRATION)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        self.env.flush_all()
        migration.migrate(self.env.cr, version)
        self.env.invalidate_all()

    def test_the_saudi_positions_are_named_in_arabic(self):
        self._without_arabic_names()
        self.env['account.chart.template']._load_translations(langs=['ar_001'], companies=self.company)
        self.assertEqual(self._names('ar_001'), ARABIC_NAMES)

    def test_the_migration_names_the_saudi_positions_of_a_loaded_chart_in_arabic(self):
        self._without_arabic_names()
        english = self._names('en_US')
        self._migrate(version=None)
        self.assertEqual(self._names('ar_001'), english)
        self._migrate()
        self.assertEqual((self._names('ar_001'), self._names('en_US')), (ARABIC_NAMES, english))
        # A second run changes nothing.
        self._migrate()
        self.assertEqual((self._names('ar_001'), self._names('en_US')), (ARABIC_NAMES, english))

    def test_the_migration_keeps_an_arabic_name_an_administrator_wrote(self):
        self._without_arabic_names()
        self.ksa.with_context(lang='ar_001').name = 'داخل المملكة'
        for _run in range(2):
            self._migrate()
            self.assertEqual(self._names('ar_001'), ['داخل المملكة', ARABIC_NAMES[1]])

    def test_the_install_names_the_saudi_positions_of_an_earlier_chart_in_arabic(self):
        self._without_arabic_names()
        post_init_hook(self.env)
        self.env.invalidate_all()
        self.assertEqual(self._names('ar_001'), ARABIC_NAMES)

    def test_the_revision_is_the_same_in_every_language(self):
        self._without_arabic_names()
        self._migrate()
        revisions = {compute_revision(self.ksa.with_context(lang=lang)) for lang in ('ar_001', 'en_US', None)}
        self.assertEqual(len(revisions), 1)

        created = self._create_fpos('Export Special', [])
        position = self.env['account.fiscal.position'].browse(created['id'])
        position.with_context(lang='ar_001').name = 'تصدير خاص'
        path = f'{FPOS}/{position.id}'

        def in_language(locale, method, **kwargs):
            return self.url_open(path, method=method, headers={'X-Liwan-Ui-Locale': locale}, **kwargs)

        read = in_language('ar', 'GET').json()
        self.assertEqual(read['name'], 'تصدير خاص')
        # The user switched the interface to English between the read and the save.
        saved = in_language('en', 'PATCH', json={'revision': read['revision'], 'name': 'Export'})
        self.assertEqual(saved.status_code, 200, saved.text)
        # A rename typed in Arabic still makes the revision read before it stale.
        renamed = in_language('ar', 'PATCH', json={'revision': saved.json()['revision'], 'name': 'تصدير'})
        self.assertEqual(renamed.status_code, 200, renamed.text)
        stale = in_language('ar', 'PATCH', json={'revision': saved.json()['revision'], 'name': 'تصدير آخر'})
        self.assertRefused(stale, 409, 'conflict')

    def _vat_account(self, company=None):
        company = company or self.company
        Account = self.env['account.account'].with_company(company)
        return Account.search([('code', '=', '201995'), ('company_ids', 'in', company.ids)], limit=1) or Account.create({
            'code': '201995', 'name': 'FP Test VAT', 'account_type': 'liability_current',
            'company_ids': [Command.set(company.ids)],
        })

    def _new_tax(self, name, use='sale', amount=0.0, company=None, country=None, scope=None, tax_group=None):
        company = company or self.company
        account = self._vat_account(company)
        values = {
            'name': name, 'company_id': company.id, 'type_tax_use': use, 'amount_type': 'percent', 'amount': amount,
        }
        if country is not None:
            values['country_id'] = country.id
        if scope is not None:
            values['tax_scope'] = scope
        if tax_group is not None:
            values['tax_group_id'] = tax_group.id
        tax = self.env['account.tax'].with_company(company).create(values)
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
        # The write invalidated the cached map of the recordset read before it, in the same transaction.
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
        self.assertEqual(child.with_company(self.company).property_account_position_id.id, pos['id'])
        cleared = self.api('PATCH', f'{PARTNERS}/{partner["id"]}', json={'fiscal_position_id': None})
        self.assertEqual(cleared.status_code, 200, cleared.text)
        self.assertIsNone(cleared.json()['fiscal_position_override'])
        self.assertEqual(cleared.json()['effective_fiscal_position']['id'], self.ksa.id)
        child.invalidate_recordset()
        self.assertFalse(child.with_company(self.company).property_account_position_id)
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
        # Re-sending a multi-leg tax's unchanged account keeps both reverse-charge legs intact.
        current = self.api('GET', f'{TAXES}/{self.sa_rcp_15.id}').json()
        same_account = self.api('PATCH', f'{TAXES}/{self.sa_rcp_15.id}', json={
            'name': current['name'], 'tax_account_id': current['tax_account']['id'],
        })
        self.assertEqual(same_account.status_code, 200, same_account.text)
        legs = self.sa_rcp_15.with_company(self.company).invoice_repartition_line_ids.filtered(
            lambda line: line.repartition_type == 'tax',
        )
        self.assertEqual(sorted(legs.mapped('account_id.code')), ['104043', '201017'])
        # A mapped source tax is protected from computation edits and from archival.
        src = self._new_tax('Mapped Source 1%', 'sale', 1.0)
        dst2 = self._new_tax('Mapped Dest Two 0%', 'sale', 0.0)
        self._create_fpos('Source Map', [{'source_tax_id': src.id, 'destination_tax_id': dst2.id}])
        self._assert_reason(self.api('POST', f'{TAXES}/{src.id}/archive', json={}), 'position_in_use')
        self._assert_reason(
            self.api('PATCH', f'{TAXES}/{src.id}', json={'amount_type': 'fixed'}),
            'position_in_use', 'amount_type',
        )
        # Withholding taxes are never remapped by a fiscal position (T2 owns them).
        wht = resolve_template_record(self.env, self.company, 'sa_withholding_tax_5_rental')
        self.assertTrue(wht, 'the Saudi withholding tax template is installed')
        self._assert_reason(
            self.api('POST', FPOS, json={
                'name': 'WHT Remap',
                'mappings': [{'source_tax_id': self.purchase_vat.id, 'destination_tax_id': wht.id}],
            }),
            'invalid_tax_mapping', 'mappings',
        )

    def test_non_saas_mode_keeps_fiscal_position_routes_working(self):
        set_probe_feature(self, key='finance.enabled', enabled=True)
        self.env['ir.config_parameter'].sudo().set_param('liwan.hosting_mode', 'non_saas')
        created = self._create_fpos('Non-SaaS Position')
        self.assertEqual(self.api('GET', f'{FPOS}/{created["id"]}').status_code, 200)

    def test_automatic_detection_sa_foreign_no_country_delivery_and_manual_override(self):
        sa_partner = self.env['res.partner'].create({
            'name': 'Riyadh Buyer', 'country_id': self.sa.id, 'liwan_party': True,
        })
        foreign_partner = self.env['res.partner'].create({
            'name': 'London Buyer', 'country_id': self.gb.id, 'liwan_party': True,
        })
        no_country = self.env['res.partner'].create({'name': 'Unknown Buyer', 'liwan_party': True})
        delivered_abroad = self.env['res.partner'].create({
            'name': 'Riyadh Depot Buyer', 'country_id': self.sa.id, 'liwan_party': True,
        })
        self.env['res.partner'].create({
            'name': 'London Depot', 'parent_id': delivered_abroad.id, 'type': 'delivery',
            'country_id': self.gb.id, 'liwan_party': True,
        })

        def ref(position):
            return {'id': position.id, 'name': position.name} if position else None

        for partner, expected in (
            (sa_partner, self.ksa), (foreign_partner, self.gcc), (no_country, None), (delivered_abroad, self.gcc),
        ):
            with self.subTest(partner=partner.name):
                detail = self.api('GET', f'{PARTNERS}/{partner.id}').json()
                self.assertIsNone(detail['fiscal_position_override'])
                self.assertEqual(detail['effective_fiscal_position'], ref(expected))

        # CE computes the delivery-country position on the invoice; the export mapping applies once.
        export_invoice = self.create_invoice({
            'move_type': 'out_invoice', 'partner_id': delivered_abroad.id, 'invoice_date': '2026-10-18',
            'lines': [{'name': 'Export item', 'quantity': 1, 'price_unit': 1000, 'tax_ids': [self.sa_sales_15.id]}],
        })
        self.assertEqual(export_invoice['fiscal_position'], ref(self.gcc))
        self.assertEqual(export_invoice['lines'][0]['taxes'], [{'id': self.sa_export_0.id, 'name': self.sa_export_0.name, 'withholding': None}])

        # A manual override wins over automatic detection; clearing restores automatic detection.
        manual = self._create_fpos('Manual Buyer Position')
        set_res = self.api('PATCH', f'{PARTNERS}/{sa_partner.id}', json={'fiscal_position_id': manual['id']})
        self.assertEqual(set_res.status_code, 200, set_res.text)
        self.assertEqual(set_res.json()['fiscal_position_override'], ref(self.env['account.fiscal.position'].browse(manual['id'])))
        self.assertEqual(set_res.json()['effective_fiscal_position'], ref(self.env['account.fiscal.position'].browse(manual['id'])))
        # The stock override is company-dependent: a shared party's override in one company does not leak to another.
        self.assertEqual(sa_partner.with_company(self.company).property_account_position_id.id, manual['id'])
        self.assertFalse(sa_partner.with_company(self.other_company).property_account_position_id)
        cleared = self.api('PATCH', f'{PARTNERS}/{sa_partner.id}', json={'fiscal_position_id': None})
        self.assertEqual(cleared.status_code, 200, cleared.text)
        self.assertIsNone(cleared.json()['fiscal_position_override'])
        self.assertEqual(cleared.json()['effective_fiscal_position'], ref(self.ksa))
        local_invoice = self.create_invoice({
            'move_type': 'out_invoice', 'partner_id': sa_partner.id, 'invoice_date': '2026-10-18',
            'lines': [{'name': 'Local sale', 'quantity': 1, 'price_unit': 1000, 'tax_ids': [self.sa_sales_15.id]}],
        })
        self.assertEqual(local_invoice['fiscal_position'], ref(self.ksa))
        self.assertEqual(local_invoice['lines'][0]['taxes'], [{'id': self.sa_sales_15.id, 'name': self.sa_sales_15.name, 'withholding': None}])

        # Partner-only manager cannot set or clear the override, and invalid/archived/foreign positions are refused.
        self.user_with('fiscal_partner_only', ['finance.partners.read', 'finance.partners.manage'])
        self.authenticate('fiscal_partner_only', PASSWORD)
        refused = self.api('POST', PARTNERS, json={
            'name': 'Override From Partner Role', 'country_id': self.sa.id, 'fiscal_position_id': manual['id'],
        })
        self.assertRefused(refused, 403, 'forbidden')
        self.assertFalse(self.env['res.partner'].search([('name', '=', 'Override From Partner Role')]))
        self.authenticate(MANAGER_LOGIN, MANAGER_PASSWORD)
        for bad in (999999, self.other_company_position().id):
            response = self.api('PATCH', f'{PARTNERS}/{sa_partner.id}', json={'fiscal_position_id': bad})
            self.assertRefused(response, 422, 'invalid', 'fiscal_position_id')
        archived = self._create_fpos('Archived Override')
        self.assertEqual(
            self.api('POST', f'{FPOS}/{archived["id"]}/archive', json={'revision': archived['revision']}).status_code, 200,
        )
        self.assertRefused(
            self.api('PATCH', f'{PARTNERS}/{sa_partner.id}', json={'fiscal_position_id': archived['id']}),
            422, 'invalid', 'fiscal_position_id',
        )

    def other_company_position(self, name='Other Company Position'):
        return self.env['account.fiscal.position'].with_company(self.other_company).create({
            'name': name, 'company_id': self.other_company.id, 'auto_apply': False,
        })

    def test_mapping_validation_archived_wrong_country_scope_company_cycle_and_list_filters(self):
        dst = self._new_tax('Valid Dest 0%', 'sale', 0.0)
        archived_src = self._new_tax('Archived Source 1%', 'sale', 1.0)
        archived_dst = self._new_tax('Archived Dest 0%', 'sale', 0.0)
        archived_src.action_archive()
        archived_dst.action_archive()
        other_src = self._new_tax('Other Company Source 1%', 'sale', 1.0, company=self.other_company)
        other_dst = self._new_tax('Other Company Dest 0%', 'sale', 0.0, company=self.other_company)
        gb_group = self.env['account.tax.group'].create({
            'name': 'UK Tax Group', 'country_id': self.gb.id, 'company_id': self.company.id,
        })
        gb_dst = self._new_tax('UK Dest 0%', 'sale', 0.0, country=self.gb, tax_group=gb_group)
        consu_src = self._new_tax('Consu Source 1%', 'sale', 1.0, scope='consu')
        service_dst = self._new_tax('Service Dest 0%', 'sale', 0.0, scope='service')
        non_domestic_holder = self._create_fpos('Non Domestic Holder')
        non_domestic_src = self._new_tax('Non Domestic Source 1%', 'sale', 1.0)
        non_domestic_src.write({'fiscal_position_ids': [Command.set([non_domestic_holder['id']])]})
        self.assertFalse(non_domestic_src.is_domestic)
        chain_a = self._new_tax('Chain A 1%', 'sale', 1.0)
        chain_b = self._new_tax('Chain B 1%', 'sale', 1.0)
        chain_c = self._new_tax('Chain C 0%', 'sale', 0.0)
        for label, mappings in (
            ('Archived Source', [{'source_tax_id': archived_src.id, 'destination_tax_id': dst.id}]),
            ('Archived Dest', [{'source_tax_id': consu_src.id, 'destination_tax_id': archived_dst.id}]),
            ('Foreign Source', [{'source_tax_id': other_src.id, 'destination_tax_id': dst.id}]),
            ('Foreign Dest', [{'source_tax_id': consu_src.id, 'destination_tax_id': other_dst.id}]),
            ('Wrong Country', [{'source_tax_id': self.sa_sales_15.id, 'destination_tax_id': gb_dst.id}]),
            ('Conflicting Scope', [{'source_tax_id': consu_src.id, 'destination_tax_id': service_dst.id}]),
            ('Non-Domestic Source', [{'source_tax_id': non_domestic_src.id, 'destination_tax_id': dst.id}]),
            ('Chained Mapping', [
                {'source_tax_id': chain_a.id, 'destination_tax_id': chain_b.id},
                {'source_tax_id': chain_b.id, 'destination_tax_id': chain_c.id},
            ]),
            ('Cyclic Mapping', [
                {'source_tax_id': chain_a.id, 'destination_tax_id': chain_b.id},
                {'source_tax_id': chain_b.id, 'destination_tax_id': chain_a.id},
            ]),
        ):
            with self.subTest(label=label):
                self._assert_reason(self.api('POST', FPOS, json={'name': label, 'mappings': mappings}), 'invalid_tax_mapping', 'mappings')
        self.assertFalse(self.env['account.fiscal.position'].with_context(active_test=False).search([('name', 'in', [
            'Archived Source', 'Archived Dest', 'Foreign Source', 'Foreign Dest', 'Wrong Country',
            'Conflicting Scope', 'Non-Domestic Source', 'Chained Mapping', 'Cyclic Mapping',
        ])]))

        # A refused mixed PATCH rolls back its name change together with the invalid mapping.
        created = self._create_fpos('Filter Position')
        mixed = self.api('PATCH', f'{FPOS}/{created["id"]}', json={
            'revision': created['revision'], 'name': 'Should Not Stick',
            'mappings': [{'source_tax_id': archived_src.id, 'destination_tax_id': dst.id}],
        })
        self._assert_reason(mixed, 'invalid_tax_mapping', 'mappings')
        unchanged = self.api('GET', f'{FPOS}/{created["id"]}').json()
        self.assertEqual(
            (unchanged['name'], unchanged['mappings'], unchanged['revision']),
            ('Filter Position', [], created['revision']),
        )

        # Remapping one position leaves another position's links, destination originals and revision untouched.
        affected = self._create_fpos('Affected Position', [
            {'source_tax_id': chain_c.id, 'destination_tax_id': chain_b.id},
        ])
        unaffected = self._create_fpos('Unaffected Position', [
            {'source_tax_id': chain_a.id, 'destination_tax_id': dst.id},
        ])
        remapped = self.api('PATCH', f'{FPOS}/{affected["id"]}', json={
            'revision': affected['revision'],
            'mappings': [{'source_tax_id': chain_c.id, 'destination_tax_id': chain_a.id}],
        })
        self.assertEqual(remapped.status_code, 200, remapped.text)
        kept = self.env['account.fiscal.position'].browse(unaffected['id'])
        self.assertEqual(kept.tax_ids, dst)
        self.assertEqual(dst.original_tax_ids, chain_a)
        self.assertEqual(chain_b.original_tax_ids, self.env['account.tax'])
        self.assertEqual(kept.map_tax(chain_a), dst)
        self.assertEqual(self.api('GET', f'{FPOS}/{unaffected["id"]}').json()['revision'], unaffected['revision'])

        # Stale revisions on both transitions conflict, and archive/list/read filters stay scoped.
        conflict = self.api('POST', f'{FPOS}/{created["id"]}/archive', json={'revision': created['revision'] + 1})
        self.assertEqual((conflict.status_code, conflict.json()['code']), (409, 'conflict'))
        archived = self.api('POST', f'{FPOS}/{created["id"]}/archive', json={'revision': created['revision']})
        self.assertEqual(archived.status_code, 200, archived.text)
        stale_restore = self.api('POST', f'{FPOS}/{created["id"]}/unarchive', json={'revision': created['revision']})
        self.assertEqual((stale_restore.status_code, stale_restore.json()['code']), (409, 'conflict'))
        default_ids = {row['id'] for row in self.api('GET', f'{FPOS}?limit=200').json()['items']}
        self.assertNotIn(created['id'], default_ids)
        filtered = self.api('GET', f'{FPOS}?q=Filter&archived=true').json()
        self.assertEqual([row['id'] for row in filtered['items']], [created['id']])
        self.assertEqual(self.api('GET', f'{FPOS}/{created["id"]}').status_code, 200)
        self.assertEqual(self.api('GET', f'{FPOS}/999999').status_code, 404)
        other_position = self.other_company_position()
        self.assertNotIn(other_position.id, {row['id'] for row in self.api('GET', f'{FPOS}?limit=200').json()['items']})
        self.assertEqual(self.api('GET', f'{FPOS}/{other_position.id}').status_code, 404)

    def test_archive_refuses_company_receipt_default_and_orm_acl_and_unrelated_roles(self):
        position = self._create_fpos('Receipt Default Position')
        self.company.account_purchase_receipt_fiscal_position_id = position['id']
        self._assert_reason(
            self.api('POST', f'{FPOS}/{position["id"]}/archive', json={'revision': position['revision']}),
            'position_in_use',
        )
        self.company.account_purchase_receipt_fiscal_position_id = False
        restored = self.api('POST', f'{FPOS}/{position["id"]}/archive', json={'revision': position['revision']})
        self.assertEqual(restored.status_code, 200, restored.text)

        # ORM ACLs mirror the capability boundary: read-only reads, manage writes/creates, neither unlinks.
        Position = self.env['account.fiscal.position']
        reader = self.user_with('fiscal_acl_reader', ['finance.taxes.read'])
        manager = self.user_with('fiscal_acl_manager', ['finance.taxes.read', 'finance.taxes.manage'])
        self.assertEqual(self.ksa.with_user(reader).with_company(self.company).name, self.ksa.name)
        with self.assertRaises(AccessError):
            Position.with_user(reader).with_company(self.company).create({
                'name': 'Reader Position', 'company_id': self.company.id,
            })
        with self.assertRaises(AccessError):
            self.ksa.with_user(reader).with_company(self.company).write({'name': 'Reader Write'})
        with self.assertRaises(AccessError):
            self.ksa.with_user(reader).with_company(self.company).unlink()
        created = Position.with_user(manager).with_company(self.company).create({
            'name': 'Manager Position', 'company_id': self.company.id, 'auto_apply': False,
        })
        created.with_user(manager).with_company(self.company).write({'name': 'Manager Position Renamed'})
        self.assertEqual(created.with_user(manager).with_company(self.company).name, 'Manager Position Renamed')
        with self.assertRaises(AccessError):
            created.with_user(manager).with_company(self.company).unlink()

        # An unrelated finance role has no route access.
        self.user_with('fiscal_acl_partner', ['finance.partners.read'])
        self.authenticate('fiscal_acl_partner', PASSWORD)
        self.assertEqual(self.api('GET', FPOS).status_code, 403)
        self.assertEqual(self.api('GET', f'{FPOS}/{self.ksa.id}').status_code, 403)
        self.authenticate('fiscal_acl_reader', PASSWORD)
        self.assertEqual(self.api('GET', FPOS).status_code, 200)

    def test_branch_policy_scopes_fiscal_positions_and_branch_property_blocks_archive(self):
        branch = self.env['res.company'].create({
            'name': 'Branch Scope', 'parent_id': self.company.id, 'country_id': self.sa.id,
        })
        branch_position = self.env['account.fiscal.position'].with_company(branch).create({
            'name': 'Branch Own Position', 'company_id': branch.id, 'auto_apply': False,
        })
        parent_manager = new_test_user(
            self.env, login='tax_parent_branch_mgr', password=PASSWORD, name='Tax Parent Branch Manager',
            groups='liwan_core.group_employee', company_id=self.company.id,
            company_ids=[Command.set((self.company | branch).ids)],
        )
        policy_admin = new_test_user(
            self.env, login='tax_branch_admin', password=PASSWORD, name='Tax Branch Admin',
            groups='liwan_core.group_employee', company_id=self.company.id,
            company_ids=[Command.set((self.company | branch).ids)],
        )
        finance_role = self.env.ref('liwan_finance.role_finance_manager')
        admin_role = self.env.ref('liwan_core.role_system_admin')
        self.env['liwan.access.service']._liwan_replace_assignments(parent_manager, [{
            'role_id': finance_role.id, 'company_id': self.company.id,
        }])
        self.env['liwan.access.service']._liwan_replace_assignments(policy_admin, [{
            'role_id': admin_role.id, 'company_id': self.company.id,
        }])
        # The default branch mode is delegated: set the existing inherited policy for this branch explicitly.
        policy_service = self.env['liwan.access.service'].with_user(policy_admin).with_context(
            allowed_company_ids=[self.company.id, branch.id],
        )
        policy = policy_service._liwan_branch_policy()
        policy_service._liwan_update_branch_policy(
            policy['version'], 'inherited', [{'id': branch.id, 'inherit': True, 'role_ids': [finance_role.id]}],
        )
        service = self.env['liwan.access.service'].with_user(parent_manager).with_context(
            allowed_company_ids=[self.company.id, branch.id],
        )
        # Policy off (inherited): the parent grant reaches the branch; its position is readable and manageable.
        self.assertIn(branch.id, service._liwan_capability_company_ids(('finance.taxes.read',)))
        self.authenticate('tax_parent_branch_mgr', PASSWORD)
        detail = self.api('GET', f'{FPOS}/{branch_position.id}')
        self.assertEqual(detail.status_code, 200, detail.text)
        renamed = self.api('PATCH', f'{FPOS}/{branch_position.id}', json={
            'revision': detail.json()['revision'], 'name': 'Branch Position Renamed',
        })
        self.assertEqual(renamed.status_code, 200, renamed.text)
        # Inherited parent manager can also preview a branch draft's Saudi import VAT without losing branch access.
        foreign_vendor = self.env['res.partner'].create({
            'name': 'Branch Foreign Vendor', 'country_id': self.gb.id, 'supplier_rank': 1, 'liwan_party': True,
        })
        branch_draft = self.env['account.move'].with_company(branch).create({
            'move_type': 'in_invoice', 'company_id': branch.id, 'partner_id': foreign_vendor.id,
            'invoice_date': '2026-10-18',
            'invoice_line_ids': [Command.create({
                'name': 'Branch SaaS', 'quantity': 1, 'price_unit': 500,
                'tax_ids': [Command.set(self.sa_rcp_15.ids)], 'liwan_purchase_nature': 'service',
            })],
        })
        branch_preview = self.api('POST', f'{INVOICES}/tax-preview', json={
            'invoice_id': branch_draft.id, 'move_type': 'in_invoice', 'partner_id': foreign_vendor.id,
            'invoice_date': '2026-10-18',
            'lines': [{'price_unit': 500, 'quantity': 1, 'purchase_nature': 'service'}],
        })
        self.assertEqual(branch_preview.status_code, 200, branch_preview.text)
        self.assertEqual(branch_preview.json()['lines'][0]['taxes'][0]['id'], self.sa_rcp_15.id)
        # A shared party or branch-owned party assigned the parent position on its branch property blocks archiving it.
        parent_position = self._create_fpos('Branch Property Position')
        shared = self.env['res.partner'].create({'name': 'Branch Property Party', 'liwan_party': True})
        shared.with_company(branch).property_account_position_id = parent_position['id']
        self._assert_reason(
            self.api('POST', f'{FPOS}/{parent_position["id"]}/archive', json={'revision': parent_position['revision']}),
            'position_in_use',
        )
        shared.with_company(branch).property_account_position_id = False
        branch_party = self.env['res.partner'].create({
            'name': 'Branch Owned Property Party', 'company_id': branch.id, 'liwan_party': True,
        })
        branch_party.with_company(branch).property_account_position_id = parent_position['id']
        self._assert_reason(
            self.api('POST', f'{FPOS}/{parent_position["id"]}/archive', json={'revision': parent_position['revision']}),
            'position_in_use',
        )
        branch_party.with_company(branch).property_account_position_id = False
        archived = self.api('POST', f'{FPOS}/{parent_position["id"]}/archive', json={'revision': parent_position['revision']})
        self.assertEqual(archived.status_code, 200, archived.text)
        restored = self.api('POST', f'{FPOS}/{parent_position["id"]}/unarchive', json={'revision': archived.json()['revision']})
        self.assertEqual(restored.status_code, 200, restored.text)
        # Policy on (strict): the branch leaves the parent finance scope; its position is hidden and untouchable,
        # and archiving a parent position is refused because the branch cannot be inspected.
        service._liwan_set_branch_strict('finance', True)
        self.assertNotIn(branch.id, service._liwan_capability_company_ids(('finance.taxes.read',)))
        self.assertEqual(self.api('GET', f'{FPOS}/{branch_position.id}').status_code, 404)
        self.assertNotIn(branch_position.id, {row['id'] for row in self.api('GET', f'{FPOS}?limit=200').json()['items']})
        self.assertEqual(
            self.api('PATCH', f'{FPOS}/{branch_position.id}', json={'revision': 1, 'name': 'Blocked'}).status_code,
            404,
        )
        self._assert_reason(
            self.api('POST', f'{FPOS}/{parent_position["id"]}/archive', json={'revision': restored.json()['revision']}),
            'position_in_use',
        )

    def test_locked_rows_return_conflict_and_leave_state(self):
        created = self._create_fpos('Locked Position')
        events = self.env['liwan.finance.audit.event'].search_count([
            ('res_model', '=', 'account.fiscal.position'), ('res_id', '=', created['id']),
        ])
        with patch.object(
            type(self.env['account.fiscal.position']), 'lock_for_update', side_effect=LockError('busy'),
        ):
            blocked = self.api('PATCH', f'{FPOS}/{created["id"]}', json={
                'revision': created['revision'], 'name': 'Busy Rename',
            })
        self.assertEqual((blocked.status_code, blocked.json()['code']), (409, 'conflict'))
        self.assertEqual(self.api('GET', f'{FPOS}/{created["id"]}').json()['name'], 'Locked Position')
        self.assertEqual(
            self.env['liwan.finance.audit.event'].search_count([
                ('res_model', '=', 'account.fiscal.position'), ('res_id', '=', created['id']),
            ]),
            events,
        )

    def test_unarchive_refused_when_preserved_source_or_destination_tax_archived(self):
        src = self._new_tax('Unarchive Guard Source 2%', 'sale', 2.0)
        dst = self._new_tax('Unarchive Guard Dest 0%', 'sale', 0.0)
        created = self._create_fpos(
            'Unarchive Guard Position',
            [{'source_tax_id': src.id, 'destination_tax_id': dst.id}],
        )
        archived = self.api('POST', f'{FPOS}/{created["id"]}/archive', json={'revision': created['revision']})
        self.assertEqual(archived.status_code, 200, archived.text)
        self.assertFalse(archived.json()['active'])

        # Archiving the preserved destination tax blocks unarchive with 422 tax_setup_missing.
        self.assertEqual(self.api('POST', f'{TAXES}/{dst.id}/archive', json={}).status_code, 200)
        rev = self.api('GET', f'{FPOS}/{created["id"]}').json()['revision']
        self._assert_reason(
            self.api('POST', f'{FPOS}/{created["id"]}/unarchive', json={'revision': rev}),
            'tax_setup_missing',
        )
        self.assertFalse(self.api('GET', f'{FPOS}/{created["id"]}').json()['active'])

        # Restoring the destination tax and archiving the preserved source tax still blocks unarchive.
        self.assertEqual(self.api('POST', f'{TAXES}/{dst.id}/unarchive', json={}).status_code, 200)
        self.assertEqual(self.api('POST', f'{TAXES}/{src.id}/archive', json={}).status_code, 200)
        rev = self.api('GET', f'{FPOS}/{created["id"]}').json()['revision']
        self._assert_reason(
            self.api('POST', f'{FPOS}/{created["id"]}/unarchive', json={'revision': rev}),
            'tax_setup_missing',
        )
        self.assertFalse(self.api('GET', f'{FPOS}/{created["id"]}').json()['active'])

        # Once both preserved taxes are active again, unarchive succeeds.
        self.assertEqual(self.api('POST', f'{TAXES}/{src.id}/unarchive', json={}).status_code, 200)
        rev = self.api('GET', f'{FPOS}/{created["id"]}').json()['revision']
        restored = self.api('POST', f'{FPOS}/{created["id"]}/unarchive', json={'revision': rev})
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertTrue(restored.json()['active'])

    def test_branch_tax_list_include_ancestors_and_company_filter(self):
        branch_a = self.env['res.company'].create({
            'name': 'Tax Picker Branch A', 'parent_id': self.company.id, 'country_id': self.sa.id,
        })
        branch_b = self.env['res.company'].create({
            'name': 'Tax Picker Branch B', 'parent_id': self.company.id, 'country_id': self.sa.id,
        })
        shared_vat_account = self._vat_account(self.company)

        def branch_tax(name, company):
            tax = self.env['account.tax'].with_company(company).create({
                'name': name, 'company_id': company.id, 'type_tax_use': 'sale', 'amount_type': 'percent', 'amount': 0.0,
            })
            tax.invoice_repartition_line_ids.filtered(lambda line: line.repartition_type == 'tax').account_id = shared_vat_account
            tax.refund_repartition_line_ids.filtered(lambda line: line.repartition_type == 'tax').account_id = shared_vat_account
            return tax

        branch_a_dst = branch_tax('Branch A Export 0%', branch_a)
        branch_b_tax = branch_tax('Branch B Private 0%', branch_b)

        branch_user = new_test_user(
            self.env, login='branch_only_tax_picker', password=PASSWORD, name='Branch Only Tax Picker',
            groups='liwan_core.group_employee', company_id=branch_a.id, company_ids=[Command.set(branch_a.ids)],
        )
        finance_role = self.env.ref('liwan_finance.role_finance_manager')
        self.env['liwan.access.service']._liwan_replace_assignments(branch_user, [{
            'role_id': finance_role.id, 'company_id': branch_a.id,
        }])
        self.authenticate('branch_only_tax_picker', PASSWORD)

        # Default tax list stays strictly scoped to the branch (destination tax picker).
        own_res = self.api('GET', f'{TAXES}?limit=200')
        self.assertEqual(own_res.status_code, 200, own_res.text)
        own_ids = {item['id'] for item in own_res.json()['items']}
        self.assertIn(branch_a_dst.id, own_ids)
        self.assertNotIn(self.sa_sales_15.id, own_ids)
        self.assertNotIn(branch_b_tax.id, own_ids)
        self.assertNotIn(self.other_sale_vat.id, own_ids)

        # include_ancestors=true returns branch + root domestic taxes, NEVER sibling branch or unrelated root taxes.
        source_res = self.api('GET', f'{TAXES}?include_ancestors=true&limit=200')
        self.assertEqual(source_res.status_code, 200, source_res.text)
        source_ids = {item['id'] for item in source_res.json()['items']}
        self.assertIn(branch_a_dst.id, source_ids)
        self.assertIn(self.sa_sales_15.id, source_ids)
        self.assertIn(self.purchase_vat.id, source_ids)
        self.assertNotIn(branch_b_tax.id, source_ids)
        self.assertNotIn(self.other_sale_vat.id, source_ids)

        # Branch-only manager can map the ancestor Saudi domestic tax to its own branch destination tax.
        created = self.api('POST', FPOS, json={
            'name': 'Branch Mapped Position',
            'mappings': [{'source_tax_id': self.sa_sales_15.id, 'destination_tax_id': branch_a_dst.id}],
        })
        self.assertEqual(created.status_code, 201, created.text)

        # Foreign/sibling/ancestor company_id query filters disclose nothing; invalid boolean is 422.
        for foreign_cid in (self.company.id, branch_b.id, self.other_company.id):
            empty = self.api('GET', f'{TAXES}?company_id={foreign_cid}&include_ancestors=true')
            self.assertEqual((empty.status_code, empty.json()), (200, {'items': [], 'total': 0}))
        self.assertRefused(self.api('GET', f'{TAXES}?include_ancestors=yes'), 422, 'invalid', 'include_ancestors')

        # Inherited parent manager editing a branch position gets branch-only destinations and branch+root sources.
        parent_mgr = new_test_user(
            self.env, login='parent_inherited_tax_picker', password=PASSWORD, name='Parent Inherited Tax Picker',
            groups='liwan_core.group_employee', company_id=self.company.id,
            company_ids=[Command.set((self.company | branch_a).ids)],
        )
        policy_admin = new_test_user(
            self.env, login='tax_picker_policy_admin', password=PASSWORD, name='Tax Picker Policy Admin',
            groups='liwan_core.group_employee', company_id=self.company.id,
            company_ids=[Command.set((self.company | branch_a).ids)],
        )
        self.env['liwan.access.service']._liwan_replace_assignments(parent_mgr, [{
            'role_id': finance_role.id, 'company_id': self.company.id,
        }])
        self.env['liwan.access.service']._liwan_replace_assignments(policy_admin, [{
            'role_id': self.env.ref('liwan_core.role_system_admin').id, 'company_id': self.company.id,
        }])
        policy_service = self.env['liwan.access.service'].with_user(policy_admin).with_context(
            allowed_company_ids=[self.company.id, branch_a.id],
        )
        policy = policy_service._liwan_branch_policy()
        policy_service._liwan_update_branch_policy(
            policy['version'], 'inherited', [{'id': branch_a.id, 'inherit': True, 'role_ids': [finance_role.id]}],
        )
        self.authenticate('parent_inherited_tax_picker', PASSWORD)
        dest_branch_ids = {
            item['id'] for item in self.api('GET', f'{TAXES}?company_id={branch_a.id}&limit=200').json()['items']
        }
        self.assertIn(branch_a_dst.id, dest_branch_ids)
        self.assertNotIn(self.sa_sales_15.id, dest_branch_ids)
        src_branch_ids = {
            item['id'] for item in self.api('GET', f'{TAXES}?company_id={branch_a.id}&include_ancestors=true&limit=200').json()['items']
        }
        self.assertIn(branch_a_dst.id, src_branch_ids)
        self.assertIn(self.sa_sales_15.id, src_branch_ids)
        self.assertNotIn(branch_b_tax.id, src_branch_ids)
        root_only_ids = {
            item['id'] for item in self.api('GET', f'{TAXES}?company_id={self.company.id}&limit=200').json()['items']
        }
        self.assertIn(self.sa_sales_15.id, root_only_ids)
        self.assertNotIn(branch_a_dst.id, root_only_ids)

    def test_multi_company_manager_switched_to_branch_reads_root_fiscal_positions(self):
        branch = self.env['res.company'].create({
            'name': 'Switched Session Branch', 'parent_id': self.company.id, 'country_id': self.sa.id,
        })
        root_manual = self._create_fpos('Root Manual Position')
        multi_mgr = new_test_user(
            self.env, login='multi_co_fpos_mgr', password=PASSWORD, name='Multi-Company Finance Manager',
            groups='liwan_core.group_employee', company_id=self.company.id,
            company_ids=[Command.set((self.company | branch).ids)],
        )
        finance_role = self.env.ref('liwan_finance.role_finance_manager')
        self.env['liwan.access.service']._liwan_replace_assignments(multi_mgr, [
            {'role_id': finance_role.id, 'company_id': self.company.id},
        ])
        self.env['liwan.access.assignment']._liwan_access_create({
            'user_id': multi_mgr.id, 'role_id': finance_role.id, 'company_id': branch.id,
        })
        self.authenticate('multi_co_fpos_mgr', PASSWORD)

        # Switch the multi-company manager into a branch-only session (allowed_company_ids=[branch.id]),
        # while env.user.company_ids still contains both root and branch.
        switched = self.api('POST', '/api/v1/me/company', json={'company_id': branch.id})
        self.assertEqual(switched.status_code, 200, switched.text)

        listing = self.api('GET', f'{FPOS}?limit=200')
        self.assertEqual(listing.status_code, 200, listing.text)
        items = {row['id']: row for row in listing.json()['items']}
        for pos_id, expected_protected in (
            (root_manual['id'], False),
            (self.ksa.id, True),
            (self.gcc.id, True),
        ):
            self.assertIn(pos_id, items)
            self.assertEqual(items[pos_id]['company'], {'id': self.company.id, 'name': ''})
            self.assertEqual(items[pos_id]['protected'], expected_protected)

        manual_detail = self.api('GET', f'{FPOS}/{root_manual["id"]}')
        self.assertEqual(manual_detail.status_code, 200, manual_detail.text)
        self.assertEqual(manual_detail.json()['company'], {'id': self.company.id, 'name': ''})
        self.assertFalse(manual_detail.json()['protected'])

        gcc_detail = self.api('GET', f'{FPOS}/{self.gcc.id}')
        self.assertEqual(gcc_detail.status_code, 200, gcc_detail.text)
        gcc_body = gcc_detail.json()
        self.assertEqual(gcc_body['company'], {'id': self.company.id, 'name': ''})
        self.assertTrue(gcc_body['protected'])
        export_edges = [
            edge for edge in gcc_body['mappings']
            if edge['source']['id'] == self.sa_sales_15.id and edge['destination']['id'] == self.sa_export_0.id
        ]
        self.assertEqual(len(export_edges), 1)
        self.assertTrue(export_edges[0]['protected'])

        # Ancestor mutation from the branch session remains forbidden.
        self.assertEqual(
            self.api('PATCH', f'{FPOS}/{root_manual["id"]}', json={
                'revision': manual_detail.json()['revision'], 'name': 'Forbidden Rename',
            }).status_code,
            403,
        )

        # Switching back to the root company restores the readable root company name.
        back = self.api('POST', '/api/v1/me/company', json={'company_id': self.company.id})
        self.assertEqual(back.status_code, 200, back.text)
        root_detail = self.api('GET', f'{FPOS}/{root_manual["id"]}')
        self.assertEqual(root_detail.status_code, 200, root_detail.text)
        self.assertEqual(root_detail.json()['company'], {'id': self.company.id, 'name': self.company.name})

    def test_branch_reads_the_roots_chart_setup_only_with_a_finance_capability_that_needs_it(self):
        """A branch user reads the root's taxes, tax groups, repartition lines and fiscal positions only where they hold a
        finance capability whose routes read them; stock opens those models to every internal user, so any other branch
        staff keeps the core fence. The accounts of the shared chart follow the core fence for everyone."""
        branch = self.env['res.company'].create({
            'name': 'Chart Setup Branch', 'parent_id': self.company.id, 'country_id': self.sa.id,
        })

        def one_key_role(permission):
            return self.env['liwan.access.role'].with_company(branch)._liwan_access_create({
                'key': f'finance_branch_only_{permission.replace(".", "_")}', 'name_ar': f'مفتاح واحد {permission}',
                'permission_ids': [Command.set(self.env['liwan.access.permission'].search([
                    ('key', '=', permission),
                ]).ids)],
            })

        roles = {
            'manager': self.env.ref('liwan_finance.role_finance_manager'),
            'accountant': self.env.ref('liwan_finance.role_finance_accountant'),
            'auditor': self.env.ref('liwan_finance.role_finance_auditor'),
            'taxes_only': one_key_role('finance.taxes.read'),
            'invoices_only': one_key_role('finance.invoices.read'),
            'bank_only': one_key_role('finance.bank.read'),
            'setup_only': one_key_role('finance.setup.read'),
            'partners_only': one_key_role('finance.partners.read'),
            'journals_only': one_key_role('finance.journals.read'),
            'staff': None,
        }
        holders = {'manager', 'accountant', 'auditor', 'taxes_only', 'invoices_only', 'bank_only', 'setup_only'}
        sibling = self.env['res.company'].create({
            'name': 'Chart Setup Sibling', 'parent_id': self.company.id, 'country_id': self.sa.id,
        })
        sibling_tax = self.env['account.tax'].with_company(sibling).create({
            'name': 'Sibling Private 0%', 'company_id': sibling.id, 'type_tax_use': 'sale', 'amount_type': 'percent',
            'amount': 0.0,
        })
        users = {}
        for key, role in roles.items():
            users[key] = new_test_user(
                self.env, login=f'chart_setup_{key}', password=PASSWORD, name=f'Chart Setup {key}',
                groups='liwan_core.group_employee', company_id=branch.id, company_ids=[Command.set(branch.ids)],
            )
            if role:
                self.env['liwan.access.service']._liwan_replace_assignments(users[key], [
                    {'role_id': role.id, 'company_id': branch.id},
                ])
        root_records = {
            'account.tax': self.sa_sales_15,
            'account.tax.group': self.sa_sales_15.tax_group_id,
            'account.tax.repartition.line': self.sa_sales_15.invoice_repartition_line_ids[:1],
            'account.fiscal.position': self.ksa,
        }
        root_account = self._vat_account(self.company)
        for key in roles:
            holds = key in holders
            user = users[key]
            self.env.invalidate_all()
            service = self.env['liwan.access.service'].with_user(user).with_company(branch)
            for model_name, record in root_records.items():
                self.assertTrue(record, model_name)
                companies = service._liwan_model_company_ids(model_name, 'read')
                self.assertIn(branch.id, companies, (key, model_name))
                self.assertEqual(self.company.id in companies, holds, (key, model_name))
                # A write never widens, whatever the capability.
                self.assertNotIn(self.company.id, service._liwan_model_company_ids(model_name, 'write'), (key, model_name))
                visible = self.env[model_name].with_user(user).with_company(branch).search([('id', '=', record.id)])
                self.assertEqual(bool(visible), holds, (key, model_name))
            # Only the ancestors are added: a sibling branch's own tax stays hidden from every holder.
            self.assertNotIn(sibling.id, service._liwan_model_company_ids('account.tax', 'read'), key)
            self.assertFalse(
                self.env['account.tax'].with_user(user).with_company(branch).search([('id', '=', sibling_tax.id)]), key,
            )
            # The chart accounts are not narrowed: they follow the core fence for every branch user.
            self.assertIn(self.company.id, service._liwan_model_company_ids('account.account', 'read'), key)
            self.assertTrue(
                self.env['account.account'].with_user(user).with_company(branch).search([('id', '=', root_account.id)]), key,
            )
