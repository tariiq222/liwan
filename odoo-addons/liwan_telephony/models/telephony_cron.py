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

The agent holds the audio; Odoo holds the policy and the row's state. A daily run reads the database's one recording
policy and asks the agent, one small request after the other, to delete the recordings whose retention window has
passed, then marks ``expired`` exactly the calls the agent reported deleted or missing. The recording of a finished
anonymised call is asked for whatever its age, ahead of the rest. An anonymised call whose hang-up event was lost is
asked about once no call can still be up.

Every request's result is committed before the next one is sent. A run out of time leaves the rest to the next one,
which Odoo starts as soon as the other due jobs had their turn.

One row never stops the run. ``recording_ask_after`` on the call says when to ask about it again. A recording the agent
still holds stays ``available`` and is asked about again after ``HELD_DELAY`` rather than claiming a file the disk still
holds. So is a row stored under a call id the agent's call-id rule refuses, because the agent refuses the whole request
for it. A request that fails is repeated with half its calls until the one that fails is alone, and that one is asked
about again after ``RETRY_DELAY``. When nothing else is answered either, the agent is down, not the recording bad: no
call is marked and the run is repeated after ``RETRY_DELAY``.

A file no call row points at is never named by those requests, so a run that has nothing left to ask about, the hourly
repeats and the runs an anonymisation starts included, ends by asking the agent to sweep every recording written before
the same retention cutoff.

