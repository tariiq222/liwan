# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import new_test_user, tagged

from .common import LiwanPmoCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

SUPPORT_CODE = 'support_cannot_decide'


@tagged('post_install', '-at_install', 'liwan')
class TestPmoSupportDecisions(LiwanPmoCase):
    """Vendor support administers projects, holds every PMO capability and decides none of the approvals."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True}).write({
            'support_access_enabled': True,
        })
        cls.support = new_test_user(
            cls.env, login='pmo_support_dec', password='pmo_support_dec_pass_123', groups='liwan_core.group_vendor_support',
        )
        cls.sponsor = new_test_user(
            cls.env, login='pmo_sponsor_dec', password='pmo_sponsor_dec_pass_123', groups='liwan_core.group_employee',
        )
        cls.project.write({'user_id': cls.manager.id, 'liwan_sponsor_id': cls.sponsor.id})

    def assert_support_refused(self, response):
        self.assertEqual((response.status_code, response.json()['code']), (403, SUPPORT_CODE), response.text)

    def as_support(self):
        self.authenticate('pmo_support_dec', 'pmo_support_dec_pass_123')

    def test_a_submitted_charter_is_decided_by_the_sponsor_only(self):
        self.env['ir.config_parameter'].sudo().set_param(f'liwan_pmo.require_charter_approval.{self.env.company.id}', 'true')
        self.project.with_user(self.manager)._liwan_charter_submit()
        path = f'/api/v1/projects/{self.project.id}'
        self.as_support()
        seen = self.api('GET', path).json()
        self.assertEqual((seen['charter']['state'], seen['charter']['can_review']), ('submitted', False))
        token = {'expected_updated_at': seen['updated_at']}
        self.assert_support_refused(self.api('POST', f'{path}/charter/approve', token))
        self.assert_support_refused(self.api('POST', f'{path}/charter/return', {**token, 'note': 'Again'}))
        self.assertEqual(self.project.liwan_charter_state, 'submitted')
        self.authenticate('pmo_sponsor_dec', 'pmo_sponsor_dec_pass_123')
        approved = self.api('POST', f'{path}/charter/approve', token)
        self.assertEqual(approved.status_code, 200, approved.text)

    def test_a_charter_that_needs_no_approval_is_still_submitted_by_support(self):
        """The company's policy settles it, not a person: submitting it is administration."""
        self.env['ir.config_parameter'].sudo().set_param(f'liwan_pmo.require_charter_approval.{self.env.company.id}', 'false')
        self.project.with_user(self.support)._liwan_charter_submit()
        self.assertEqual(self.project.liwan_charter_state, 'approved')

    def test_the_approval_states_of_a_task_are_not_offered_to_support_and_are_refused(self):
        path = f'/api/v1/tasks/{self.task_other.id}'
        self.as_support()
        seen = self.api('GET', path).json()
        self.assertFalse(seen['can_approve'])
        self.assertNotIn('approve', seen['allowed_actions'])
        self.assertIn('write', seen['allowed_actions'])
        self.assertFalse({'approved', 'changes_requested'} & set(seen['allowed_transitions']))
        self.assertIn('waiting', seen['allowed_transitions'])
        for state in ('approved', 'changes_requested'):
            self.assert_support_refused(self.api('POST', f'{path}/transition', {'state': state}))
        self.assertEqual(self.task_other.state, '01_in_progress')
        corrected = self.api('PATCH', path, {'allocated_hours': 4})
        self.assertEqual((corrected.status_code, corrected.json()['allocated_hours']), (200, 4), corrected.text)
        moved = self.api('POST', f'{path}/transition', {'state': 'done'})
        self.assertEqual((moved.status_code, moved.json()['state']), (200, 'done'), moved.text)
        reopened = self.api('POST', f'{path}/transition', {'state': 'in_progress'})
        self.assertEqual(reopened.status_code, 200, reopened.text)
        self.authenticate('api_mgr', 'api_mgr_pass_123')
        approved = self.api('POST', f'{path}/transition', {'state': 'approved'})
        self.assertEqual((approved.status_code, approved.json()['state']), (200, 'approved'), approved.text)

    def test_support_neither_creates_nor_writes_a_task_in_an_approval_state(self):
        tasks = self.env['project.task'].with_user(self.support)
        for decide in (
            lambda: tasks.create({'name': 'Pre-approved', 'project_id': self.project.id, 'state': '03_approved'}),
            lambda: self.task_other.with_user(self.support).write({'state': '02_changes_requested'}),
        ):
            with self.assertRaises(LiwanAccessRule) as caught:
                decide()
            self.assertEqual((caught.exception.code, caught.exception.status), (SUPPORT_CODE, 403))

    def test_a_completion_request_is_decided_by_its_reviewer_only(self):
        project = self.env['project.project'].create({
            'name': 'Support completion', 'user_id': self.manager.id, 'liwan_completion_approval': 'project_manager',
        })
        task = self.env['project.task'].create({
            'name': 'Needs review', 'project_id': project.id, 'user_ids': [(4, self.employee.id)],
        })
        task.with_user(self.employee)._liwan_request_completion()
        path = f'/api/v1/tasks/{task.id}'
        self.as_support()
        seen = self.api('GET', path).json()
        self.assertTrue(seen['completion_pending'])
        self.assertFalse({'accept_completion', 'return_completion'} & set(seen['allowed_actions']))
        body = {'revision': seen['completion_revision']}
        self.assert_support_refused(self.api('POST', f'{path}/completion/accept', body))
        self.assert_support_refused(self.api('POST', f'{path}/completion/return', {**body, 'note': 'Again'}))
        self.authenticate('api_mgr', 'api_mgr_pass_123')
        accepted = self.api('POST', f'{path}/completion/accept', body)
        self.assertEqual((accepted.status_code, accepted.json()['state']), (200, 'done'), accepted.text)
