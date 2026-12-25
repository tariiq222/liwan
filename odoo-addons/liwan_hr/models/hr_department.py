# Part of Odoo. See LICENSE file for full copyright and licensing details.
from contextlib import nullcontext

from psycopg2.errors import ForeignKeyViolation

from odoo import api, models
from odoo.exceptions import AccessError
from odoo.fields import Domain
from odoo.tools import SQL

from odoo.addons.liwan_hr.rules import LiwanHrRule

DEPARTMENT_WRITE_ERROR = 'department management capability is required'
DEPARTMENT_SCOPE_ERROR = 'department is outside the current company'
DEPARTMENT_IN_USE_CODE = 'department_in_use'
ACCESS_USER_CREATE_MARKER = 'liwan_core.access_user_create_depth'
ACCESS_USER_WRITE_MARKER = 'liwan_core.access_user_write'


class LiwanHrDepartment(models.Model):
    _inherit = 'hr.department'
    # Stock hands the department's manager to its employees, who then approve their requests.
    _liwan_approval_fields = frozenset({'manager_id'})
    _liwan_approval_open = {'active': 'The employees of an archived department keep the manager they have.'}

    def _liwan_approval_changes(self, vals):
        """Stock moves a department to the company of its new parent without a write of the company."""
        if vals and 'parent_id' in vals:
            vals = {**vals, 'company_id': self._liwan_company_after(vals).id}
        return super()._liwan_approval_changes(vals)

    def _liwan_company_after(self, vals):
        """The company this department has once VALS, which name its parent or its company, are written."""
        if 'company_id' in vals:
            return self._liwan_field_value(self._fields['company_id'], vals['company_id'])
        return self._liwan_field_value(self._fields['parent_id'], vals['parent_id']).company_id or self.company_id

    def _liwan_fence_approvals(self, vals=None, *, deleted=False):
        """Writing the parent or the company of a department, even the same one, makes stock give its company to every department
        below it: the fence is asked about each of them as if that company were written."""
        super()._liwan_fence_approvals(vals, deleted=deleted)
        if not vals or not vals.keys() & {'parent_id', 'company_id'}:
            return
        companies = {department.id: department._liwan_company_after(vals) for department in self}
        above = self
        while above:
            # bypass_access: stock moves the ones support cannot find too.
            below = self.browse(self._search(
                [('parent_id', 'in', above.ids), ('id', 'not in', list(companies))], active_test=False, bypass_access=True,
            ))
            for department in below:
                company = companies[department.parent_id.id] or department.company_id
                companies[department.id] = company
                super(LiwanHrDepartment, department)._liwan_fence_approvals({'company_id': company.id})
            above = below

    @api.model
    def _search(
        self,
        domain,
        offset=0,
        limit=None,
        order=None,
        *,
        active_test=True,
        bypass_access=False,
    ):
        if (
            not bypass_access
            and not self.env.is_superuser()
            and not self.env.user.has_group('base.group_system')
            and not self.env.cr.precommit.data.get(ACCESS_USER_CREATE_MARKER)
            and not self.env.cr.precommit.data.get(ACCESS_USER_WRITE_MARKER)
        ):
            service = self.env['liwan.access.service']
            if not service._liwan_has_operation_capability(self.env.user, 'hr.departments.read'):
                raise AccessError(DEPARTMENT_WRITE_ERROR)
            pinned = service._liwan_operation_capability_company_ids('hr.departments.read')
            domain = Domain(domain) & Domain('company_id', 'in', pinned)
        return super()._search(
            domain,
            offset=offset,
            limit=limit,
            order=order,
            active_test=active_test,
            bypass_access=bypass_access,
        )

    def check_access(self, operation):
        if (
            operation == 'read'
            and not self.env.is_superuser()
            and not self.env.user.has_group('base.group_system')
            and not self.env.cr.precommit.data.get(ACCESS_USER_CREATE_MARKER)
            and not self.env.cr.precommit.data.get(ACCESS_USER_WRITE_MARKER)
        ):
            service = self.env['liwan.access.service']
            if not service._liwan_has_operation_capability(self.env.user, 'hr.departments.read'):
                raise AccessError(DEPARTMENT_WRITE_ERROR)
            self._liwan_validate_scope(read_capability='hr.departments.read')
        return super().check_access(operation)

    def _liwan_require_admin(self):
        if not self.env['liwan.access.service']._liwan_has_capability(
            self.env.user,
            'hr.departments.manage',
        ):
            raise AccessError(DEPARTMENT_WRITE_ERROR)

    def _liwan_validate_scope(self, read_capability=None):
        if not self.ids:
            return
        self.env.cr.execute(
            SQL(
                'SELECT company_id FROM %s WHERE id = ANY(%s)',
                SQL.identifier(self._table),
                self.ids,
            ),
        )
        service = self.env['liwan.access.service']
        pinned = (service._liwan_operation_capability_company_ids(read_capability) if read_capability
                  else service._liwan_pinned_company_ids())
        if any(company_id not in pinned for (company_id,) in self.env.cr.fetchall()):
            raise AccessError(DEPARTMENT_SCOPE_ERROR)

    @staticmethod
    def _liwan_relation_id(value):
        return value.id if hasattr(value, 'id') else value

    def _liwan_validate_relations(self, vals):
        for key, model in (
            ('parent_id', 'hr.department'),
            ('manager_id', 'hr.employee'),
        ):
            if key not in vals or not vals[key]:
                continue
            record = (
                self.env[model].browse(self._liwan_relation_id(vals[key])).exists()
            )
            pinned = self.env['liwan.access.service']._liwan_pinned_company_ids()
            if not record or any(item.company_id.id not in pinned for item in record):
                raise AccessError('%s is outside the current company' % key)

    def _liwan_create(self, vals):
        self._liwan_require_admin()
        self._liwan_validate_relations(vals)
        vals = dict(vals)
        vals.setdefault('company_id', self.env.company.id)
        if vals['company_id'] != self.env.company.id:
            raise AccessError(DEPARTMENT_SCOPE_ERROR)
        with self.env.cr.savepoint():
            return super().create(vals)

    def _liwan_write(self, vals):
        self._liwan_require_admin()
        self._liwan_validate_scope()
        self._liwan_validate_relations(vals)
        with self.env.cr.savepoint(), self._liwan_marking_manager(vals):
            return super().write(vals)

    def _liwan_marking_manager(self, vals):
        """Mark the account of the manager VALS names on these departments, for the stock write that hands the manager to
        their employees: it adds the account to the time-off responsible group even when there is no employee to move.
        """
        if not self.ids or not vals.get('manager_id'):
            return nullcontext()
        return self.env['hr.employee']._liwan_marking_new_leave_managers([{'parent_id': vals['manager_id']}])

    def _liwan_usage(self):
        self.ensure_one()
        employees = (
            self.env['hr.employee']
            .with_context(active_test=False)
            .search_count(
                [
                    ('department_id', '=', self.id),
                ],
            )
        )
        children = (
            self.env['hr.department']
            .with_context(active_test=False)
            .search_count(
                [
                    ('parent_id', '=', self.id),
                ],
            )
        )
        documents = self.env['liwan.document']
        documents_count = (
            documents.with_context(active_test=False).search_count([('department_id', '=', self.id)])
            if documents._liwan_actor_allows('read') else 0
        )
        return {'employees': employees, 'children': children, 'documents': documents_count}

    def _liwan_serialized_relations(self):
        self.ensure_one()
        return self._liwan_serialized_relations_map()[self.id]

    def _liwan_serialized_relations_map(self):
        if not self.ids:
            return {}
        self._liwan_validate_scope()
        pinned = self.env['liwan.access.service']._liwan_pinned_company_ids()
        self.env.cr.execute(
            SQL(
                """
                SELECT department.id, department.parent_id, manager.id, manager.name
                  FROM hr_department department
                  LEFT JOIN hr_employee manager ON manager.id = department.manager_id
                 WHERE department.id = ANY(%s) AND department.company_id IN %s
            """,
                self.ids,
                tuple(pinned),
            ),
        )
        rows = self.env.cr.fetchall()
        if len(rows) != len(set(self.ids)):
            raise AccessError(DEPARTMENT_SCOPE_ERROR)
        text = self.env['liwan.access.service']._liwan_hr_text
        parents = {}
        managers = {}
        for department_id, parent_id, manager_id, manager_name in rows:
            parents[department_id] = parent_id or None
            managers[department_id] = (
                {'id': manager_id, 'name': text(manager_name)} if manager_id else None
            )
        self.env.cr.execute(
            SQL(
                """
                SELECT parent_id, id
                  FROM hr_department
                 WHERE parent_id = ANY(%s) AND company_id IN %s
                 ORDER BY id
            """,
                self.ids,
                tuple(pinned),
            ),
        )
        child_ids = {department_id: [] for department_id in self.ids}
        for parent_id, child_id in self.env.cr.fetchall():
            child_ids[parent_id].append(child_id)
        include_archived = self.env['liwan.access.service']._liwan_has_capability(
            self.env.user,
            'hr.employees.archive',
        )
        self.env.cr.execute(
            SQL(
                """
                SELECT version.department_id, COUNT(*)
                  FROM hr_employee employee
                  JOIN hr_version version ON version.id = employee.current_version_id
                 WHERE employee.company_id IN %s
                   AND version.department_id = ANY(%s)
                   AND (%s OR employee.active IS TRUE)
                 GROUP BY version.department_id
            """,
                tuple(pinned),
                self.ids,
                include_archived,
            ),
        )
        counts = dict.fromkeys(self.ids, 0)
        for department_id, count in self.env.cr.fetchall():
            counts[department_id] = count
        return {
            department.id: {
                'parent_id': parents[department.id],
                'manager': managers[department.id],
                'child_ids': child_ids[department.id],
                'employee_count': counts[department.id],
            }
            for department in self
        }

    def _liwan_delete(self):
        self._liwan_require_admin()
        self._liwan_validate_scope()
        usages = [(department, department._liwan_usage()) for department in self]
        for department, details in usages:
            if any(details.values()):
                raise LiwanHrRule(
                    DEPARTMENT_IN_USE_CODE,
                    'department still has employees, children, or documents',
                    details=details,
                )
        try:
            with self.env.cr.savepoint():
                super().unlink()
        except ForeignKeyViolation:
            # The FK includes hidden documents. Never inspect them with elevated
            # rights or reveal counts/names through the department delete API.
            raise LiwanHrRule(DEPARTMENT_IN_USE_CODE, 'department is in use') from None
        return True

    @api.constrains('company_id')
    def _check_plan_company(self):
        # Constraints run sudo-ed, so this sees every plan, archived ones included.
        departments = self.filtered('company_id')
        if not departments:
            return
        self.env['mail.activity.plan'].with_context(active_test=False).search([
            ('department_id', 'in', departments.ids),
        ])._check_department_company()

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.is_superuser() and not self.env.user.has_group(
            'base.group_system',
        ):
            self._liwan_require_admin()
            for vals in vals_list:
                if vals.get('company_id', self.env.company.id) != self.env.company.id:
                    raise AccessError(DEPARTMENT_SCOPE_ERROR)
                self._liwan_validate_relations(vals)
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.is_superuser() and not self.env.user.has_group(
            'base.group_system',
        ):
            self._liwan_require_admin()
            self._liwan_validate_scope()
            if vals.get('company_id', self.env.company.id) != self.env.company.id:
                raise AccessError(DEPARTMENT_SCOPE_ERROR)
            self._liwan_validate_relations(vals)
        with self._liwan_marking_manager(vals):
            return super().write(vals)

    def unlink(self):
        if not self.env.is_superuser() and not self.env.user.has_group(
            'base.group_system',
        ):
            msg = 'use_protected_liwan_hr_operation:hr_department_unlink'
            raise AccessError(msg)
        return super().unlink()
