# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.exceptions import AccessDenied
from odoo.tests import new_test_user, tagged

from odoo.addons.liwan_api.tests.common import LiwanApiCase
from odoo.addons.liwan_api.tests.support_settings import (
    SupportApprovalAsserts,
    allow_support_approvals,
)
from odoo.addons.liwan_approval_service.models.access_service import (
    MANAGER_PERMISSIONS,
)
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

SUPPORT_PASSWORD = 'operations_support_pass_123'
PROCESSES = '/api/v1/operations/processes'
SUPPORT_GROUPS = {
    'liwan_approval_service.group_cap_operations_requests_read',
    'liwan_approval_service.group_cap_operations_requests_create',
    'liwan_approval_service.group_cap_operations_monitoring_read',
    'liwan_approval_service.group_cap_operations_processes_manage',
}


@tagged('post_install', '-at_install', 'liwan')
class TestOperationsVendorSupport(SupportApprovalAsserts, LiwanApiCase):
    """Vendor support administers Operations while the tenant keeps support access enabled."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.set_support_access(True)
        cls.support = new_test_user(
            cls.env, login='operations_support_live', password=SUPPORT_PASSWORD,
            groups='liwan_core.group_vendor_support', company_id=cls.env.company.id,
            company_ids=[Command.set(cls.env.company.ids)],
        )

    @classmethod
    def set_support_access(cls, enabled):
        cls.env['liwan.entitlement.service']._liwan_profile().with_context(
            **{OPERATOR_CONTEXT: True},
        ).write({'support_access_enabled': enabled})

    def test_the_role_holds_exactly_the_manager_keys(self):
        service = self.env['liwan.access.service']
        owned = {key for key, item in service._liwan_capability_map().items() if item['owner'] == 'liwan_approval_service'}
        self.assertEqual(service._liwan_capability_keys(self.support) & owned, set(MANAGER_PERMISSIONS))

    def test_the_group_implies_exactly_the_matching_capability_groups(self):
        implied = self.env.ref('liwan_core.group_vendor_support').implied_ids.get_external_id().values()
        self.assertEqual({xmlid for xmlid in implied if xmlid.startswith('liwan_approval_service.group_cap_operations_')}, SUPPORT_GROUPS)

    def make_reviewer(self):
        reviewer = new_test_user(self.env, login='operations_reviewer', groups='liwan_core.group_employee')
        self.env['liwan.access.assignment'].create({
            'user_id': reviewer.id, 'role_id': self.env.ref('liwan_operations.role_operations_reviewer').id,
            'company_id': self.env.company.id,
        })
        return reviewer

    def process_body(self, reviewer, name='Spending'):
        return {'name': name, 'description': '', 'steps': [{'name': 'Review', 'reviewer_ids': reviewer.ids}]}

    def published(self, reviewer):
        process = self.env['liwan.operation.process'].create({'name': 'Published by the customer'})
        process.action_configure(0, process.name, '', 'approval', self.process_body(reviewer)['steps'])
        return process.action_publish(process.revision)

    def test_support_creates_configures_publishes_and_archives_no_process(self):
        reviewer = self.make_reviewer()
        process = self.published(reviewer)
        draft = self.env['liwan.operation.process'].create({'name': 'Draft'})
        self.authenticate(self.support.login, SUPPORT_PASSWORD)
        body = self.process_body(reviewer)
        for label, method, path, payload in (
            ('create', 'POST', PROCESSES, body),
            ('configure', 'PATCH', f'{PROCESSES}/{draft.id}', {**body, 'revision': draft.revision}),
            ('archive', 'POST', f'{PROCESSES}/{process.id}/archive', {'revision': process.revision}),
        ):
            with self.subTest(refused=label):
                self.assert_approval_refused(self.api(method, path, payload))
        draft.action_configure(0, 'Draft', '', 'approval', body['steps'])
        self.env.flush_all()
        self.assert_approval_refused(self.api('POST', f'{PROCESSES}/{draft.id}/publish', {'revision': draft.revision}))
        elevated = self.env(user=self.support.id, su=True)
        definition = self.env['tier.definition'].search([('operations_process_id', '=', process.id)], limit=1)
        for label, call in (
            ('stage', lambda: draft.step_ids.with_env(elevated).write({'reviewer_ids': [Command.set(self.employee.ids)]})),
            ('stage delete', lambda: draft.step_ids.with_env(elevated).unlink()),
            ('definition', lambda: definition.with_env(elevated).write({'operations_reviewer_ids': [Command.set(self.employee.ids)]})),
        ):
            with self.subTest(refused=label):
                self.assert_approval_refused_in_orm(call)
        self.env.invalidate_all()
        self.assertEqual((process.state, draft.state, draft.step_ids.reviewer_ids), ('published', 'draft', reviewer))
        self.assertFalse(self.support_entries())
        listed = self.api('GET', PROCESSES)
        self.assertEqual(listed.status_code, 200, listed.text)

    def test_support_configures_a_process_while_the_switch_is_on(self):
        reviewer = self.make_reviewer()
        allow_support_approvals(self.env)
        self.authenticate(self.support.login, SUPPORT_PASSWORD)
        created = self.api('POST', PROCESSES, self.process_body(reviewer))
        self.assertEqual(created.status_code, 200, created.text)
        process = self.env['liwan.operation.process'].browse(created.json()['id'])
        published = self.api('POST', f'{PROCESSES}/{process.id}/publish', {'revision': process.revision})
        self.assertEqual((published.status_code, published.json()['state']), (200, 'published'), published.text)
        logged = [entry.after for entry in self.support_entries() if entry.after]
        self.assertLessEqual(
            {'liwan.operation.process', 'liwan.operation.process.step', 'tier.definition'}, {after['model'] for after in logged},
        )
        # The log names whom support made a reviewer.
        self.assertIn(reviewer.ids, [
            after['values'].get('reviewer_ids') for after in logged if after['model'] == 'liwan.operation.process.step'
        ])

    def test_support_still_submits_a_request(self):
        reviewer = self.make_reviewer()
        process = self.published(reviewer)
        self.authenticate(self.support.login, SUPPORT_PASSWORD)
        created = self.api('POST', '/api/v1/operations/requests', {'process_id': process.id, 'name': 'Support request'})
        self.assertIn(created.status_code, (200, 201), created.text)
        path = f"/api/v1/operations/requests/{created.json()['id']}/submit"
        submitted = self.api('POST', path, {'revision': created.json()['revision']})
        self.assertEqual((submitted.status_code, submitted.json()['state']), (200, 'pending'), submitted.text)

    def test_without_support_access_the_login_is_refused(self):
        self.set_support_access(False)
        with self.assertRaises(AccessDenied):
            self.authenticate(self.support.login, SUPPORT_PASSWORD)
