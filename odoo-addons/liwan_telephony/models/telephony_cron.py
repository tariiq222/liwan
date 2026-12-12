# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The scheduled work: deleting the recordings the database no longer keeps (design 4.4), and sending the phone
system its queues again.

A queue push leaves after its save committed and a failure is only logged, so the pbx can hold another queue or agent
status than the one Odoo shows. An hourly run sends the queue settings, every queue and every agent's status again,
while the tenant has the queues feature. For every company that has a business-hours record it also sends every line
of the company (archived ones too) and the company's schedule, whatever the IVR feature says: a line's routes
carry the effective follow flag, so a line whose opt-in was switched off while the agent was unreachable, or whose
feature was withdrawn, tells the cell ``false`` again. The schedule is sent as a dependency of every line that has a
followed number, otherwise once after the company's lines. A company with no schedule is sent no line here.
The agent reloads a trunk's gateway only when the trunk's definition changed, a reload is still pending, or FreeSWITCH
lost the gateway, so sending an unchanged line again is harmless.

The agent holds the audio; Odoo holds the policy and the row's state. A daily run reads the database's one recording
policy and asks the agent to delete one bounded batch of the recordings whose retention window has passed, then marks
``expired`` exactly the calls the agent reported deleted or missing. A recording the agent still considers active stays
``available`` and is reported, so the next run asks again rather than claiming a file the disk still holds. The
recording of a finished anonymised call is asked for whatever its age, ahead of the rest. An anonymised call whose
hang-up event was lost is asked about once no call can still be up.

A file no call row points at is never named by that batch, so each run also asks the agent to sweep every recording
written before the same retention cutoff.

One row never stops the run: the agent refuses a whole delete request for one call id outside its call-id rule, so a
row stored under such an id is logged and skipped, and the rest of the batch is still asked about.

