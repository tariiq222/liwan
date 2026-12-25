# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The scheduled work: deleting the recordings the database no longer keeps (design 4.4), and sending the phone
system its queues again.

A queue push leaves after its save committed and a failure is only logged, so the pbx can hold another queue or agent
status than the one Odoo shows. An hourly run first reconciles every extension's active state and company ownership and every line (including
archived records), even when no company uses queues or business hours. It then sends company schedules and IVR
snapshots and, while queues are included, queue settings, queues and active agent statuses. This repairs pre-upgrade
cell snapshots without guessing ownership from a caller's identity or another company's default line.
The agent reloads a trunk's gateway only when the trunk's definition changed, a reload is still pending, or FreeSWITCH
lost the gateway, so sending an unchanged line again is harmless.

The agent holds the audio; Odoo holds the policy and the row's state. A daily walk reads the database's one recording
policy and asks the agent, one small request after the other, to delete the recordings whose retention window has
passed, then marks ``expired`` exactly the calls the agent reported deleted or missing. A recording the agent still
considers active stays ``available`` and is reported, so the next walk asks again rather than claiming a file the disk
still holds. The recording of a finished anonymised call is asked for whatever its age, ahead of the rest. An
anonymised call whose hang-up event was lost is asked about once no call can still be up.

Every request's result is committed before the next one is sent. A walk longer than one cron run goes on in the next
run, which Odoo starts as soon as the other due jobs had their turn.

A file no call row points at is never named by those requests, so each walk ends by asking the agent to sweep every
recording written before the same retention cutoff.

One row never stops the walk. The agent refuses a whole delete request for one call id outside its call-id rule, so a
row stored under such an id is logged and skipped. A request that fails is repeated with half its calls until the one
that fails is alone, and that one is passed over until the next walk. ``RetentionWalk`` is what a later run needs to go
on behind the calls passed over instead of asking about them first again.

