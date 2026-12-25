# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models


class LiwanHrJob(models.Model):
    _inherit = 'hr.job'
    # An interviewer reads every applicant of the job, and stock gives them its interviewer group.
    _liwan_approval_fields = frozenset({'interviewer_ids'})
    _liwan_approval_open = {'active': 'Closing or reopening a job is recruitment work, and it keeps its interviewers.'}
    _liwan_approval_self_open = {'interviewer_ids': 'Support administers recruitment already, so it gains nothing and replaces no interviewer.'}

    def _liwan_fence_approvals(self, vals=None, *, deleted=False):
        """Stock hands a new department to the applicants of the job without a write, which may move them to another company: the
        fence is asked about each of them as if it were written."""
        super()._liwan_fence_approvals(vals, deleted=deleted)
        if vals and 'department_id' in vals:
            applicants = self.env['hr.applicant']
            applicants.browse(
                applicants._search([('job_id', 'in', self.ids)], active_test=False, bypass_access=True),
            )._liwan_fence_approvals({'department_id': vals['department_id']})
