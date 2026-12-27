# Part of Odoo. See LICENSE file for full copyright and licensing details.
from types import SimpleNamespace
from urllib.parse import urlencode

from odoo.tests import tagged

from .common import LiwanPmoCase
from odoo.addons.liwan_pmo.controllers.project_search import (
    search_project_options,
)


@tagged('post_install', '-at_install', 'liwan')
class TestProjectSearch(LiwanPmoCase):

    def options(self, q, **query):
        response = self.api('GET', '/api/v1/projects?' + urlencode({'minimal': 1, 'q': q, 'sort': 'name', **query}))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_folded_minimal_search_preserves_arabic_and_exact_substring(self):
        project = self.env['project.project'].create({
            'name': 'إِدَارَة مَشْرُوع 0201', 'company_id': self.env.company.id, 'privacy_visibility': 'employees',
        })
        self.authenticate('api_emp', 'api_emp_pass_123')
        expected = [{'id': project.id, 'name': project.name}]
        for q in ('اداره مشروع 0201', 'إدارة مشروع 0201', 'إِدَارَة مَشْرُوع 0201', 'داره مش', '0201'):
            self.assertEqual(self.options(q), expected, q)
        self.assertEqual(self.options('مشروع اداره'), [])
        # The full list retains its original ilike semantics and exact envelope.
        full = self.api('GET', '/api/v1/projects?' + urlencode({'q': 'اداره مشروع 0201'})).json()
        self.assertEqual(set(full), {'items', 'total', 'can_create', 'can_list_archived'})
        self.assertEqual(full['items'], [])

    def test_minimal_search_literals_visibility_and_pagination(self):
        Project = self.env['project.project']
        visible = Project.create([
            {'name': name, 'company_id': self.env.company.id, 'privacy_visibility': 'employees'}
            for name in ('Search A%_B', 'Search AxxB', 'Search إِدَارَة A', 'Search إدارة B')
        ])
        Project.create({'name': 'Search إدارة Private', 'privacy_visibility': 'followers', 'company_id': self.env.company.id})
        company = self.env['res.company'].create({'name': 'Search other company'})
        Project.create({'name': 'Search إدارة Foreign', 'privacy_visibility': 'employees', 'company_id': company.id})
        self.authenticate('api_emp', 'api_emp_pass_123')
        self.assertEqual(self.options('%_'), [{'id': visible[0].id, 'name': visible[0].name}])
        first = self.options('Search اداره', limit=1)
        second = self.options('Search اداره', limit=1, offset=1)
        self.assertEqual({first[0]['id'], second[0]['id']}, set(visible[2:].ids))
        self.assertEqual(self.options('Search اداره', limit=1, offset=2), [])
        self.assertEqual(self.options('Search اداره Private'), [])
        self.assertEqual(self.options('Search اداره Foreign'), [])
        for q in ('', 'َـ'):
            page = self.options(q, limit=1)
            self.assertEqual(len(page), 1)
            self.assertEqual(set(page[0]), {'id', 'name'})

    def test_helper_requests_one_bounded_result_page(self):
        calls = []

        class Projects:
            def search_fetch(self, domain, fields, *, order, limit, offset):
                calls.append((domain, fields, order, limit, offset))
                return [SimpleNamespace(id=1001, name='إدارة 1001')]

        self.assertEqual(search_project_options(Projects(), [], 'اداره', 21, 1000), [
            {'id': 1001, 'name': 'إدارة 1001'},
        ])
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1:], (['name'], 'name, id', 21, 1000))

    def test_folded_domain_filters_before_limit_and_uses_active_translation(self):
        self.env['res.lang']._activate_lang('ar_001')
        Project = self.env['project.project']
        unrelated = Project.create([
            {'name': f'إدارة مختلف {index}', 'privacy_visibility': 'employees', 'company_id': self.env.company.id}
            for index in range(3)
        ])
        wanted = Project.create({
            'name': 'Translated project', 'privacy_visibility': 'employees', 'company_id': self.env.company.id,
        })
        wanted.with_context(lang='ar_001').name = 'إِدَارَة مَطْلُوب %_'
        caller = Project.with_user(self.employee).with_context(lang='ar_001')
        scope = [('id', 'in', (unrelated | wanted).ids)]
        self.assertEqual(search_project_options(caller, scope, 'اداره مطلوب %_', 1, 0), [
            {'id': wanted.id, 'name': 'إِدَارَة مَطْلُوب %_'},
        ])
        self.assertEqual(search_project_options(caller, scope, 'اداره مطلوب %_', 1, 1), [])
        self.assertEqual(search_project_options(caller, scope, 'Translated', 1, 0), [])
        english = caller.with_context(lang='en_US')
        self.assertEqual(search_project_options(english, scope, 'Translated', 1, 0), [
            {'id': wanted.id, 'name': 'Translated project'},
        ])