The recording's honest timestamp is the call's end: the file exists once the call's legs ended. A finished call that
never recorded an end time falls back to the row's creation, never to a guess.
"""
import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import timedelta, timezone

from odoo import api, fields, models
from odoo.fields import Domain

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_telephony.models.agent_client import AGENT_TIMEOUT_SECONDS
from odoo.addons.liwan_telephony.models.feature_registry import QUEUES_FEATURE
from odoo.addons.liwan_telephony.models.telephony_call import (
    LINKEDID_PATTERN,
    RETENTION_CRON,
    TERMINAL_STATES,
)

_logger = logging.getLogger(__name__)

# Assumed, not measured: what one recording in bucket storage costs an agent that opens a connection for the look-up
# and another for the deletion, as the releases before connection reuse do.
RECORDING_DELETE_SECONDS = 0.25
# The most calls one agent request asks about: a full batch takes half the time Odoo waits for the answer.
RETENTION_BATCH = int(AGENT_TIMEOUT_SECONDS / 2 / RECORDING_DELETE_SECONDS)
# After this many failed requests in a row the agent or its storage is taken to be down, not one recording to be bad:
# isolating one call of a full batch takes four.
FAILED_REQUESTS_LIMIT = 8
RETRY_DELAY = timedelta(hours=1)
# Where an unfinished walk is kept between two cron runs; absent when none is under way.
WALK_PARAMETER = 'liwan.telephony.retention_walk'
DELETE_RECORDINGS_PATH = '/recordings/delete'
SWEEP_RECORDINGS_PATH = '/recordings/sweep'
# No real call is still up this long after its first event: twice the silence after which the agent drops a leg
# (``LIVE_LEG_WINDOW_SECONDS``). The dialplan itself caps no call.
LOST_END_GRACE = timedelta(hours=24)
NO_AGENT = 'liwan_telephony: no agent is configured; recordings past retention stay available and are asked again'
NO_SETTINGS = 'liwan_telephony: the recording settings record is missing; the retention run is skipped'
PASSED_OVER = 'liwan_telephony: the recording of call %s is passed over until the next retention walk'
NO_ANSWER = 'liwan_telephony: %s recording deletions in a row failed; the retention walk goes on in %s'
NO_QUEUE_SETTINGS = 'liwan_telephony: the settings record is missing; the queue settings are not sent to the agent'


@dataclass
class RetentionWalk:
    """One pass over the calls whose recording is due, which may take several cron runs."""

    # Per queue of ``_liwan_due_queues``, the ``[key, id]`` of the last call asked about whose recording is still held.
    # The calls before it are not asked about again in this walk; a deleted one needs no mark, it is no longer due.
    passed: dict = field(default_factory=dict)
    # How many calls the next request asks about: halved by a failed request, doubled by an answered one.
    batch: int = RETENTION_BATCH
    # Failed requests since the last answered one.
    failures: int = 0


class LiwanTelephonyCron(models.AbstractModel):
    _name = 'liwan.telephony.cron'
    _description = 'LiwanOS telephony scheduled work'
    _liwan_scope = 'global'

    @api.model
    def _liwan_resync_queues(self):
        """Reconcile all company ownership, then preserve queue settings -> queues -> agent-status ordering.

        Extension/line repair is independent of queue and business-hours features; queue business functions retain
        their existing feature gate. Archived extensions are sent inactive so stale credentials are revoked.
        """
        if not self.env['liwan.telephony.agent']._liwan_is_configured():
            return
        for extension in self.env['liwan.telephony.extension'].with_context(active_test=False).search([]):
            extension._liwan_queue_agent_push()
            if extension.active and int(extension.routing_revision):
                extension._liwan_queue_routing_sync()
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
        """Resend all lines with verified company ownership, plus each schedule not sent as a line dependency."""
        lines = self.env['liwan.telephony.line'].with_context(active_test=False).search([])
        for line in lines:
            line._liwan_queue_agent_push()
        for hours in self.env['liwan.telephony.business.hours'].search([]):
            company_lines = lines.filtered(lambda line: line.company_id == hours.company_id)
            if not any(row._liwan_follows_business_hours() for row in company_lines.number_ids):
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
        expired, finished = self._liwan_expire_calls(self._liwan_due_queues(now, cutoff))
        if finished:
            expired += self._liwan_sweep(cutoff)
            self._liwan_commit_progress(remaining=0)
        return expired

    @api.model
    def _liwan_due_queues(self, now, cutoff):
        """The calls to ask about, as ``(name, domain, order key)`` in the order they are asked about.

        An erased customer's recordings come first, the oldest erasure ahead, so neither the retention backlog nor a
        walk under way delays them. The erased calls no recording was reported for are a queue of their own behind
        them: every walk asks about those again.
        """
        lost_end_cutoff = min(cutoff, now - LOST_END_GRACE)
        available = Domain('recording_state', '=', 'available')
        anonymised = Domain('anonymised_at', '!=', False)
        ended = Domain('state', 'in', TERMINAL_STATES)
        open_ended = Domain('state', 'not in', TERMINAL_STATES)
        past_retention = (
            (Domain('ended_at', '!=', False) & Domain('ended_at', '<', cutoff))
            | (Domain('ended_at', '=', False) & Domain('create_date', '<', cutoff))
        )
        lost_end_recorded = open_ended & (
            (Domain('started_at', '!=', False) & Domain('started_at', '<=', lost_end_cutoff))
            | (Domain('started_at', '=', False) & Domain('create_date', '<=', lost_end_cutoff))
        )
        abandoned = open_ended & Domain('create_date', '<', now - LOST_END_GRACE)
        return (
            ('erased', anonymised & available & (ended | lost_end_recorded | abandoned), 'anonymised_at'),
            ('erased_unrecorded', anonymised & Domain('recording_state', '=', 'none') & abandoned, 'anonymised_at'),
            (
                'past_retention',
                Domain('anonymised_at', '=', False) & available & ((ended & past_retention) | lost_end_recorded),
                'id',
            ),
        )

    @api.model
    def _liwan_expire_calls(self, queues):
        """Ask the agent about the due calls until none is left, the cron's time is used or the agent stops answering.

        Returns how many rows were expired and whether the walk reached its end. A walk that did not is kept, and the
        cron runs again: as soon as possible when its time was used, after ``RETRY_DELAY`` when nothing is answered.
        """
        walk = self._liwan_load_walk()
        # Where this run is: unlike ``walk.passed`` it moves past every call, so no query reads them again.
        position = dict(walk.passed)
        expired = 0
        seconds_left = self._liwan_commit_progress(remaining=self._liwan_count_due(queues, position))
        while True:
            name, key, calls = self._liwan_next_calls(queues, position, walk.batch)
            if not calls:
                self._liwan_save_walk(None)
                return expired, True
            if seconds_left <= 0:
                self._liwan_save_walk(walk)
                self._liwan_commit_progress(remaining=self._liwan_count_due(queues, position))
                return expired, False
            confirmed = self._liwan_expire_batch(calls)
            if confirmed is None:
                walk.failures += 1
                walk.batch = max(len(calls) // 2, 1)
                confirmed = passed = calls.browse()
                if len(calls) == 1:
                    passed = calls
                    _logger.warning(PASSED_OVER, calls.linkedid)
            else:
                walk.failures = 0
                walk.batch = min(walk.batch * 2, RETENTION_BATCH)
                expired += len(confirmed)
                passed = calls
            if passed:
                position[name] = self._liwan_position(passed[-1], key)
                if held := passed - confirmed:
                    walk.passed[name] = self._liwan_position(held[-1], key)
            if walk.failures >= FAILED_REQUESTS_LIMIT:
                walk.failures = 0
                self._liwan_save_walk(walk)
                self.env.ref(RETENTION_CRON)._trigger(fields.Datetime.now() + RETRY_DELAY)
                _logger.warning(NO_ANSWER, FAILED_REQUESTS_LIMIT, RETRY_DELAY)
                self._liwan_commit_progress(len(passed), remaining=0)
                return expired, False
            seconds_left = self._liwan_commit_progress(len(passed))

    @api.model
    def _liwan_next_calls(self, queues, position, limit):
        """The next calls to ask about as ``(queue name, order key, calls)``; no calls once every queue is walked."""
        for name, due, key in queues:
            calls = self.env['liwan.telephony.call'].search(
                due & self._liwan_after(key, position.get(name)), order=f'{key}, id', limit=limit,
            )
            if calls:
                return name, key, calls
        return None, None, self.env['liwan.telephony.call']

    @api.model
    def _liwan_count_due(self, queues, position):
        return sum(
            self.env['liwan.telephony.call'].search_count(due & self._liwan_after(key, position.get(name)))
            for name, due, key in queues
        )

    @api.model
    def _liwan_position(self, call, key):
        """Where ``call`` stands in a queue ordered by ``key``, in values JSON can hold."""
        return [fields.Datetime.to_string(call[key]) if key == 'anonymised_at' else call[key], call.id]

    @api.model
    def _liwan_after(self, key, position):
        if not position:
            return Domain.TRUE
        value, call_id = position
        return Domain(key, '>', value) | (Domain(key, '=', value) & Domain('id', '>', call_id))

    @api.model
    def _liwan_load_walk(self):
        stored = self.env['ir.config_parameter'].get_param(WALK_PARAMETER)
        return RetentionWalk(**json.loads(stored)) if stored else RetentionWalk()

    @api.model
    def _liwan_save_walk(self, walk):
        """Keep ``walk`` for the next run; one with nothing to remember leaves no parameter behind."""
        stored = json.dumps(asdict(walk)) if walk and walk != RetentionWalk() else False
        self.env['ir.config_parameter'].set_param(WALK_PARAMETER, stored)

    @api.model
    def _liwan_commit_progress(self, processed=0, *, remaining=None):
        """Commit what is done through the cron's progress; returns the seconds left for this run.

        Called outside the cron, the run belongs to its caller's transaction: nothing is committed and no time limit
        applies.
        """
        if not self.env.context.get('ir_cron_progress_id'):
            return float('inf')
        return self.env['ir.cron']._commit_progress(processed, remaining=remaining)

    @api.model
    def _liwan_expire_batch(self, calls):
        """Ask the agent to delete the recordings of ``calls`` in one request and expire those it held one for.

        Returns the expired calls, or None when the request failed. A call is expired when its file was deleted, or
        when it is gone already and the row said it existed: a call that never had a recording is not called expired.
        A call whose id the agent's call-id rule refuses is reported and left out: its row stays as it was.
        """
        askable = calls.filtered(lambda call: LINKEDID_PATTERN.fullmatch(call.linkedid))
        refused = calls - askable
        if refused:
            _logger.warning(
                'liwan_telephony: the agent cannot delete %s recording(s) whose call id it refuses; skipped: %s',
                len(refused), ', '.join(refused.mapped('linkedid')),
            )
        if not askable:
            return askable
        answer = self._liwan_delete(askable)
        if answer is None:
            return None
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
        return expired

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

        A failed request leaves every one of them as it was: they are asked about again, and nothing claims a deletion
        that did not happen.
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
