# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Agents whose working time HR owns: the inbox reads their shifts from HR's roster and asks HR for a change."""
from datetime import timedelta

from odoo import api, fields, models

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_hr.models.hr_employee_calendar import BREAK_PERIOD
from odoo.addons.liwan_hr.models.shift_request import SHIFT_FEATURES
from odoo.addons.liwan_inbox.models.constants import TEAM_FEATURE
from odoo.addons.liwan_inbox.models.working_hours import clock

# HR owns the working time of an agent while the tenant's policy includes all of these, whether or not it may write now.
OWNERSHIP_FEATURES = (*SHIFT_FEATURES, TEAM_FEATURE)
MANAGED_BY_HR_CODE = 'shifts_managed_by_hr'
NOT_EMPLOYEE_CODE = 'agent_not_employee'
WEEK_DAYS = 7


def _clock_of(hour):
    """'HH:MM' of a roster hour (16.5 is '16:30')."""
    return clock(round(hour * 60))


class LiwanInboxAgent(models.Model):
    _inherit = 'liwan.inbox.agent'

    # ownership

    @api.model
    def _liwan_hr_roster(self):
        """HR's roster, elevated: the callers of the inbox hold no HR right. Only ids, yes or no, and times leave it."""
        return self.env['hr.employee.calendar'].sudo()

    @api.model
    def _liwan_hr_shift_owner(self, users, company):
        """{user id: employee id} of the users whose working time HR owns: the active employees of `company`."""
        included = self.env['liwan.entitlement.service']._liwan_feature_included
        if not all(included(key) for key in OWNERSHIP_FEATURES):
            return {}
        employees = self._liwan_hr_roster().env['hr.employee'].search([
            ('company_id', '=', company.id), ('user_id', 'in', users.ids), ('active', '=', True),
        ])
        return {employee.user_id.id: employee.id for employee in employees}

    @api.model
    def _liwan_hr_agent_user_ids(self, employee_ids, company):
        """{employee id: user id} of the employees of `company` who have an account, archived ones included."""
        employees = self._liwan_hr_roster().env['hr.employee'].with_context(active_test=False).search([
            ('id', 'in', employee_ids), ('company_id', '=', company.id), ('user_id', '!=', False),
        ])
        return {employee.id: employee.user_id.id for employee in employees}

    # reading

    @api.model
    def _liwan_in_shift(self, users, company, at):
        owners = self._liwan_hr_shift_owner(users, company)
        state = super()._liwan_in_shift(users.filtered(lambda user: user.id not in owners), company, at)
        if owners:
            roster = self._liwan_hr_roster()
            on_shift = roster._liwan_on_shift(roster.env['hr.employee'].browse(owners.values()), company, at)
            state.update({user_id: on_shift[employee_id] for user_id, employee_id in owners.items()})
        return state

    @api.model
    def _liwan_hr_week(self, user, company):
        """The contract's week of an agent HR owns: seven days from the caller's today, breaks left out; else []."""
        employee_id = self._liwan_hr_shift_owner(user, company).get(user.id)
        if not employee_id:
            return []
        today = fields.Date.context_today(self)
        days = [today + timedelta(days=offset) for offset in range(WEEK_DAYS)]
        roster = self._liwan_hr_roster()
        planned = roster._liwan_day_shifts(roster.env['hr.employee'].browse(employee_id), company, days)[employee_id]
        return [{
            'date': day.isoformat(),
            'shifts': [
                {'from': _clock_of(shift['hour_from']), 'to': _clock_of(shift['hour_to'])}
                for shift in planned[day]['shifts'] if shift['day_period'] != BREAK_PERIOD
            ],
        } for day in days]

    # writes

    @api.model
    def _liwan_write_shifts(self, user, company, days):
        if self._liwan_hr_shift_owner(user, company):
            raise LiwanAccessRule(MANAGED_BY_HR_CODE, 'HR manages the working time of this agent', status=409)
        return super()._liwan_write_shifts(user, company, days)

    @api.model
    def _liwan_purge_hr_owned_shifts(self):
        """Delete the stored ranges of the agents HR owns, in every company; their row and manual status stay."""
        owned = self.env['liwan.inbox.hours.range']
        for company, rows in self.search([('hours_range_ids', '!=', False)]).grouped('company_id').items():
            owners = self._liwan_hr_shift_owner(rows.user_id, company)
            for row in rows:
                if row.user_id.id in owners:
                    owned |= row.hours_range_ids
        count = len(owned)
        owned.unlink()
        return count

    # the change asked of HR

    @api.model
    def _liwan_hr_shift_request(self, user_id, company, request_id=None):
        """The caller's own request for the person, the latest unless ``request_id`` names one; an empty recordset when none.

        It is read with the caller's own rights, and it stays theirs once HR no longer owns the person: an archived
        employee and someone who no longer replies still match.
        """
        domain = [('company_id', '=', company.id), ('requested_by_id', '=', self.env.uid)]
        if request_id is not None:
            domain.append(('id', '=', request_id))
        requests = self.env['liwan.hr.shift.request'].search(domain)
        users = self._liwan_hr_agent_user_ids(requests.employee_id.ids, company)
        return requests.filtered(lambda request: users.get(request.employee_id.id) == user_id)[:1]

    @api.model
    def _liwan_request_hr_shift_change(self, user, company, date_start, date_end, note):
        """Ask HR, as the caller, to change the working time of an agent HR owns; the one producer of these requests."""
        employee_id = self._liwan_hr_shift_owner(user, company).get(user.id)
        if not employee_id:
            raise LiwanAccessRule(NOT_EMPLOYEE_CODE, 'HR does not manage the working time of this agent', status=422)
        return self.env['liwan.hr.shift.request'].with_company(company)._liwan_submit(employee_id, date_start, date_end, note)
