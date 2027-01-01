# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import TransactionCase, tagged

from .tenant_export_columns import COLUMNS
from odoo.addons.liwan_api.tests.tenant_export_support import (
    assert_columns_pinned,
    assert_contribution,
    column,
    rows_of,
)

KEYS = (
    'crm_leads', 'crm_stages', 'crm_phonecalls', 'crm_call_outcomes',
    'crm_settings', 'crm_sources', 'crm_intakes', 'crm_lead_references', 'crm_sales_requests',
    'crm_site_forms',
)


@tagged('post_install', '-at_install', 'liwan')
class TestCrmTenantExport(TransactionCase):

    def test_leads_of_every_company_are_exported(self):
        branch = self.env['res.company'].create({'name': 'Export CRM branch'})
        lead = self.env['crm.lead'].create({'name': 'Export lead', 'company_id': branch.id})
        datasets = assert_contribution(self, KEYS, {'crm_leads': ('id', 'name', 'stage_id', 'partner_id', 'company_id')})
        leads = datasets['crm_leads']
        self.assertIn(lead.id, column(leads, rows_of(leads), 'id'))
        self.assertTrue(leads['files'])

    def test_site_forms_of_every_company_are_exported_under_their_own_company(self):
        branch = self.env['res.company'].create({'name': 'Export site branch'})
        source = self.env.ref('liwan_crm.source_website')
        Form = forms = self.env['liwan.crm.site.form']
        for company in (self.env.company, branch):
            intake = self.env['crm.lead.intake'].with_company(company).create({
                'name': 'Export intake', 'mode': 'web_form', 'company_id': company.id, 'source_id': source.id,
            })
            site = self.env['liwan.integration.site'].create({'name': 'Export site', 'company_id': company.id})
            forms += Form.create({'site_id': site.id, 'name': 'pricing', 'intake_id': intake.id})
        columns = ('id', 'site_id', 'name', 'intake_id', 'company_id')
        dataset = assert_contribution(self, KEYS, {'crm_site_forms': columns})['crm_site_forms']
        exported = list(zip(*(column(dataset, rows_of(dataset), name) for name in columns), strict=True))
        for form in forms:
            self.assertIn((form.id, form.site_id.id, 'pricing', form.intake_id.id, form.company_id.id), exported)
        self.assertEqual(forms.company_id, self.env.company + branch)

    def test_view_logs_are_named_as_not_exported(self):
        technical = self.env['liwan.tenant.export.hooks']._liwan_export_technical_models()
        self.assertEqual(technical['liwan.crm.view.log'], 'log')

    def test_the_exported_columns_are_pinned(self):
        assert_columns_pinned(self, COLUMNS)
