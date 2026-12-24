# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models


class LiwanHrJob(models.Model):
    _inherit = 'hr.job'
    # An interviewer reads every applicant of the job, and stock gives them its interviewer group.
    _liwan_approval_fields = frozenset({'interviewer_ids'})
