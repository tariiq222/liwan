# Part of Odoo. See LICENSE file for full copyright and licensing details.
from contextlib import contextmanager, nullcontext

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.fields import Domain
from odoo.tools import SQL

from odoo.addons.liwan_core.models.protected_write import marked
from odoo.addons.liwan_hr.models.hr_version import (
    CONTRACT_GROUPS,
    OFFBOARDING_GROUPS,
    PAYROLL_CONTRACT_GROUPS,
    PAYROLL_OFFBOARDING_GROUPS,
)
from odoo.addons.liwan_hr.rules import LiwanHrRule
from odoo.addons.liwan_platform.models.read_only_guard import assert_writable

EMPLOYEE_WRITE_ERROR = 'employee management capability is required'
EMPLOYEE_SCOPE_ERROR = 'employee is outside the current company'
INVALID_FIELD_CODE = 'invalid_field'
ACCESS_USER_CREATE_MARKER = 'liwan_core.access_user_create_depth'
ACCESS_USER_WRITE_MARKER = 'liwan_core.access_user_write'
# The accounts stock may add to or take from the time-off responsible group during one of its own steps.
LEAVE_MANAGER_MARKER = 'liwan_hr.leave_manager_user_ids'
# The stock employee bank-account block: salary payment data, so it sits behind the payroll capability only.
# Stock gates these fields on hr.group_hr_user, which the employee management capability implies without any
# payroll right; this addon closes them there, on the field-access hook Odoo documents for exactly this.
PAYROLL_ONLY_EMPLOYEE_FIELDS = frozenset({
    'bank_account_ids',
    'primary_bank_account_id',
    'is_trusted_bank_account',
    'has_multiple_bank_accounts',
    'salary_distribution',
})


def _liwan_payroll_field_allowed(env):
    """Whether the caller holds the payroll read capability: the single grant of the employer-side pay data."""
    return env.su or env['liwan.access.service']._liwan_has_operation_capability(env.user, 'hr.payroll.read')


# Every model that records what an employee did or was paid; an employee with a row in any of them
# is archived, never deleted. A version beyond the one every employee is created with counts too.
# A shift assignment counts once it has a date: the open-ended row without dates is the one the
# planning engine seeds for every employee (its overlap constraint allows only one such row).
EMPLOYEE_HISTORY_MODELS = (
    ('hr.leave', []),
    ('hr.leave.allocation', []),
    ('hr.work.entry', []),
    ('hr.payslip', []),
    ('liwan.hr.payroll.eos.settlement', []),
    ('liwan.hr.compensation', []),
    ('liwan.hr.plan.run', []),
    ('liwan.hr.shift.request', []),
    ('hr.employee.calendar', ['|', ('date_start', '!=', False), ('date_end', '!=', False)]),
)


