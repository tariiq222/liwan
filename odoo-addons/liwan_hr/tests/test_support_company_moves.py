# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.fields import Command
from odoo.tests import tagged

from .common import LiwanHrCase, live_support_user
from odoo.addons.liwan_api.tests.support_settings import (
    SupportApprovalAsserts,
    allow_support_approvals,
)

DEPARTMENTS = '/api/v1/hr/departments'


@tagged('post_install', '-at_install', 'liwan')
class TestSupportMovesNothingThroughStock(SupportApprovalAsserts, LiwanHrCase):
    """Stock changes who decides without a write of the row: the write of support that causes it is what the fence holds."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.support = live_support_user(cls.env, 'stock_moves_support')
        cls.home = cls.env.company
        cls.branch = cls.env['res.company'].create({'name': 'Stock moves branch', 'parent_id': cls.home.id})
        cls.support.company_ids = [Command.link(cls.branch.id)]

    def as_support(self, record):
        return record.with_env(self.env(user=self.support.id, su=True))

    def employee_of(self, name, **values):
        return self.env['hr.employee'].create({'name': name, 'company_id': self.home.id, **values})

    def assert_company_held(self, row, move, target):
        """MOVE takes ROW to the company TARGET: refused while the switch is off, recorded once while it is on."""
        origin = row.company_id
        self.env.flush_all()
        self.assert_approval_refused_in_orm(move)
        self.env.flush_all()
        self.env.invalidate_all()
        self.assertEqual(row.company_id, origin)
        self.assertFalse(self.support_entries())
        allow_support_approvals(self.env)
        move()
        self.env.flush_all()
        self.assertEqual(row.company_id, target)
        logged, entry = {'model': row._name, 'record_id': row.id}, self.support_entries()
        self.assertEqual(len(entry), 1)
        self.assertEqual(
            (entry.before, entry.after),
            ({**logged, 'values': {'company_id': origin.id}}, {**logged, 'values': {'company_id': target.id}}),
        )

    # --- departments ---------------------------------------------------------------------------------------

    def test_support_moves_no_department_to_a_branch_through_its_parent(self):
        department, parent, sibling = self.env['hr.department'].create([
            {'name': name, 'company_id': company.id}
            for name, company in (('Moved', self.home), ('Of the branch', self.branch), ('Of the same company', self.home))
        ])
        department.manager_id = self.employee_of('Head')
        self.env.flush_all()
        self.authenticate(self.support.login, f'{self.support.login}_pass_123')
        path = f'{DEPARTMENTS}/{department.id}'
        self.assert_approval_refused(self.api('PATCH', path, {'parent_id': parent.id}))
        self.env.invalidate_all()
        self.assertEqual((department.company_id, department.parent_id.ids), (self.home, []))
        # The hierarchy of one company stays open.
        for parent_id in (sibling.id, None):
            placed = self.api('PATCH', path, {'parent_id': parent_id})
            self.assertEqual((placed.status_code, placed.json()['parent_id']), (200, parent_id), placed.text)
        self.env.invalidate_all()
        self.assert_company_held(
            department, lambda: self.as_support(department).write({'parent_id': parent.id}), self.branch,
        )

    def test_support_moves_no_department_below_the_one_it_edits(self):
        """The form sends the parent back with every edit, and stock then hands the company down again."""
        departments = self.env['hr.department']
        parent = departments.create({'name': 'Of the branch', 'company_id': self.branch.id})
        child = departments.create({
            'name': 'Of the main company', 'company_id': self.home.id, 'parent_id': parent.id,
            'manager_id': self.employee_of('Head').id,
        })
        grandchild = departments.create({'name': 'Below it', 'company_id': self.home.id, 'parent_id': child.id})
        below = child | grandchild
        self.env.flush_all()
        self.assertEqual(below.company_id, self.home, 'precondition')
        self.authenticate(self.support.login, f'{self.support.login}_pass_123')
        path, form = f'{DEPARTMENTS}/{parent.id}', {'name': 'Renamed', 'parent_id': None}
        self.assert_approval_refused(self.api('PATCH', path, form))
        self.assert_approval_refused_in_orm(lambda: self.as_support(parent).write({'company_id': self.branch.id}))
        self.env.flush_all()
        self.env.invalidate_all()
        self.assertEqual((parent.name, below.company_id), ('Of the branch', self.home))
        self.assertFalse(self.support_entries())
        allow_support_approvals(self.env)
        renamed = self.api('PATCH', path, form)
        self.assertEqual(renamed.status_code, 200, renamed.text)
        self.env.flush_all()
        self.env.invalidate_all()
        self.assertEqual(below.company_id, self.branch)
        self.assertEqual(
            sorted((entry.after['record_id'], entry.before['values'], entry.after['values']) for entry in self.support_entries()),
            [(row.id, {'company_id': self.home.id}, {'company_id': self.branch.id}) for row in below.sorted('id')],
        )

    def test_support_renames_a_department_that_moves_nothing_below_it(self):
        departments = self.env['hr.department']
        parent = departments.create({'name': 'Parent', 'company_id': self.home.id})
        child = departments.create({
            'name': 'Child', 'company_id': self.home.id, 'parent_id': parent.id, 'manager_id': self.employee_of('Head').id,
        })
        grandchild = departments.create({'name': 'Grandchild', 'company_id': self.home.id, 'parent_id': child.id})
        self.env.flush_all()
        self.authenticate(self.support.login, f'{self.support.login}_pass_123')
        for department, parent_id in ((parent, None), (child, parent.id)):
            with self.subTest(renamed=department.name):
                name = f'{department.name} renamed'
                renamed = self.api('PATCH', f'{DEPARTMENTS}/{department.id}', {'name': name, 'parent_id': parent_id})
                self.assertEqual((renamed.status_code, renamed.json().get('name')), (200, name), renamed.text)
        self.env.invalidate_all()
        self.assertEqual((parent | child | grandchild).company_id, self.home)
        self.assertFalse(self.support_entries())

    # --- recruitment ---------------------------------------------------------------------------------------

    def test_support_moves_no_applicant_to_a_branch_through_the_job(self):
        job, neighbour, elsewhere = self.env['hr.job'].create([
            {'name': name, 'company_id': company.id}
            for name, company in (('Position', self.home), ('Same company', self.home), ('Of the branch', self.branch))
        ])
        department = self.env['hr.department'].create({'name': 'Recruiting', 'company_id': self.home.id})
        applicant = self.env['hr.applicant'].create({'partner_name': 'Applicant', 'job_id': job.id, 'company_id': self.home.id})
        self.env.flush_all()
        self.as_support(applicant).write({'job_id': neighbour.id})
        self.as_support(applicant).write({'department_id': department.id})
        self.as_support(neighbour).write({'department_id': department.id})
        self.env.flush_all()
        self.assertEqual((applicant.job_id, applicant.company_id), (neighbour, self.home))
        self.assertFalse(self.support_entries())
        self.assert_company_held(
            applicant, lambda: self.as_support(applicant).write({'job_id': elsewhere.id}), self.branch,
        )

    def test_support_moves_no_applicant_without_a_job_through_the_department(self):
        """Stock then takes the company the caller works in."""
        department = self.env['hr.department'].create({'name': 'Recruiting', 'company_id': self.home.id})
        applicant = self.env['hr.applicant'].create({'partner_name': 'No position', 'company_id': self.branch.id})
        self.assert_company_held(
            applicant, lambda: self.as_support(applicant).write({'department_id': department.id}), self.home,
        )

    def test_support_moves_no_applicant_through_the_department_of_a_job_without_a_company(self):
        department = self.env['hr.department'].create({'name': 'Recruiting', 'company_id': self.home.id})
        job = self.env['hr.job'].create({'name': 'Shared position', 'company_id': False})
        applicant = self.env['hr.applicant'].create({
            'partner_name': 'Of the branch', 'job_id': job.id, 'company_id': self.branch.id,
        })
        self.assert_company_held(
            applicant, lambda: self.as_support(job).write({'department_id': department.id}), self.home,
        )

    def test_support_moves_no_applicant_through_the_company_of_the_job(self):
        """Stock gives it to the applicants again even when the job keeps it."""
        job = self.env['hr.job'].create({'name': 'Position', 'company_id': self.home.id})
        applicant = self.env['hr.applicant'].create({
            'partner_name': 'Of the branch', 'job_id': job.id, 'company_id': self.branch.id,
        })
        self.assert_company_held(
            applicant, lambda: self.as_support(job).write({'company_id': self.home.id}), self.home,
        )

    # --- employees -----------------------------------------------------------------------------------------

    def test_support_moves_no_employee_through_the_company_of_its_resource(self):
        employee = self.employee_of('Moved by the resource')
        self.assert_company_held(
            employee, lambda: self.as_support(employee.resource_id).write({'company_id': self.branch.id}), self.branch,
        )

    def test_support_moves_no_employee_through_another_resource(self):
        employee = self.employee_of('Moved by a swap')
        neighbour, elsewhere = self.env['resource.resource'].create([
            {'name': 'Moved by a swap', 'company_id': company.id} for company in (self.home, self.branch)
        ])
        self.env.flush_all()
        self.as_support(employee).write({'resource_id': neighbour.id})
        self.env.flush_all()
        self.assertEqual((employee.resource_id, employee.company_id), (neighbour, self.home))
        self.assertFalse(self.support_entries())
        self.assert_company_held(
            employee, lambda: self.as_support(employee).write({'resource_id': elsewhere.id}), self.branch,
        )

    def test_a_company_written_on_the_employee_is_recorded_once(self):
        """The write reaches the resource too, which asks about the employee again."""
        employee = self.employee_of('Moved by itself')
        self.assert_company_held(
            employee, lambda: self.as_support(employee).write({'company_id': self.branch.id}), self.branch,
        )

    def test_support_keeps_the_resource_of_nobody(self):
        room = self.env['resource.resource'].create({'name': 'Room', 'resource_type': 'material', 'company_id': self.home.id})
        self.as_support(room).write({'company_id': self.branch.id})
        self.assertEqual(room.company_id, self.branch)
        self.assertFalse(self.support_entries())

    # --- work contacts -------------------------------------------------------------------------------------

    def merge(self, source, destination, *, named=True):
        """Support merges SOURCE into DESTINATION; stock keeps the last one when no destination is NAMED."""
        wizard = self.as_support(self.env['base.partner.merge.automatic.wizard'])
        wizard._merge((source | destination).ids, destination.with_env(wizard.env) if named else None)

    def test_support_merges_no_work_contact_into_another_address(self):
        """The merge repoints the employee with raw SQL, archived or not."""
        contact, target, twin = self.env['res.partner'].create([
            {'name': 'Work contact', 'email': 'kept@example.com'},
            {'name': 'Another person', 'email': 'other@example.com'},
            {'name': 'Same address', 'email': 'kept@example.com'},
        ])
        employee = self.employee_of('Merged', work_contact_id=contact.id, work_email='kept@example.com')
        self.env.flush_all()
        self.assertFalse(contact.user_ids)
        for active in (True, False):
            employee.active = active
            self.env.flush_all()
            for named in (True, False):
                with self.subTest(active=active, named=named):
                    self.assert_approval_refused_in_orm(lambda: self.merge(contact, target, named=named))
                    self.env.invalidate_all()
                    self.assertEqual(employee.work_contact_id, contact)
        employee.active = True
        # The same address moves nobody, and the contact of nobody stays free to merge.
        self.merge(contact, twin)
        spare = self.env['res.partner'].create({'name': 'Spare', 'email': 'spare@example.com'})
        self.merge(spare, target)
        self.env.invalidate_all()
        self.assertEqual(employee.work_contact_id, twin)
        self.assertFalse((contact | spare).exists())
        self.assertFalse(self.support_entries())
        allow_support_approvals(self.env)
        self.merge(twin, target)
        self.env.invalidate_all()
        self.assertEqual(employee.work_contact_id, target)
        entry = self.support_entries()
        self.assertEqual(
            (entry.before, entry.after['values']),
            ({'model': 'hr.employee', 'record_id': employee.id, 'values': {'work_contact_id': twin.id}}, {'work_contact_id': target.id}),
        )

    def test_support_moves_no_work_email_through_the_phone_of_the_contact(self):
        """Stock keeps the address of an employee out of a shared contact, and copies both when the phone changes later."""
        contact = self.env['res.partner'].create({'name': 'Shared', 'email': 'shared@example.com', 'phone': '+966110000001'})
        first, employee = (self.employee_of(name, work_contact_id=contact.id) for name in ('First', 'Second'))
        self.env.flush_all()
        self.env.invalidate_all()
        employee.work_email = 'own@example.com'
        first.work_contact_id = False
        self.env.flush_all()
        self.env.invalidate_all()
        self.assertEqual((employee.work_email, contact.email), ('own@example.com', 'shared@example.com'), 'precondition')
        self.assert_approval_refused_in_orm(lambda: self.as_support(contact).write({'phone': '+966110000002'}))
        self.as_support(contact).write({'name': 'Renamed'})
        self.env.flush_all()
        self.env.invalidate_all()
        self.assertEqual((employee.work_email, contact.name), ('own@example.com', 'Renamed'))
        self.assertFalse(self.support_entries())
