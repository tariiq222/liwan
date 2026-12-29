# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The offboarding departure register adds clearance to the base departure."""
from .run import run_activities
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_hr.serializers.hr_departure import (
    dump_departure as dump_base_departure,
)

CLEARED_CHOICES = {'true': True, 'false': False}


def dump_clearance(run):
    if not run:
        return {'run_id': None, 'done': 0, 'total': 0}
    activities = run_activities(run)
    return {
        'run_id': run.id,
        'done': len(activities.filtered(lambda activity: activity.state == 'done')),
        'total': len(activities),
    }


def dump_departure(employee, clearance_run):
    return {**dump_base_departure(employee), 'clearance': dump_clearance(clearance_run)}


def clearance_done(run):
    """Whether every step of RUN is complete; a run without steps is not cleared."""
    return bool(run) and run._liwan_is_done()


def parse_cleared(value):
    """The ``cleared`` query filter: None when absent, else the expected clearance state."""
    if value in (None, ''):
        return None
    if value not in CLEARED_CHOICES:
        raise ApiError(422, 'invalid', 'cleared must be true or false', field='cleared')
    return CLEARED_CHOICES[value]
