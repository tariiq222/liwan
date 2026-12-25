# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models


class LiwanHrJob(models.Model):
    _inherit = 'hr.job'
    # An interviewer reads every applicant of the job, and stock gives them its interviewer group.
    _liwan_approval_fields = frozenset({'interviewer_ids'})
    _liwan_approval_open = {'active': 'Closing or reopening a job is recruitment work, and it keeps its interviewers.'}
    _liwan_approval_self_open = {'interviewer_ids': 'Support administers recruitment already, so it gains nothing and replaces no interviewer.'}

    def _liwan_fence_approvals(self, vals=None, *, deleted=False):
        """Writing the department or the company of a job, even the same one, makes stock give its applicants the company of the
        job, or the caller's when it has none: the fence is asked about each of them as if that company were written."""
        super()._liwan_fence_approvals(vals, deleted=deleted)
        if not vals or not vals.keys() & {'department_id', 'company_id'}:
            return
        applicants = self.env['hr.applicant']
        for job in self:
            company = job._liwan_field_value(job._fields['company_id'], vals['company_id']) if 'company_id' in vals else job.company_id
            applicants.browse(
                applicants._search([('job_id', '=', job.id)], active_test=False, bypass_access=True),
            )._liwan_fence_approvals({'company_id': (company or self.env.company).id})
