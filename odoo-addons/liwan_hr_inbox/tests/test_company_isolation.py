# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Per-request company isolation of the working time HR owns and of the changes asked for."""
from odoo import Command
from odoo.tests import new_test_user, tagged

from .common import AGENTS, BODY, FEATURES, OWNERSHIP, REQUEST, employ, sunday_schedule
from odoo.addons.liwan_api.tests.common import (
    CompanyIsolationCase,
    assert_isolation_discovery,
    cover_isolation_routes,
    set_probe_feature,
)

EXPECTED_GET_RECORD_ROUTES = 1

cover_isolation_routes((f'{AGENTS}/<int:user_id>/shift-source',), source='liwan_hr_inbox/tests/test_company_isolation.py')


@tagged('post_install', '-at_install', 'liwan')
class TestHrInboxCompanyIsolation(CompanyIsolationCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for key in FEATURES:
            set_probe_feature(cls, key)
        cls.by_tag = {'p': cls.company_p, 'p1': cls.company_p1, 'p2': cls.company_p2, 'c': cls.company_c}
        cls.agents, cls.requests = {}, {}
        for tag, company in cls.by_tag.items():
            agent = new_test_user(
                cls.env, login=f'iso_agent_{tag}', name=f'Agent {tag}', groups='liwan_core.group_employee', company_id=company.id,
                company_ids=[Command.set(company.ids)],
            )
            cls.grant(agent, company, 'inbox.conversations.read', 'inbox.conversations.reply')
            cls.grant(cls.iso_user, company, 'inbox.settings.manage')
            employee = employ(cls.env, agent, company, sunday_schedule(cls.env, company))
            cls.agents[tag] = agent
            cls.requests[tag] = cls.env[REQUEST].create({
                'company_id': company.id, 'employee_id': employee.id, 'requested_by_id': cls.iso_user.id,
                'date_start': '2030-03-03', 'note': 'Please',
            })

    @classmethod
    def grant(cls, user, company, *keys):
        name = f'iso_{user.login}_{company.id}'
        role = cls.env['liwan.access.role'].with_company(company).create({
            'key': name, 'name_ar': name, 'name_en': name, 'type': 'custom', 'assignable': True,
            'permission_ids': [Command.set(cls.env['liwan.access.permission'].search([('key', 'in', keys)]).ids)],
        })
        cls.env['liwan.access.assignment'].create({'user_id': user.id, 'role_id': role.id, 'company_id': company.id})

    def test_every_route_follows_the_working_company(self):
        for current, company in self.by_tag.items():
            self.env_in(company)
            own = self.agents[current]
            for tag, agent in self.agents.items():
                with self.subTest(working=current, record=tag):
                    source, request = f'{AGENTS}/{agent.id}/shift-source', self.requests[tag]
                    if tag == current:
                        body = self.assertVisible(source).json()
                        self.assertEqual((body['managed_by'], body['request']['id']), ('hr', request.id))
                        continue
                    self.assertHiddenEveryWay('GET', source, self.by_tag[tag].id)
                    self.assertEqual(self.api('POST', f'{AGENTS}/{agent.id}/shift-requests', BODY).status_code, 404)
                    for path in (agent, own):
                        response = self.api('POST', f'{AGENTS}/{path.id}/shift-requests/{request.id}/withdraw', {})
                        self.assertEqual(response.status_code, 404, response.text)
                    self.assertEqual(request.state, 'pending')

    def test_a_grant_in_a_branch_opens_nothing_of_the_parent(self):
        password = 'iso_branch_pass_123'
        user = new_test_user(
            self.env, login='iso_branch_manager', password=password, name='Branch manager', groups='liwan_core.group_employee',
            company_id=self.company_p.id, company_ids=[Command.set((self.company_p | self.company_p1).ids)],
        )
        self.grant(user, self.company_p1, 'inbox.settings.manage')
        self.authenticate(user.login, password)
        agent = f"{AGENTS}/{self.agents['p'].id}"
        for method, path, body in (
            ('GET', f'{agent}/shift-source', None), ('GET', OWNERSHIP, None), ('POST', f'{agent}/shift-requests', BODY),
            ('POST', f"{agent}/shift-requests/{self.requests['p'].id}/withdraw", {}),
        ):
            with self.subTest(method=method, path=path):
                self.assertEqual(self.api(method, path, body).status_code, 403)

    def test_discovery_covers_every_get_record_route(self):
        assert_isolation_discovery(self, 'liwan_hr_inbox', EXPECTED_GET_RECORD_ROUTES)
