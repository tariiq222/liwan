# Part of Odoo. See LICENSE file for full copyright and licensing details.
from types import SimpleNamespace
from urllib.parse import urlencode

from odoo.tests import tagged

from .common import LiwanPmoCase
from odoo.addons.liwan_pmo.controllers.project_search import (
    fold_project_name,
    project_name_candidate_domain,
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

    def test_helper_walks_bounded_candidates_beyond_201_and_1001(self):
        records = [SimpleNamespace(id=index, name=f'إِدَارَة {index:04d}') for index in range(1, 1002)]
        calls = []

        class Candidates:
            def search_fetch(self, domain, fields, *, order, limit, offset):
                if fields != ['name']:
                    raise AssertionError(fields)
                calls.append((domain, order, limit, offset))
                return records[offset:offset + limit]

        self.assertEqual(search_project_options(Candidates(), [], 'اداره 1001', 21, 0), [
            {'id': 1001, 'name': records[1000].name},
        ])
        self.assertTrue(all(limit == 200 for _domain, _order, limit, _offset in calls))
        self.assertEqual([offset for _domain, _order, _limit, offset in calls], [0, 200, 400, 600, 800, 1000])
        calls.clear()
        page = search_project_options(Candidates(), [], 'اداره', 21, 200)
        self.assertEqual([item['id'] for item in page], list(range(201, 222)))
        self.assertEqual([offset for _domain, _order, _limit, offset in calls], [0, 200])
        self.assertEqual(search_project_options(Candidates(), [], 'اداره', 21, 1000), [
            {'id': 1001, 'name': records[1000].name},
        ])
        self.assertEqual(search_project_options(Candidates(), [], 'اداره', 21, 1001), [])

    def test_fold_and_candidate_domain_are_bounded_for_marks_and_repeated_letters(self):
        self.assertEqual(fold_project_name('آأإٱ ا ىئ ي ةه ؤو ـَُِّْٰ TEST'), 'اااا ا يي ي هه وو  test')
        domain = project_name_candidate_domain(fold_project_name('آ' * 1000 + '%_'))
        self.assertEqual(len(domain), 11)  # one alef alternative group and two literal characters
        self.assertIn(('name', 'ilike', r'\%'), domain)
        self.assertIn(('name', 'ilike', r'\_'), domain)
        self.assertEqual(project_name_candidate_domain(fold_project_name('َـ')), [])
        self.assertLessEqual(len(project_name_candidate_domain('abcdefghijklmnopqrstuvwxyz')), 8)
