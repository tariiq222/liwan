# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import new_test_user, tagged

from .common import LiwanPmoCase
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT


@tagged('post_install', '-at_install', 'liwan')
class TestProjectFollowers(LiwanPmoCase):

    def test_followers_and_visibility(self):
        url = f'/api/v1/projects/{self.project.id}/followers'
        self.authenticate('api_mgr', 'api_mgr_pass_123')
        self.api('PATCH', f'/api/v1/projects/{self.project.id}', {'privacy_visibility': 'followers'})
        before = {u['id'] for u in self.api('GET', url).json()}
        self.assertNotIn(self.employee.id, before)
        # employee (assigned to a task but not a follower) cannot open the project; a hidden project is not found,
        # so the refusal does not confirm that the id exists
        self.authenticate('api_emp', 'api_emp_pass_123')
        hidden = self.api('GET', f'/api/v1/projects/{self.project.id}')
        self.assertEqual((hidden.status_code, hidden.json()['code']), (404, 'not_found'))
        for path in ('/followers', '/milestones', '/register'):
            refused = self.api('GET', f'/api/v1/projects/{self.project.id}{path}')
            self.assertEqual((refused.status_code, refused.json()['code']), (404, 'not_found'), path)
        self.authenticate('api_mgr', 'api_mgr_pass_123')
        res = self.api('POST', url, {'user_id': self.employee.id})
        self.assertEqual(res.status_code, 200)
        self.assertIn(self.employee.id, {u['id'] for u in res.json()})
        self.assertEqual(set(res.json()[0]), {'id', 'name'})
        self.authenticate('api_emp', 'api_emp_pass_123')
        self.assertEqual(self.api('GET', f'/api/v1/projects/{self.project.id}').status_code, 200)
        self.assertEqual(self.api('POST', url, {'user_id': self.manager.id}).status_code, 403)
        self.authenticate('api_mgr', 'api_mgr_pass_123')
        res = self.api('DELETE', f'{url}/{self.employee.id}')
        self.assertNotIn(self.employee.id, {u['id'] for u in res.json()})
        self.assertEqual(self.api('POST', url, {'user_id': 999999}).status_code, 422)

    def test_a_project_support_manages_shows_no_support_follower(self):
        self.env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True}).write({
            'support_access_enabled': True,
        })
        support = new_test_user(
            self.env, login='followers_support', password='followers_support_pass_123', groups='liwan_core.group_vendor_support',
        )
        self.env['liwan.pmo.settings'].set_values({'default_completion_approval': 'none'})
        self.authenticate('followers_support', 'followers_support_pass_123')
        created = self.api('POST', '/api/v1/projects', {'name': 'Private by support'})
        self.assertEqual((created.status_code, created.json()['manager']['id']), (201, support.id), created.text)
        path = f"/api/v1/projects/{created.json()['id']}"
        private = self.api('PATCH', path, {'privacy_visibility': 'followers'})
        self.assertEqual(private.status_code, 200, private.text)

        def shown():
            listed = self.api('GET', f'{path}/followers')
            detail = self.api('GET', path)
            self.assertEqual((listed.status_code, detail.status_code), (200, 200), detail.text)
            self.assertEqual(detail.json()['followers_count'], len(listed.json()))
            return [item['id'] for item in listed.json()]

        # Stock follows the manager, which is what lets support read its own private project.
        project = self.env['project.project'].browse(created.json()['id'])
        self.assertIn(support.partner_id, project.message_partner_ids)
        self.assertEqual(shown(), [])
        added = self.api('POST', f'{path}/followers', {'user_id': self.employee.id})
        self.assertEqual([item['id'] for item in added.json()], [self.employee.id], added.text)
        self.assertEqual(shown(), [self.employee.id])
        # Support is never added by hand, and a row it already has can be removed.
        refused = self.api('POST', f'{path}/followers', {'user_id': support.id})
        self.assertEqual((refused.status_code, refused.json()['field']), (422, 'user_id'), refused.text)
        project.message_subscribe(partner_ids=self.manager.partner_id.ids)
        self.authenticate('api_mgr', 'api_mgr_pass_123')
        self.assertEqual(self.api('DELETE', f'{path}/followers/{support.id}').status_code, 200)
        self.assertNotIn(support.partner_id, project.message_partner_ids)
