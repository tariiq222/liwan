# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models


class LiwanHrJob(models.Model):
    _inherit = 'hr.job'
    # An interviewer reads every applicant of the job, and stock gives them its interviewer group.
    _liwan_approval_fields = frozenset({'interviewer_ids'})
    _liwan_approval_open = {'active': 'Closing or reopening a job is recruitment work, and it keeps its interviewers.'}
    _liwan_approval_self_open = {'interviewer_ids': 'Support administers recruitment already, so it gains nothing and replaces no interviewer.'}