class LiwanHrEmployee(models.Model):
    _inherit = 'hr.employee'
    # The link to an account and what stock keeps in step with that account's contact, whose email gets the sign-in codes
    # of an account whose login is no email address.
    # ``user_id`` is a stored copy of the resource's, so another resource is another account too.
    _liwan_account_fields = frozenset({'user_id', 'resource_id', 'work_contact_id', 'work_email'})
    # Who approves the employee's requests, and the address an account made for the employee later would sign in with,
    # which stock takes from the work contact.
    _liwan_approval_fields = frozenset({'parent_id', 'leave_manager_id', 'work_email', 'work_contact_id'})
    _liwan_approval_open = {
        'active': 'Support archives employees and leaves their accounts open, so an archived manager still decides; stock taking'
                  ' one off somebody else is a write of that employee, which counts.',
    }

    # Version fields behind a group are redeclared on the employee, like stock hr does.
    contract_date_start = fields.Date(
        related='version_id.contract_date_start', readonly=False,
        inherited=True, groups=PAYROLL_CONTRACT_GROUPS)
    contract_date_end = fields.Date(
        related='version_id.contract_date_end', readonly=False,
        inherited=True, groups=PAYROLL_CONTRACT_GROUPS)
    date_start = fields.Date(
        related='version_id.date_start', inherited=True, groups=PAYROLL_CONTRACT_GROUPS)
    date_end = fields.Date(
        related='version_id.date_end', inherited=True, groups=PAYROLL_CONTRACT_GROUPS)
    trial_date_end = fields.Date(
        related='version_id.trial_date_end', readonly=False,
        inherited=True, groups=CONTRACT_GROUPS)
    contract_type_id = fields.Many2one(
        related='version_id.contract_type_id', readonly=False,
        inherited=True, groups=CONTRACT_GROUPS)
    identification_expiration_date = fields.Date(
        related='version_id.identification_expiration_date', readonly=False,
        inherited=True, groups=CONTRACT_GROUPS)
    notice_period_days = fields.Integer(
        related='version_id.notice_period_days', readonly=False,
        inherited=True, groups=CONTRACT_GROUPS)
    # The departure block: readable and writable with the offboarding read capability too;
    # the payroll read capability reads the reason and the date for the end of service.
    departure_reason_id = fields.Many2one(
        related='version_id.departure_reason_id', readonly=False,
        inherited=True, groups=PAYROLL_OFFBOARDING_GROUPS)
    departure_description = fields.Html(
        related='version_id.departure_description', readonly=False,
        inherited=True, groups=OFFBOARDING_GROUPS)
    departure_date = fields.Date(
        related='version_id.departure_date', readonly=False,
        inherited=True, groups=PAYROLL_OFFBOARDING_GROUPS)

    def _liwan_concerns_other_account(self, changes):
        """The employee is, or becomes, linked to another person's account or on that account's contact.

        The contact counts without a link: stock leaves a contact two employees share out of the work email, so the
        employee would keep another address and a later ordinary edit would write it onto the account.
        """
        user = self.env.user
        contacts = (self.work_contact_id | changes.get('work_contact_id', self.work_contact_id)) - user.partner_id
        users = self.user_id | changes.get('user_id', self.user_id) | changes.get('resource_id', self.resource_id).user_id
        return bool(users - user) or contacts._liwan_has_account()

    def _liwan_approval_baseline(self, name):
        """A new employee may have no manager or the department's own, whom the customer chose, and that manager's account.

        The work email of a new employee is free: the administrator confirms the address when making the account.
        """
        if name == 'parent_id':
            return self.parent_id and self.department_id.manager_id
        if name == 'leave_manager_id':
            return self.leave_manager_id and self.parent_id.user_id
        if name in ('work_email', 'work_contact_id'):
            return self[name]
        return super()._liwan_approval_baseline(name)

    def _liwan_approval_matters(self, changes):
        """Another work contact alone matters when it brings another address; stock keeps the address without a contact."""
        if changes.keys() != {'work_contact_id'}:
            return True
        contact = changes['work_contact_id'][1]
        return bool(contact) and (contact.email or False) != (self.work_email or False)

    def _liwan_approval_changes(self, vals):
        """The company of an employee is a stored copy of its resource's: another resource changes it without a write of it."""
        if vals and vals.get('resource_id') and 'company_id' not in vals:
            resource = self._liwan_field_value(self._fields['resource_id'], vals['resource_id'])
            vals = {**vals, 'company_id': resource.company_id.id}
        return super()._liwan_approval_changes(vals)

    def _liwan_fence_approvals(self, vals=None, *, deleted=False):
        """Deleting a manager empties the manager of an employee or a department too, through the foreign key and without
        a write: the fence is asked about each of them as if it were written."""
        super()._liwan_fence_approvals(vals, deleted=deleted)
        if not deleted:
            return

        def managed(model, field):
            # The foreign key empties archived rows and those of any company; the caller may not find them all.
            records = self.env[model]
            return records.browse(records._search([(field, 'in', self.ids)], active_test=False, bypass_access=True))
        (managed('hr.employee', 'parent_id') - self)._liwan_fence_approvals({'parent_id': False})
        managed('hr.department', 'manager_id')._liwan_fence_approvals({'manager_id': False})

    def _liwan_without_unchanged_manager(self, vals):
        """VALS without a manager that stays the same, for a caller who may name nobody.

        Stock takes any ``parent_id`` it is sent for a choice, and gives that manager the time-off approval of an employee
        who has no approver. A form that sends the manager back chooses nobody.
        """
        if 'parent_id' not in vals or self.env['liwan.access.service']._liwan_may_change_approval_settings():
            return vals
        field = self._fields['parent_id']
        if any(employee._liwan_field_value(field, vals['parent_id']) != employee.parent_id for employee in self):
            return vals
        return {name: value for name, value in vals.items() if name != 'parent_id'}

    @api.model
    def _liwan_marking_new_leave_managers(self, vals_list):
        """Mark the accounts VALS_LIST names, for the stock code that adds them to the time-off responsible group: the
        approver, and the account of the manager, whom stock takes for an approver."""
        managers = self.browse(vals['parent_id'] for vals in vals_list if vals.get('parent_id'))
        approvers = {vals['leave_manager_id'] for vals in vals_list if vals.get('leave_manager_id')}
        return marked(self.env, {LEAVE_MANAGER_MARKER: approvers.union(managers.user_id.ids)})

    def _liwan_marking_leave_managers(self, vals):
        """Mark the accounts VALS names on these employees. Without an employee nobody is named, and the marks stay as they
        are: stock writes a new manager on no employee too, when all of them have another approver or a department has none
        to move, and the write that names the manager marked the account.
        """
        return self._liwan_marking_new_leave_managers([vals]) if self.ids else nullcontext()

    @contextmanager
    def _liwan_telling_leave_deciders(self, vals):
        """Tell whoever decides the waiting leave requests of the employees a write of VALS gives another time-off approver.

        Stock also changes the approver with the manager, whom the department gives.
        """
        if not {'leave_manager_id', 'parent_id', 'department_id'} & vals.keys():
            yield
            return
        before = {employee.id: employee.leave_manager_id for employee in self}
        yield
        changed = self.filtered(lambda employee: employee.leave_manager_id != before[employee.id])
        if changed:
            self.env['hr.leave']._liwan_notify_waiting([('employee_id', 'in', changed.ids)])

    @api.model
    def _search(
        self, domain, offset=0, limit=None, order=None, *,
        active_test=True, bypass_access=False, **kwargs,
    ):
        if (
            not bypass_access
            and not self.env.is_superuser()
            and not self.env.user.has_group('base.group_system')
            and not self.env.cr.precommit.data.get(ACCESS_USER_CREATE_MARKER)
            and not self.env.cr.precommit.data.get(ACCESS_USER_WRITE_MARKER)
        ):
            service = self.env['liwan.access.service']
            if not service._liwan_has_operation_capability(self.env.user, 'hr.employees.read'):
                raise AccessError(EMPLOYEE_WRITE_ERROR)
            pinned = service._liwan_operation_capability_company_ids('hr.employees.read')
            domain = Domain(domain) & Domain('company_id', 'in', pinned)
        return super()._search(
            domain, offset=offset, limit=limit, order=order,
            active_test=active_test, bypass_access=bypass_access, **kwargs,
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
            if not service._liwan_has_operation_capability(self.env.user, 'hr.employees.read'):
                raise AccessError(EMPLOYEE_WRITE_ERROR)
            self._liwan_validate_scope(read_capability='hr.employees.read')
        return super().check_access(operation)

    @api.model
    def _has_field_access(self, field, operation):
        """Keep the stock employee bank accounts behind the payroll capability for every caller.

        Stock grants these fields to hr.group_hr_user, which the employee management capability implies, so an HR
        manager without any payroll right would read an employee's salary IBANs. The payroll read capability is
        the only grant here: the compensation record stays the single source of what payroll pays to, and this
        override keeps the stock field from being a second one.
        """
        if field.name in PAYROLL_ONLY_EMPLOYEE_FIELDS:
            return _liwan_payroll_field_allowed(self.env)
        return super()._has_field_access(field, operation)

    def _compute_leave_status(self):
        """An absence and its return date stay empty for a tenant that may not read HR.

        R9: the stock method reads ``hr.leave`` elevated. The public employee, the user, the partner and the presence
        state derive theirs from it, and stock sends the return date with the author of every chat message.
        """
        if self.env['liwan.entitlement.service']._liwan_feature_read('hr.enabled'):
            super()._compute_leave_status()
            return
        self.update({'leave_date_from': False, 'leave_date_to': False, 'current_leave_state': False, 'is_absent': False})

    def _liwan_has_capability(self, capability):
        service = self.env['liwan.access.service']
        return service._liwan_has_capability(
            self.env.user, capability, company=service._liwan_native_hire_company(),
        )

    @api.ondelete(at_uninstall=False)
    def _unlink_except_employee_history(self):
        """Only an employee with no history at all, such as a record made by mistake, can be deleted."""
        # ondelete runs before the ORM flushes, and the queries below are built by the ORM but run on
        # the cursor: flush first so a pending change (a reassigned row) is seen.
        self.env.flush_all()
        employee_ids = tuple(self.ids)
        # bypass_access: the caller may lack read access to payroll, leave, planning or version rows,
        # which must not let the delete through; the queries only tell whether a row exists.
        searches = [
            self.env[model]._search(
                Domain('employee_id', 'in', employee_ids) & Domain(extra),
                active_test=False, bypass_access=True,
            ).subselect('employee_id')
            for model, extra in EMPLOYEE_HISTORY_MODELS
            if model in self.env  # the planning bridge is an optional addon
        ]
        # A version beyond the one every employee is created with.
        extra_versions = self.env['hr.version']._search(
            [('employee_id', 'in', employee_ids)], active_test=False, bypass_access=True,
        ).subselect('employee_id')
        history = SQL(' UNION ALL ').join(searches)
        self.env.cr.execute(SQL(
            'SELECT 1 FROM (%s) AS history UNION ALL '
            'SELECT 1 FROM (SELECT employee_id FROM (%s) AS versions GROUP BY employee_id '
            'HAVING COUNT(*) > 1) AS many_versions LIMIT 1',
            history, extra_versions,
        ))
        if self.env.cr.rowcount:
            raise UserError(self.env._(
                'An employee with history cannot be deleted. Archive the employee instead.',
            ))

    def _liwan_require_capability(self, capability):
        if not self._liwan_has_capability(capability):
            raise AccessError(EMPLOYEE_WRITE_ERROR)

    def _liwan_validate_scope(self, read_capability=None):
        if not self.ids:
            return
        service = self.env['liwan.access.service']
        pinned = (service._liwan_operation_capability_company_ids(read_capability) if read_capability
                  else service._liwan_pinned_company_ids())
        self.env.cr.execute(SQL(
            'SELECT company_id FROM %s WHERE id = ANY(%s)',
            SQL.identifier(self._table), self.ids,
        ))
        if any(company_id not in pinned for company_id, in self.env.cr.fetchall()):
            raise AccessError(EMPLOYEE_SCOPE_ERROR)

    def _liwan_validate_mutation(self):
        self._liwan_require_capability('hr.employees.manage')
        self._liwan_validate_scope()

    def _liwan_relation_refs(self):
        self.ensure_one()
        self._liwan_validate_scope()
        self.env.cr.execute(
            '''
                SELECT department.id, department.name, manager.id, manager.name
                  FROM hr_employee employee
                  LEFT JOIN hr_version version ON version.id = employee.current_version_id
                  LEFT JOIN hr_department department ON department.id = version.department_id
                  LEFT JOIN hr_employee manager ON manager.id = employee.parent_id
                 WHERE employee.id = %s AND employee.company_id IN %s
            ''',
            [self.id, tuple(self.env['liwan.access.service']._liwan_pinned_company_ids())],
        )
        row = self.env.cr.fetchone()
        if not row:
            raise AccessError(EMPLOYEE_SCOPE_ERROR)
        text = self.env['liwan.access.service']._liwan_hr_text
        return {
            'department': {'id': row[0], 'name': text(row[1])} if row[0] else None,
            'manager': {'id': row[2], 'name': text(row[3])} if row[2] else None,
        }

    def write(self, vals):
        # Keep the archive capability separate while preventing a caller with
        # only that capability from using the generic ORM write path.
        if not self.env.is_superuser():
            self._liwan_require_capability('hr.employees.manage')
            self._liwan_validate_scope()
            if 'user_id' in vals or 'active' in vals:
                raise LiwanHrRule(
                    INVALID_FIELD_CODE,
                    'user access is managed by the access actions',
                    field='user_id',
                )
        if 'company_id' in vals:
            self._liwan_refuse_company_move_with_records(vals['company_id'])
        vals = self._liwan_without_unchanged_manager(vals)
        with self._liwan_marking_leave_managers(vals), self._liwan_telling_leave_deciders(vals):
            return super().write(vals)

    def _liwan_refuse_company_move_with_records(self, company_id):
        """A warning, an insurance enrollment or a shift request belongs to the employee's company: moving the employee would orphan it."""
        moving = self.filtered(lambda employee: employee.company_id.id != company_id)
        if not moving:
            return
        for table in ('liwan_hr_warning', 'liwan_hr_insurance_enrollment', 'liwan_hr_shift_request'):
            self.env.cr.execute(SQL('SELECT 1 FROM %s WHERE employee_id IN %s LIMIT 1', SQL.identifier(table), tuple(moving.ids)))
            if self.env.cr.fetchone():
                raise ValidationError(self.env._(
                    'An employee with administrative warnings, insurance records or shift change requests cannot move to another company.',
                ))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.is_superuser():
            self._liwan_require_capability('hr.employees.manage')
            for vals in vals_list:
                if 'user_id' in vals or 'active' in vals:
                    raise LiwanHrRule(
                        INVALID_FIELD_CODE,
                        'user access is managed by the access actions',
                        field='user_id',
                    )
                company_id = vals.get('company_id')
                company = self.env['liwan.access.service']._liwan_native_hire_company() or self.env.company
                if company_id and company_id != company.id:
                    raise AccessError(EMPLOYEE_SCOPE_ERROR)
        with self._liwan_marking_new_leave_managers(vals_list):
            return super().create(vals_list)

    def _liwan_create(self, vals):
        self._liwan_require_capability('hr.employees.manage')
        company_id = vals.get('company_id') or self.env.company.id
        company = self.env['res.company'].browse(company_id)
        if not company.exists() or company != self.env.company:
            raise AccessError(EMPLOYEE_SCOPE_ERROR)
        vals = dict(vals)
        vals['company_id'] = company.id
        vals.pop('user_id', None)
        with self.env.cr.savepoint(), self._liwan_marking_new_leave_managers([vals]):
            return super().create(vals)

    def _liwan_write(self, vals):
        self._liwan_validate_mutation()
        vals = dict(vals)
        if 'user_id' in vals or 'active' in vals:
            raise LiwanHrRule(INVALID_FIELD_CODE, 'user access is managed by the access actions', field='user_id')
        vals = self._liwan_without_unchanged_manager(vals)
        with self.env.cr.savepoint(), self._liwan_marking_leave_managers(vals), self._liwan_telling_leave_deciders(vals):
            return super().write(vals)

    def _liwan_exit_blockers(self):
        """What keeps these employees from leaving the company, as ``{code, message, details}`` dicts.

        ``departure_missing`` (no departure date), ``departure_future`` (the date has not come), ``custody_open`` (active equipment still assigned) and
        ``settlement_missing`` (no confirmed final settlement for the current departure). ``details`` names
        the employees (and equipment) concerned. The clearance checklist is deliberately not a blocker.

        Departure recording belongs to base HR, so its missing date always blocks archiving.
        Equipment and settlement blockers apply only while their resolving sub-features are enabled:
        ``hr.assets`` returns the equipment and ``hr.payroll`` confirms the settlement.
        """
        blockers = []
        departed = self.filtered('departure_date')
        undeparted = self - departed
        if undeparted:
            blockers.append(self._liwan_exit_blocker(
                'departure_missing', self.env._('Record the departure date of the employee first.'), undeparted,
            ))
        today = fields.Date.context_today(self)
        upcoming = departed.filtered(lambda employee: employee.departure_date > today)
        if upcoming:
            # The employee still works until that day: archiving closes the account, so it waits for the date.
            blockers.append(self._liwan_exit_blocker(
                'departure_future',
                self.env._('The employee leaves on %(date)s; archive them on or after that date.',
                           date=fields.Date.to_string(min(upcoming.mapped('departure_date')))),
                upcoming, departure_date=fields.Date.to_string(min(upcoming.mapped('departure_date'))),
            ))
        # Explicit ``active``: the archive path searches with ``active_test=False``, which must not turn
        # archived equipment that still names the employee into an open custody.
        equipment = self.env['maintenance.equipment'].browse()
        if self._liwan_exit_feature('hr.assets'):
            equipment = equipment.search([('employee_id', 'in', self.ids), ('active', '=', True)])
        if equipment:
            blockers.append(self._liwan_exit_blocker(
                'custody_open', self.env._('Return the equipment assigned to the employee first.'),
                equipment.employee_id, equipment_ids=equipment.ids,
            ))
        unsettled = self.browse()
        if self._liwan_exit_feature('hr.payroll'):
            confirmed = self.env['liwan.hr.payroll.eos.settlement']._liwan_confirmed_employee_ids(departed)
            unsettled = departed.filtered(lambda employee: employee.id not in confirmed)
        if unsettled:
            blockers.append(self._liwan_exit_blocker(
                'settlement_missing', self.env._('Confirm the final settlement of the employee first.'), unsettled,
            ))
        return blockers

    def _liwan_exit_feature(self, key):
        """Whether the tenant may write ``key``: the check the ``requires_feature`` routes of that area make."""
        return self.env['liwan.entitlement.service']._liwan_feature_write(key)

    def _liwan_exit_blocker(self, code, message, employees, **details):
        return {'code': code, 'message': message, 'details': {'employee_ids': employees.ids, **details}}

    def _liwan_before_archive(self):
        """Run inside the archive savepoint, before the rows are deactivated: disable the linked accounts.

        Vendor support changes no account, so its archive leaves them open and tells the customer's administrators.
        """
        service = self.env['liwan.access.service']
        linked = self.filtered('user_id')
        if service._liwan_is_vendor_support(self.env.user):
            for employee in linked:
                service._liwan_keep_employee_account(employee.id, employee.user_id)
            return
        for employee in linked:
            service._liwan_disable_employee_account(
                employee.id,
                employee.user_id.id,
                service._liwan_user_version(employee.user_id),
            )

    def _liwan_assert_lifecycle_writable(self, vals):
        """Employee SQL writes (archive, account link) skip the ORM write fence; apply it to both rows they change."""
        for records in (self, self.mapped('resource_id')):
            assert_writable(records, 'write', vals)

    def _liwan_archive(self):
        self._liwan_require_capability('hr.employees.archive')
        self._liwan_validate_scope()
        self._liwan_assert_lifecycle_writable({'active': False})
        with self.env.cr.savepoint():
            for blocker in self._liwan_exit_blockers():
                raise LiwanHrRule(
                    blocker['code'], blocker['message'], field='employee_id', details=blocker['details'],
                )
            self._liwan_before_archive()
            # The resource model is deliberately protected against generic
            # active writes. Update the two stored columns here as the
            # capability-scoped archive operation after the before-archive
            # extension point has run.
            resource_ids = self.mapped('resource_id').ids
            self.env.cr.execute(
                'UPDATE resource_resource SET active = FALSE WHERE id = ANY(%s)',
                [resource_ids],
            )
            self.env.cr.execute(
                'UPDATE hr_employee SET active = FALSE WHERE id = ANY(%s)',
                [self.ids],
            )
            resources = self.mapped('resource_id')
            resources.invalidate_recordset(['active'])
            resources.modified(['active'])
            self.invalidate_recordset(['active'])
            self.modified(['active'])
        return True

    def _liwan_unarchive(self):
        self._liwan_require_capability('hr.employees.archive')
        self._liwan_validate_scope()
        self._liwan_assert_lifecycle_writable({'active': True})
        with self.env.cr.savepoint():
            resource_ids = self.mapped('resource_id').ids
            self.env.cr.execute(
                'UPDATE resource_resource SET active = TRUE WHERE id = ANY(%s)',
                [resource_ids],
            )
            self.env.cr.execute(
                'UPDATE hr_employee SET active = TRUE WHERE id = ANY(%s)',
                [self.ids],
            )
            resources = self.mapped('resource_id')
            resources.invalidate_recordset(['active'])
            resources.modified(['active'])
            self.invalidate_recordset(['active'])
            self.modified(['active'])
        return True


class LiwanHrResource(models.Model):
    _inherit = 'resource.resource'
    # ``hr.employee.user_id`` is a stored copy of this field.
    _liwan_account_fields = frozenset({'user_id'})
    _liwan_account_owner = 'user_id'
    # Nothing of the resource itself: its company places the employee.
    _liwan_approval_fields = frozenset()

    def _liwan_fence_approvals(self, vals=None, *, deleted=False):
        """``hr.employee.company_id`` is a stored copy too: the fence is asked about the employee as if it were written. One who
        already holds the new company is the one whose own change, already asked about, reaches the resource here."""
        super()._liwan_fence_approvals(vals, deleted=deleted)
        if vals and 'company_id' in vals:
            employees = self.env['hr.employee']
            employees.browse(
                employees._search([('resource_id', 'in', self.ids)], active_test=False, bypass_access=True),
            )._liwan_fence_approvals({'company_id': vals['company_id']})

    def write(self, vals):
        if not self.env.is_superuser():
            # Stock HR lifecycle code may write the current value while
            # creating or synchronising a resource. Reject only an actual
            # sensitive transition so those normal writes remain valid while
            # generic resource ORM callers cannot link, unlink, archive, or
            # restore an employee behind the protected HR actions. Material
            # resources (rooms, devices) are not employees and archive freely.
            for resource in self:
                if 'user_id' in vals and vals['user_id'] != resource.user_id.id:
                    msg = 'employee user access is managed by the access actions'
                    raise AccessError(msg)
                if (
                    resource.resource_type == 'user'
                    and 'active' in vals and bool(vals['active']) != bool(resource.active)
                ):
                    msg = 'employee activity is managed by the HR actions'
                    raise AccessError(msg)
        return super().write(vals)


class LiwanHrEmployeePublic(models.Model):
    _inherit = 'hr.employee.public'

    @api.model
    def _search(
        self, domain, offset=0, limit=None, order=None, *,
        active_test=True, bypass_access=False,
    ):
        if (
            not bypass_access
            and not self.env.is_superuser()
            and not self.env.user.has_group('base.group_system')
            and not self.env.cr.precommit.data.get(ACCESS_USER_CREATE_MARKER)
            and not self.env.cr.precommit.data.get(ACCESS_USER_WRITE_MARKER)
        ):
            service = self.env['liwan.access.service']
            if not service._liwan_has_operation_capability(self.env.user, 'hr.employees.read'):
                raise AccessError(EMPLOYEE_WRITE_ERROR)
            pinned = service._liwan_operation_capability_company_ids('hr.employees.read')
            domain = Domain(domain) & Domain('company_id', 'in', pinned)
        return super()._search(
            domain, offset=offset, limit=limit, order=order,
            active_test=active_test, bypass_access=bypass_access,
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
            if not service._liwan_has_operation_capability(self.env.user, 'hr.employees.read'):
                raise AccessError(EMPLOYEE_WRITE_ERROR)
            pinned = service._liwan_operation_capability_company_ids('hr.employees.read')
            if self.ids:
                self.env.cr.execute(SQL(
                    'SELECT company_id FROM %s WHERE id = ANY(%s)',
                    SQL.identifier(self._table), self.ids,
                ))
            if self.ids and any(company_id not in pinned for company_id, in self.env.cr.fetchall()):
                raise AccessError(EMPLOYEE_SCOPE_ERROR)
        return super().check_access(operation)

    def _liwan_relation_refs(self):
        self.ensure_one()
        self.check_access('read')
        self.env.cr.execute(
            '''
                SELECT department.id, department.name, manager.id, manager.name
                  FROM hr_employee_public employee
                  LEFT JOIN hr_department department ON department.id = employee.department_id
                  LEFT JOIN hr_employee_public manager ON manager.id = employee.parent_id
                 WHERE employee.id = %s AND employee.company_id IN %s
            ''',
            [self.id, tuple(self.env['liwan.access.service']._liwan_pinned_company_ids())],
        )
        row = self.env.cr.fetchone()
        if not row:
            raise AccessError(EMPLOYEE_SCOPE_ERROR)
        text = self.env['liwan.access.service']._liwan_hr_text
        return {
            'department': {'id': row[0], 'name': text(row[1])} if row[0] else None,
            'manager': {'id': row[2], 'name': text(row[3])} if row[2] else None,
        }