The recording's honest timestamp is the call's end: the file exists once the call's legs ended. A finished call that
never recorded an end time falls back to the row's creation, never to a guess.
"""
import logging
import random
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
# After this many failed requests in a row the agent or its storage is taken to be down: isolating one call of a full
# batch takes four, and the others are single calls from anywhere among the due ones.
FAILED_REQUESTS_LIMIT = 8
RETRY_DELAY = timedelta(hours=1)
# Short of the day between two daily runs by more than a long run lasts, so the next daily run asks again.
HELD_DELAY = timedelta(hours=20)
DELETE_RECORDINGS_PATH = '/recordings/delete'
SWEEP_RECORDINGS_PATH = '/recordings/sweep'
# No real call is still up this long after its first event: twice the silence after which the agent drops a leg
# (``LIVE_LEG_WINDOW_SECONDS``). The dialplan itself caps no call.
LOST_END_GRACE = timedelta(hours=24)
NO_AGENT = 'liwan_telephony: no agent is configured; recordings past retention stay available and are asked again'
NO_SETTINGS = 'liwan_telephony: the recording settings record is missing; the retention run is skipped'
FAILED_ALONE = 'liwan_telephony: deleting the recording(s) of %s failed; asked again in %s'
NO_ANSWER = 'liwan_telephony: the last %s recording deletion(s) failed and none was answered since; repeated in %s'
NO_QUEUE_SETTINGS = 'liwan_telephony: the settings record is missing; the queue settings are not sent to the agent'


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
        expired, finished = self._liwan_expire_calls(self._liwan_due_queues(now, cutoff), now)
        if finished:
            expired += self._liwan_sweep(cutoff)
            self._liwan_commit_progress(remaining=0)
        return expired

    @api.model
    def _liwan_due_queues(self, now, cutoff):
        """The calls to ask about at ``now``, as ``(domain, order)`` in the order they are asked about.

        An erased customer's recordings come first, the oldest erasure ahead, so the retention backlog never delays
        them. The erased calls no recording was reported for are a queue of their own behind them.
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
        askable = Domain('recording_ask_after', '=', False) | Domain('recording_ask_after', '<=', now)
        return (
            (askable & anonymised & available & (ended | lost_end_recorded | abandoned), 'anonymised_at, id'),
            (askable & anonymised & Domain('recording_state', '=', 'none') & abandoned, 'anonymised_at, id'),
            (
                askable & Domain('anonymised_at', '=', False) & available
                & ((ended & past_retention) | lost_end_recorded),
                'id',
            ),
        )

    @api.model
    def _liwan_expire_calls(self, queues, now):
        """Ask the agent about the due calls until none is left, the cron's time is used or the agent does not answer.

        Returns how many rows were expired and whether every due call was asked about. An answered call is expired or
        waits for its ``recording_ask_after``, so it is not due again in this run. The calls that failed alone are kept
        aside until an answer proves that the agent is up, and only then wait too. The time is not looked at within a
        row of failures: the next run would start over with a full batch and never reach the call that fails.
        """
        batch, failures, expired = RETENTION_BATCH, 0, 0
        failed_alone = self.env['liwan.telephony.call']
        seconds_left = self._liwan_commit_progress(remaining=self._liwan_count_due(queues))
        while calls := self._liwan_next_calls(queues, batch, failed_alone):
            if seconds_left <= 0 and not failures:
                self._liwan_commit_progress(remaining=self._liwan_count_due(queues))
                return expired, False
            asked = self._liwan_set_refused_aside(calls, now)
            settled = calls - asked
            answer = self._liwan_delete(asked) if asked else None
            if answer is not None:
                batch, failures = min(batch * 2, RETENTION_BATCH), 0
                self._liwan_wait_after_failure(failed_alone, now)
                failed_alone = failed_alone.browse()
                confirmed = self._liwan_expire_confirmed(asked, answer)
                (asked - confirmed).write({'recording_ask_after': now + HELD_DELAY})
                expired += len(confirmed)
                settled = calls
            elif asked:
                batch, failures = max(len(asked) // 2, 1), failures + 1
                if len(asked) == 1:
                    failed_alone |= asked
                    settled = calls
            if failures >= FAILED_REQUESTS_LIMIT:
                self._liwan_repeat_run(failures, now)
                self._liwan_commit_progress(remaining=0)
                return expired, False
            seconds_left = self._liwan_commit_progress(len(settled))
        if failures:
            # No call is left that could prove the agent is up.
            self._liwan_repeat_run(failures, now)
        self._liwan_wake_for_waiting(now)
        return expired, True

    @api.model
    def _liwan_next_calls(self, queues, limit, failed_alone):
        """The next calls to ask about; none once nothing is due.

        After a call failed alone it is one call drawn from the other due ones instead: its neighbours may fail for the
        same reason, and a row of them must not pass for an agent that is down.
        """
        Call = self.env['liwan.telephony.call']
        if failed_alone:
            others = Domain.OR(due for due, _order in queues) & Domain('id', 'not in', failed_alone.ids)
            count = Call.search_count(others)
            return Call.search(others, order='id', offset=self._liwan_draw(count), limit=1) if count else Call
        for due, order in queues:
            if calls := Call.search(due, order=order, limit=limit):
                return calls
        return Call

    @api.model
    def _liwan_draw(self, count):
        """Which of ``count`` calls to ask about next. A test replaces this method, so none relies on chance."""
        return random.randrange(count)

    @api.model
    def _liwan_count_due(self, queues):
        return self.env['liwan.telephony.call'].search_count(Domain.OR(due for due, _order in queues))

    @api.model
    def _liwan_wait_after_failure(self, calls, now):
        if calls:
            _logger.warning(FAILED_ALONE, ', '.join(calls.mapped('linkedid')), RETRY_DELAY)
            calls.write({'recording_ask_after': now + RETRY_DELAY})

    @api.model
    def _liwan_repeat_run(self, failures, now):
        _logger.warning(NO_ANSWER, failures, RETRY_DELAY)
        self._liwan_wake_at(now + RETRY_DELAY)

    @api.model
    def _liwan_wake_for_waiting(self, now):
        """Have the cron run when the first call that waits no longer than ``RETRY_DELAY`` is due again; the daily run
        takes those that wait longer."""
        waiting = self.env['liwan.telephony.call'].search([
            ('recording_ask_after', '>', now), ('recording_ask_after', '<=', now + RETRY_DELAY),
        ], order='recording_ask_after', limit=1)
        if waiting:
            self._liwan_wake_at(waiting.recording_ask_after)

    @api.model
    def _liwan_wake_at(self, moment):
        """Have the cron run at ``moment``, unless a run is already planned between now and then."""
        cron = self.env.ref(RETENTION_CRON)
        planned = self.env['ir.cron.trigger'].search_count([
            ('cron_id', '=', cron.id), ('call_at', '>', fields.Datetime.now()), ('call_at', '<=', moment),
        ], limit=1)
        if not planned:
            cron._trigger(moment)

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
    def _liwan_set_refused_aside(self, calls, now):
        """The ``calls`` whose id the agent's call-id rule accepts; the others are reported and wait."""
        accepted = calls.filtered(lambda call: LINKEDID_PATTERN.fullmatch(call.linkedid))
        refused = calls - accepted
        if refused:
            _logger.warning(
                'liwan_telephony: the agent cannot delete %s recording(s) whose call id it refuses; skipped: %s',
                len(refused), ', '.join(refused.mapped('linkedid')),
            )
            refused.write({'recording_ask_after': now + HELD_DELAY})
        return accepted

    @api.model
    def _liwan_expire_confirmed(self, calls, answer):
        """Expire those of ``calls`` the agent's ``answer`` confirms and return them.

        A call is expired when its file was deleted, or when it is gone already and the row said it existed: a call
        that never had a recording is not called expired.
        """
        self._liwan_report_failed(answer)
        deleted, missing = self._liwan_confirmed(answer, calls)
        expired = calls.filtered(
            lambda call: call.linkedid in deleted
            or (call.linkedid in missing and call.recording_state == 'available'),
        )
        self._liwan_mark_expired(expired)
        still_active = calls.filtered(lambda call: call.linkedid not in deleted | missing)
        if still_active:
            _logger.warning(
                'liwan_telephony: the agent still holds %s recording(s) due for deletion: %s',
                len(still_active), ', '.join(still_active.mapped('linkedid')),
            )
        return expired

    @api.model
    def _liwan_mark_expired(self, calls):
        calls.write({'recording_state': 'expired', 'recording_ask_after': False})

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
        self._liwan_mark_expired(calls)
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
