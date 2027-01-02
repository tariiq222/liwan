# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Run the demo policy itself without an Odoo registry or external service."""
import runpy
import unittest
from pathlib import Path
from types import SimpleNamespace

POLICY = Path(__file__).resolve().parents[1] / 'odoo-addons/liwan_platform/models/demo_policy.py'


class TestDemoPolicy(unittest.TestCase):
    def setUp(self):
        self.policy = runpy.run_path(str(POLICY))

    def test_business_permissions_remain_and_sensitive_permissions_are_removed(self):
        allows = self.policy['capability_allowed']
        for key in ('pmo.projects.manage', 'hr.employees.read', 'hr.leave.request', 'crm.leads.manage',
                    'crm.settings.read', 'sales.orders.manage', 'finance.invoices.post',
                    'inbox.conversations.read', 'telephony.use', 'telephony.calls.read_all', 'integrations.read', 'payments.orders.read'):
            self.assertTrue(allows(key), key)
        for key in ('access.users.grant', 'access.roles.manage', 'settings.company.manage',
                    'crm.settings.manage', 'crm.leads.export', 'crm.leads.import', 'hr.payroll.config',
                    'documents.access.manage', 'payments.providers.manage', 'integrations.manage',
                    'finance.zatca.submit', 'mail.domain.manage', 'ai.settings.manage'):
            self.assertFalse(allows(key), key)

    def test_business_requests_and_entry_remain_while_sensitive_routes_close(self):
        allows = self.policy['request_allowed']
        for method, path in (
            ('GET', '/api/v1/me'), ('POST', '/api/v1/auth/device'), ('POST', '/api/v1/auth/verify'),
            ('POST', '/api/v1/me/company'), ('PATCH', '/api/v1/me/appearance'),
            ('GET', '/api/v1/setup/progress'), ('PUT', '/api/v1/setup/progress'),
            ('GET', '/api/v1/crm/settings'), ('POST', '/api/v1/crm/leads'),
            ('GET', '/api/v1/hr/employees'), ('PATCH', '/api/v1/tasks/42'),
            ('GET', '/api/v1/integrations/connections'),
        ):
            self.assertTrue(allows(path, method), (method, path))
        for method, path in (
            ('POST', '/api/v1/admin/users'), ('GET', '/api/v1/admin/roles'),
            ('POST', '/api/v1/me/password'), ('GET', '/api/v1/me/devices'),
            ('PATCH', '/api/v1/me/profile'), ('POST', '/api/v1/me/mobile/code'),
            ('POST', '/api/v1/integrations/keys'), ('GET', '/api/v1/integrations/keys'),
            ('POST', '/api/v1/integrations/sites'), ('GET', '/api/v1/integrations/sites'),
            ('GET', '/api/v1/integrations/sites/1'), ('PUT', '/api/v1/integrations/sites/1/components/crm.lead_form'),
            ('GET', '/api/v1/integrations/site-components'),
            ('GET', '/api/v1/integrations/site-components/crm.lead_form/options/name'),
            ('GET', '/api/v1/public/sales/orders/1'), ('POST', '/api/v1/integration/crm/leads'),
            ('POST', '/api/v1/sales/orders/1/share-link'), ('POST', '/api/v1/finance/invoices/1/send'),
            ('GET', '/api/v1/crm/export'), ('GET', '/api/v1/inbox/conversations/export.csv'),
            ('POST', '/api/v1/crm/imports/preview'), ('POST', '/api/v1/hr/employees/1/documents'),
            ('PATCH', '/api/v1/crm/settings'), ('POST', '/api/v1/helpdesk/intakes'),
            ('POST', '/api/v1/tasks/42/attachments'), ('GET', '/api/v1/hr/payroll/runs/1/wps'),
            ('POST', '/api/v1/hr/payroll/runs/1/wps-file'),
        ):
            self.assertFalse(allows(path, method), (method, path))

    def test_staff_metadata_and_existing_feature_gate_contracts_do_not_widen_the_visitor(self):
        allows = self.policy['request_allowed']
        self.assertTrue(allows('/api/v1/integrations/keys', 'GET', restricted=False))
        self.assertFalse(allows('/api/v1/integrations/keys', 'POST', restricted=False))
        self.assertTrue(allows('/api/v1/ai/settings', 'PATCH', restricted=False))
        self.assertTrue(allows('/api/v1/integrations/oauth/meta/start', 'POST', restricted=False))
        self.assertFalse(allows('/api/v1/integrations/oauth/meta/start', 'POST'))
        self.assertFalse(allows('/api/v1/ai/settings', 'PATCH'))
        self.assertTrue(allows('/api/v1/inbox/conversations/search', 'POST', reading=True))
        self.assertFalse(allows('/api/v1/inbox/conversations/search', 'POST'))
        self.assertTrue(allows('/api/v1/inbox/tags', 'POST', feature_closed=True))
        self.assertTrue(allows('/api/v1/integrations/keys', 'POST', feature_closed=True))
        self.assertFalse(allows('/api/v1/inbox/tags', 'POST'))
        for restricted in (False, True):
            self.assertFalse(allows('/api/v1/admin/users', 'POST', restricted=restricted))
            self.assertFalse(allows('/api/v1/tasks/1/attachments', 'POST', restricted=restricted))

    def test_tenant_only_route_metadata_does_not_create_a_feature_gate(self):
        endpoint = SimpleNamespace(_liwan_feature_keys=None, _liwan_feature_operation='read')
        self.assertEqual(self.policy['route_feature_gate'](endpoint), ('read', (), 'all'))
        self.assertEqual(self.policy['route_feature_gate'](SimpleNamespace()), (None, (), 'all'))

    def test_public_callback_exception_requires_the_exact_registered_route_and_authorizer(self):
        machine = self.policy['machine_callback']
        payment = '/api/v1/public/payments/hooks/<string:code>/<string:kind>'
        self.assertTrue(machine('public', payment))
        self.assertFalse(machine('user', payment))
        self.assertFalse(machine('public', '/api/v1/public/payments/hooks/other'))
        self.assertFalse(machine('public', '/api/v1/public/sales/quotations/<int:order_id>'))