The recording's honest timestamp is the call's end: the file exists once the call's legs ended. A finished call that
never recorded an end time falls back to the row's creation, never to a guess.
"""
import logging
from datetime import timedelta, timezone

from odoo import api, fields, models
from odoo.fields import Domain

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_telephony.models.feature_registry import QUEUES_FEATURE
from odoo.addons.liwan_telephony.models.telephony_call import (
    LINKEDID_PATTERN,
    TERMINAL_STATES,
)

_logger = logging.getLogger(__name__)

# The most calls one agent request asks about: a bounded batch keeps a request and its answer small.
RETENTION_BATCH = 200
DELETE_RECORDINGS_PATH = '/recordings/delete'
SWEEP_RECORDINGS_PATH = '/recordings/sweep'
# No real call is still up this long after its first event: twice the silence after which the agent drops a leg
# (``LIVE_LEG_WINDOW_SECONDS``). The dialplan itself caps no call.
LOST_END_GRACE = timedelta(hours=24)
NO_AGENT = 'liwan_telephony: no agent is configured; recordings past retention stay available and are asked again'
NO_SETTINGS = 'liwan_telephony: the recording settings record is missing; the retention run is skipped'
NO_QUEUE_SETTINGS = 'liwan_telephony: the settings record is missing; the queue settings are not sent to the agent'


class LiwanTelephonyCron(models.AbstractModel):
    _name = 'liwan.telephony.cron'
    _description = 'LiwanOS telephony scheduled work'
    _liwan_scope = 'global'

    @api.model
    def _liwan_resync_queues(self):
        """Send the agent every line of each company that has a business-hours record and that company's schedule, then
        the queue settings, every queue (archived ones as inactive) and every active extension's agent status, each as
        the idempotent PUT a save sends. A tenant without the queues feature is sent no queue data.

        The settings and the queues leave before the statuses, so a status is applied to the members the agent should have.
        """
        if not self.env['liwan.telephony.agent']._liwan_is_configured():
            return
        self._liwan_resync_business_hours()
        self.env['liwan.telephony.ivr']._liwan_resync()
        if not self.env['liwan.entitlement.service']._liwan_feature_included(QUEUES_FEATURE):
            for queue in self.env['liwan.telephony.queue'].with_context(active_test=False).search([('callback_enabled', '=', True)]):
                queue._liwan_queue_agent_push()
            return
        settings = self.env['liwan.telephony.settings']._liwan_current()
        if settings:
            settings._liwan_queue_agent_config_push()
        else:
            _logger.warning(NO_QUEUE_SETTINGS)
        for queue in self.env['liwan.telephony.queue'].with_context(active_test=False).search([]):
            queue._liwan_queue_agent_push()
        for extension in self.env['liwan.telephony.extension'].search([]):
            extension._liwan_queue_agent_status_push()

    @api.model
    def _liwan_resync_business_hours(self):
        """Send every line of each company that has a schedule, and the schedule, so a lost "follows hours, then
        not" push is repaired. Independent of the IVR feature: the routes carry the effective flag.

        The schedule (with its closed targets) is sent as a dependency of every line that has a followed number,
        otherwise once here after the company's lines. The agent reloads a line's trunk only when its
        definition changed, a reload is still pending, or FreeSWITCH lost the gateway.
        """
        lines_model = self.env['liwan.telephony.line'].with_context(active_test=False)
        for hours in self.env['liwan.telephony.business.hours'].search([]):
            lines = lines_model.search([('company_id', '=', hours.company_id.id)])
            for line in lines:
                line._liwan_queue_agent_push()
            if not any(row._liwan_follows_business_hours() for row in lines.number_ids):
                hours._liwan_queue_agent_push()

    @api.model
    def _liwan_expire_recordings(self):
        """Delete the recordings past the database's retention window and those of anonymised calls; returns how many
        rows were expired.

        The agent is the only one who can delete the file, so a deployment without one keeps its recordings rather
        than reporting an expiry that never happened on disk.
        """
        if not self.env['liwan.telephony.agent']._liwan_is_configured():
            _logger.warning(NO_AGENT)
            return 0
        settings = self.env['liwan.telephony.settings']._liwan_current()
        if not settings:
            _logger.warning(NO_SETTINGS)
            return 0
        now = fields.Datetime.now()
        cutoff = now - timedelta(days=settings.recording_retention_days)
        lost_end_cutoff = min(cutoff, now - LOST_END_GRACE)
        past_retention = (
            (Domain('ended_at', '!=', False) & Domain('ended_at', '<', cutoff))
            | (Domain('ended_at', '=', False) & Domain('create_date', '<', cutoff))
        )
        lost_end_recorded = (
            Domain('state', 'not in', TERMINAL_STATES)
            & (
                (Domain('started_at', '!=', False) & Domain('started_at', '<=', lost_end_cutoff))
                | (Domain('started_at', '=', False) & Domain('create_date', '<=', lost_end_cutoff))
            )
        )
        finished = (
            Domain('recording_state', '=', 'available')
            & (
                (Domain('state', 'in', TERMINAL_STATES) & (Domain('anonymised_at', '!=', False) | past_retention))
                | lost_end_recorded
            )
        )
        abandoned = (
            Domain('anonymised_at', '!=', False)
            & Domain('recording_state', '!=', 'expired')
            & Domain('state', 'not in', TERMINAL_STATES)
            & Domain('create_date', '<', now - LOST_END_GRACE)
        )
        return (
            # An empty ``anonymised_at`` sorts last, so an erasure never waits behind the retention backlog.
            self._liwan_expire_calls(finished, 'anonymised_at, ended_at, id')
            # Its own request: a call never recorded is asked about every run and takes no slot of the batch above.
            + self._liwan_expire_calls(abandoned, 'anonymised_at desc, id desc')
            + self._liwan_sweep(cutoff)
        )

    @api.model
    def _liwan_expire_calls(self, due, order):
        """Ask the agent to delete the recordings of one batch of the ``due`` calls and expire those it held one for.

        A call is expired when its file was deleted, or when it is gone already and the row said it existed: a call
        that never had a recording is not called expired. A call whose id the agent's call-id rule refuses is reported
        and skipped: its row stays as it was, and the batch it was selected in still runs.
        """
        calls = self.env['liwan.telephony.call'].search(due, limit=RETENTION_BATCH, order=order)
        if not calls:
            return 0
        askable = calls.filtered(lambda call: LINKEDID_PATTERN.fullmatch(call.linkedid))
        refused = calls - askable
        if refused:
            _logger.warning(
                'liwan_telephony: the agent cannot delete %s recording(s) whose call id it refuses; skipped: %s',
                len(refused), ', '.join(refused.mapped('linkedid')),
            )
        if not askable:
            return 0
        answer = self._liwan_delete(askable)
        if answer is None:
            return 0
        self._liwan_report_failed(answer)
        deleted, missing = self._liwan_confirmed(answer, askable)
        expired = askable.filtered(
            lambda call: call.linkedid in deleted
            or (call.linkedid in missing and call.recording_state == 'available'),
        )
        if expired:
            expired.write({'recording_state': 'expired'})
        still_active = askable.filtered(lambda call: call.linkedid not in deleted | missing)
        if still_active:
            _logger.warning(
                'liwan_telephony: the agent still holds %s recording(s) due for deletion: %s',
                len(still_active), ', '.join(still_active.mapped('linkedid')),
            )
        return len(expired)

    @api.model
    def _liwan_sweep(self, cutoff):
        """Have the agent delete the files written before ``cutoff``, and expire the rows that still named one."""
        try:
            answer = self.env['liwan.telephony.agent']._liwan_request('POST', SWEEP_RECORDINGS_PATH, {
                'database': self.env.cr.dbname,
                'older_than': int(cutoff.replace(tzinfo=timezone.utc).timestamp()),
            })
        except ApiError as error:
            _logger.warning('liwan_telephony: sweeping the recordings past retention failed: %s', error.message)
            return 0
        deleted = answer.get('deleted')
        if not isinstance(deleted, list):
            _logger.warning('liwan_telephony: the agent answered an unexpected recording sweep report')
            return 0
        self._liwan_report_failed(answer)
        calls = self.env['liwan.telephony.call'].search([
            ('linkedid', 'in', [linkedid for linkedid in deleted if isinstance(linkedid, str)]),
            ('recording_state', '=', 'available'),
        ])
        if calls:
            calls.write({'recording_state': 'expired'})
        return len(calls)

    @api.model
    def _liwan_delete(self, calls):
        """The agent's answer to deleting ``calls``' recordings, or None when it could not be read.

        A failed request leaves every one of them ``available``: the next run asks again, and nothing claims a
        deletion that did not happen.
        """
        try:
            return self.env['liwan.telephony.agent']._liwan_request('POST', DELETE_RECORDINGS_PATH, {
                'database': self.env.cr.dbname,
                'linkedids': calls.mapped('linkedid'),
            })
        except ApiError as error:
            _logger.warning('liwan_telephony: deleting the recordings past retention failed: %s', error.message)
            return None

    @api.model
    def _liwan_report_failed(self, answer):
        """Log the files the agent tried and could not delete; their rows stay due."""
        if answer.get('failed'):
            _logger.warning('liwan_telephony: the agent could not delete recording file(s): %s', answer['failed'])

    @api.model
    def _liwan_confirmed(self, answer, calls):
        """The ``linkedid``s of this batch the agent reported deleted, and those it reported missing."""
        deleted, missing = answer.get('deleted'), answer.get('missing')
        if not isinstance(deleted, list) or not isinstance(missing, list):
            _logger.warning('liwan_telephony: the agent answered an unexpected recording deletion report')
            return frozenset(), frozenset()
        asked = set(calls.mapped('linkedid'))
        return tuple(
            frozenset(linkedid for linkedid in answered if isinstance(linkedid, str)) & asked
            for answered in (deleted, missing)
        )
