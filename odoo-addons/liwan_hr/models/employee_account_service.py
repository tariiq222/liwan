# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.tools import SQL, email_normalize

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule


class LiwanAccessHrService(models.AbstractModel):
    _inherit = 'liwan.access.service'

    @api.model
    def _liwan_hr_readable(self):
        """Whether the tenant may read HR data; the account routes expose none of it otherwise."""
        try:
            return self.env['liwan.entitlement.service'].require_read('hr.enabled')
        except LiwanAccessRule:
            return False

    @api.model
    def _liwan_account_filter_keys(self):
        keys = super()._liwan_account_filter_keys()
        return keys | {'department_id'} if self._liwan_hr_readable() else keys

    @api.model
    def _liwan_account_user_domain(self, filters):
        domain = super()._liwan_account_user_domain(filters)
        department = filters.get('department_id')
        if not department:
            return domain
        if not self._liwan_has_capability(self.env.user, 'hr.departments.read'):
            msg = 'forbidden'
            raise LiwanAccessRule(msg, status=403)
        if not (department.isascii() and department.isdecimal() and int(department) > 0):
            msg = 'invalid'
            raise LiwanAccessRule(
                msg, 'department_id must be a positive integer', field='department_id',
            )
        self.env.cr.execute(
            """
            SELECT employee.user_id
              FROM hr_employee employee
              JOIN hr_version version ON version.id = employee.current_version_id
             WHERE employee.company_id = %s
               AND employee.user_id IS NOT NULL
               AND version.department_id = %s
            """,
            [self.env.company.id, int(department)],
        )
        return [*domain, ('id', 'in', [user_id for (user_id,) in self.env.cr.fetchall()])]

    @api.model
    def _liwan_account_extra_fields(self, user_ids):
        extra = super()._liwan_account_extra_fields(user_ids)
        if not self._liwan_hr_readable():
            return extra
        linked = self._liwan_linked_employees(user_ids)
        for user_id in user_ids:
            employee = linked.get(user_id)
            extra[user_id]['employee'] = (
                {key: employee[key] for key in ('id', 'name', 'department')}
                if employee
                else None
            )
        return extra

    @api.model
    def _liwan_account_email_follows_login(self, user):
        # The contact of a granted employee is the HR work contact: its email is the work email.
        return super()._liwan_account_email_follows_login(user) and not self._liwan_linked_employees([user.id]).get(user.id)

    @api.model
    def _liwan_assert_account_reactivation(self, user):
        super()._liwan_assert_account_reactivation(user)
        employee = self._liwan_linked_employees([user.id]).get(user.id)
        if employee and not employee['active']:
            msg = 'employee_archived'
            raise LiwanAccessRule(msg, status=409)

    @api.model
    def _liwan_linked_employees(self, user_ids, company=None):
        """User id -> the HR employee linked to it in COMPANY, the current company by default (read below the HR ACLs)."""
        self._liwan_require_capability('access.users.read')
        return self._liwan_company_linked_employees(user_ids, company)

    @api.model
    def _liwan_company_linked_employees(self, user_ids, company=None):
        """The same map without a capability check: the membership hooks run after the route's own grant check."""
        if not user_ids:
            return {}
        self.env.cr.execute(
            """
            SELECT e.user_id, e.id, e.name, d.id, d.name, e.active
              FROM hr_employee e
              LEFT JOIN hr_version v ON v.id = e.current_version_id
              LEFT JOIN hr_department d ON d.id = v.department_id
             WHERE e.user_id = ANY(%s) AND e.company_id = %s
            """,
            [list(user_ids), (company or self.env.company).id],
        )
        return {
            user_id: {
                'id': employee_id,
                'name': self._liwan_hr_text(name),
                'department': (
                    {'id': department_id, 'name': self._liwan_hr_text(department_name)}
                    if department_id
                    else None
                ),
                'active': bool(active),
            }
            for user_id, employee_id, name, department_id, department_name, active
            in self.env.cr.fetchall()
        }

    @api.model
    def _liwan_employee_row(self, employee_id, company=None):
        self.env.cr.execute(
            """
            SELECT e.id, e.name, e.work_email, e.work_contact_id, e.user_id, e.active
              FROM hr_employee e
             WHERE e.id = %s AND e.company_id = %s
             LIMIT 1
            """,
            [employee_id, (company or self.env.company).id],
        )
        return self.env.cr.fetchone()

    @api.model
    def _liwan_employee_account_candidates(self, filters, limit, offset):
        self._liwan_require_capability('access.users.grant')
        conditions = [SQL('e.company_id = %s', self.env.company.id)]
        if filters.get('q'):
            needle = f"%{filters['q']}%"
            conditions.append(SQL('(e.name ILIKE %s OR e.work_email ILIKE %s)', needle, needle))
        if filters.get('department_id'):
            conditions.append(SQL('v.department_id = %s', filters['department_id']))
        if filters.get('employee_id'):
            conditions.append(SQL('e.id = %s', filters['employee_id']))
        if filters.get('status'):
            conditions.append(SQL('e.active IS %s', filters['status'] == 'active'))
        clause = SQL(' AND ').join(conditions)
        self.env.cr.execute(SQL(
            """
            SELECT e.id, e.name, d.id, d.name, e.work_email,
                   e.active, e.user_id, u.active
              FROM hr_employee e
              LEFT JOIN hr_version v ON v.id = e.current_version_id
              LEFT JOIN hr_department d ON d.id = v.department_id
              LEFT JOIN res_users u ON u.id = e.user_id
             WHERE %s
             ORDER BY e.name, e.id
             LIMIT %s OFFSET %s
            """,
            clause, limit, offset,
        ))
        rows = self.env.cr.fetchall()
        self.env.cr.execute(SQL(
            """SELECT COUNT(*)
                  FROM hr_employee e
                  LEFT JOIN hr_version v ON v.id = e.current_version_id
                 WHERE %s""",
            clause,
        ))
        return {
            'items': [
                {
                    'id': employee_id,
                    'name': self._liwan_hr_text(name),
                    'department': (
                        {
                            'id': department_id,
                            'name': self._liwan_hr_text(department_name),
                        }
                        if department_id
                        else None
                    ),
                    'work_email': email_normalize(work_email) or None,
                    'active': bool(employee_active),
                    'user_id': user_id or None,
                    'access_active': bool(user_active) if user_id else None,
                }
                for (
                    employee_id,
                    name,
                    department_id,
                    department_name,
                    work_email,
                    employee_active,
                    user_id,
                    user_active,
                ) in rows
            ],
            'total': self.env.cr.fetchone()[0],
        }

    @api.model
    def _liwan_grant_employee_account(self, employee_id, login, assignments):
        self._liwan_require_capability('access.users.grant')
        row = self._liwan_employee_row(employee_id)
        if not row:
            msg = 'not_found'
            raise LiwanAccessRule(msg, 'employee is not available', status=404)
        _id, name, _work_email, partner_id, user_id, active = row
        if not active:
            msg = 'employee_archived'
            raise LiwanAccessRule(msg, field='employee_id')
        if user_id:
            msg = 'account_exists'
            raise LiwanAccessRule(msg, field='employee_id', status=409)
        if not partner_id:
            msg = 'employee_contact_required'
            raise LiwanAccessRule(msg, field='employee_id')
        user = self._liwan_invite_account(name, login, assignments, partner_id=partner_id)
        self._liwan_link_employee(employee_id, user.id)
        self.env['liwan.access.audit']._liwan_log(
            'user.employee_linked', user, before=None, after={'employee_id': employee_id},
        )
        return user

    @api.model
    def _liwan_link_employee(self, employee_id, user_id, company=None):
        """Point the employee of COMPANY (the current company by default) at USER_ID, or at nobody when it is falsy."""
        # Raw SQL below: the account fence never sees this write.
        self._liwan_require_account_administrator()
        # ``hr.employee.user_id`` is a stored related field whose source is
        # ``resource.resource.user_id``. Update both columns so the private
        # link preserves the stock HR relation and its search index.
        company_id = (company or self.env.company).id
        # The SQL below skips the ORM write fence, so a read-only branch or account is refused here.
        # No record is read: the actor may lack employee read access, and the company is the one the SQL is scoped to.
        self.env['hr.employee']._liwan_assert_lifecycle_writable({'company_id': company_id, 'user_id': user_id})
        user_id = user_id or None
        # A pending ORM write on either row must reach the database first, or the cache would hide it from the SQL.
        self.env['hr.employee'].flush_model()
        self.env['resource.resource'].flush_model()
        self.env.cr.execute(
            """
            UPDATE resource_resource
               SET user_id = %s
             WHERE id = (SELECT resource_id FROM hr_employee WHERE id = %s AND company_id = %s)
               AND company_id = %s
            RETURNING id
            """,
            [user_id, employee_id, company_id, company_id],
        )
        resource_ids = [row[0] for row in self.env.cr.fetchall()]
        self.env.cr.execute(
            'UPDATE hr_employee SET user_id = %s WHERE id = %s AND company_id = %s',
            [user_id, employee_id, company_id],
        )
        if self.env.cr.rowcount != 1:
            msg = 'not_found'
            raise LiwanAccessRule(msg, 'employee is not available', status=404)
        employee = self.env['hr.employee'].browse(employee_id)
        resource = self.env['resource.resource'].browse(resource_ids)
        resource.invalidate_recordset(['user_id'])
        resource.modified(['user_id'])
        employee.invalidate_recordset(['user_id'])
        employee.modified(['user_id'])

    @api.model
    def _liwan_membership_link_employee(self, user, company, employee_id):
        """Link the employee of COMPANY to the existing account USER, in place of a second account."""
        super()._liwan_membership_link_employee(user, company, None)
        if employee_id is None:
            return
        self.env['liwan.entitlement.service'].require('hr.enabled')
        row = self._liwan_employee_row(employee_id, company)
        if not row:
            msg = 'not_found'
            raise LiwanAccessRule(msg, 'employee is not available', status=404)
        _id, _name, _work_email, _partner_id, linked_user_id, active = row
        if not active:
            msg = 'employee_archived'
            raise LiwanAccessRule(msg, field='employee_id')
        if linked_user_id and linked_user_id != user.id:
            msg = 'account_exists'
            raise LiwanAccessRule(msg, field='employee_id', status=409)
        if linked_user_id:
            return
        if self._liwan_company_linked_employees([user.id], company).get(user.id):
            msg = 'employee_exists'
            raise LiwanAccessRule(msg, 'the account is linked to another employee of this company', field='employee_id', status=409)
        self._liwan_link_employee(employee_id, user.id, company)
        self.env['liwan.access.audit']._liwan_log(
            'user.employee_linked', user, before=None, after={'employee_id': employee_id}, company=company,
        )

    @api.model
    def _liwan_membership_unlink_employee(self, user, company):
        super()._liwan_membership_unlink_employee(user, company)
        employee = self._liwan_company_linked_employees([user.id], company).get(user.id)
        if employee:
            employee_id = employee['id']
            self._liwan_link_employee(employee_id, False, company)
            self.env['liwan.access.audit']._liwan_log(
                'user.employee_unlinked', user, before={'employee_id': employee_id}, after=None, company=company,
            )

    @api.model
    def _liwan_keep_employee_account(self, employee_id, user):
        """Vendor support archives EMPLOYEE_ID: record that the open account USER stays as it is.

        Its holder signs in until an administrator of the customer acts, so the entry goes to the log of the root company,
        where the administrators who are told read it.
        """
        self._liwan_require_capability('hr.employees.archive')
        self._liwan_assert_user_scope(user)
        if not user.active:
            return
        kept = {'active': True, 'employee_id': employee_id}
        self.env['liwan.access.audit']._liwan_log(
            'employee.archived_access_kept', user, before=kept, after=kept, company=self._liwan_policy_company(),
        )
        self._liwan_support_kept_account(user)

    @api.model
    def _liwan_disable_employee_account(
        self, employee_id, user_id, expected_user_version,
    ):
        self._liwan_require_capability('hr.employees.archive')
        user = self.env['res.users'].browse(user_id).exists()
        if not user:
            msg = 'not_found'
            raise LiwanAccessRule(msg, status=404)
        self._liwan_assert_user_scope(user)
        if user == self.env.user:
            msg = 'self_access_change'
            raise LiwanAccessRule(msg)
        if user.has_group('liwan_core.group_vendor_support'):
            msg = 'protected_user'
            raise LiwanAccessRule(msg, status=403)
        self._liwan_lock_company(user.company_id)
        self.env.invalidate_all()
        self._liwan_require_capability('hr.employees.archive')
        user = (
            self.env['res.users']
            .with_context(active_test=False)
            .browse(user.id)
            .exists()
        )
        self._liwan_assert_user_scope(user)
        self._liwan_check_user_version(user, expected_user_version)
        self._liwan_assert_user_scope(user)
        if not user.active:
            # Archiving must still succeed for an account already disabled elsewhere;
            # nothing changed, so there is no second audit event.
            return
        if self._liwan_has_capability(
            user,
            'access.users.assign_roles',
            company=user.company_id,
        ):
            self._liwan_assert_admin_survives(user.company_id, excluding_user=user)
        user._liwan_access_write({'active': False}, 'hr.employees.archive')
        self.env['liwan.access.audit']._liwan_log(
            'employee.archived_access_disabled',
            user,
            before={'active': True, 'employee_id': employee_id},
            after={'active': False, 'employee_id': employee_id},
        )
        self._liwan_bump_policy(user.company_id)
        self.env.cr.postcommit.add(self.env.registry.clear_cache)
