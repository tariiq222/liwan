# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The database's telephony settings: whether calls are recorded, whether the answering party hears the notice, how
long the recordings are kept, how queues and their agents behave, how the report counts handling time and who exports it,
and whether an agent sees that a supervisor is listening.

Recording is a tenant-level control, because the effect is: one ``liwan_recording_config`` row in the pbx database and
one dialplan read one policy for the whole Odoo database. The ring and wrap-up times are tenant-level for the same
reason: the pbx holds one value per agent. ``data/telephony_settings.xml`` installs the one record at the declared
defaults, and only a manager of the root company changes it. The agent is told a new value once the save is committed,
and the retention cron is what removes the files.
"""
import logging

from odoo import api, fields, models

from .telephony_queue import HOLD_MUSIC, MAX_WAITING_CALLERS_RANGE, STRATEGIES
from odoo.addons.liwan_api.controllers.common import ApiError

_logger = logging.getLogger(__name__)

RECORDING_POLICIES = (('always', 'Always'), ('off', 'Off'))
# Inclusive (min, max) retention window in days; the database CHECK and the API parser read this one pair.
RETENTION_DAYS_RANGE = (1, 3650)
DEFAULT_RECORDING_POLICY = 'off'
DEFAULT_RECORDING_ANNOUNCEMENT = True
DEFAULT_RETENTION_DAYS = 90
RECORDING_CONFIG_PATH = '/recording/config'
# Which side may change an agent's status.
AGENT_STATUS_POLICIES = (('agent', 'The agent'), ('supervisor', 'A supervisor'), ('both', 'Both'))
RING_SECONDS_RANGE = (5, 120)
WRAP_UP_SECONDS_RANGE = (0, 600)
ABANDONED_THRESHOLD_SECONDS_RANGE = (0, 120)
# Zero never takes an agent off the queues.
MISSED_CALLS_RANGE = (0, 20)
# What the report counts as the time an agent spends on a call.
REPORT_HANDLE_TIME_MODES = (('talk', 'Talk time'), ('talk_plus_wrap_up', 'Talk and wrap-up time'))
# The least role that may export the report.
REPORT_EXPORT_POLICIES = (('manager', 'Telephony managers'), ('supervisor', 'Supervisors and telephony managers'))
# What an agent is shown while a supervisor listens to their call.
MONITOR_AGENT_NOTICES = (('none', 'No notice'), ('indicator', 'An indicator on the agent screen'))
DEFAULT_QUEUE_STRATEGY = 'longest_idle'
DEFAULT_RING_SECONDS = 20
DEFAULT_WRAP_UP_SECONDS = 10
DEFAULT_MAX_WAITING_CALLERS = 0
DEFAULT_HOLD_MUSIC = 'default'
DEFAULT_ABANDONED_THRESHOLD_SECONDS = 5
DEFAULT_AGENT_STATUS_POLICY = 'both'
DEFAULT_MISSED_CALLS = 3
DEFAULT_REPORT_HANDLE_TIME_MODE = 'talk_plus_wrap_up'
DEFAULT_REPORT_EXPORT_POLICY = 'manager'
DEFAULT_MONITOR_AGENT_NOTICE = 'none'
QUEUE_CONFIG_PATH = '/queues/config'


class LiwanTelephonySettings(models.Model):
    _name = 'liwan.telephony.settings'
    _description = 'LiwanOS telephony settings'
    # Every company of the database reads the same policy, and the pbx enforces one.
    _liwan_scope = 'tenant'
    _liwan_approval_fields = frozenset({
        'agent_status_policy', 'recording_policy', 'recording_announcement', 'recording_retention_days',
        'report_export_policy', 'monitor_agent_notice',
    })

    recording_policy = fields.Selection(
        RECORDING_POLICIES, required=True, default=DEFAULT_RECORDING_POLICY,
    )
    # Whether the notice plays to the party that answers, once it answers: the ``A()`` option ``[record-call]`` puts on
    # the ``Dial``, so the announcement is heard outside the recording rather than inside it.
    recording_announcement = fields.Boolean(default=DEFAULT_RECORDING_ANNOUNCEMENT)
    # How many days the agent keeps a call's recording file before the retention cron deletes it.
    recording_retention_days = fields.Integer(required=True, default=DEFAULT_RETENTION_DAYS)
    # What a new queue starts with.
    queue_default_strategy = fields.Selection(STRATEGIES, required=True, default=DEFAULT_QUEUE_STRATEGY)
    queue_default_max_waiting_callers = fields.Integer(required=True, default=DEFAULT_MAX_WAITING_CALLERS)
    queue_default_hold_music = fields.Selection(HOLD_MUSIC, required=True, default=DEFAULT_HOLD_MUSIC)
    # How long one agent's phone rings, and how long they rest after a call.
    queue_ring_seconds = fields.Integer(required=True, default=DEFAULT_RING_SECONDS)
    queue_wrap_up_seconds = fields.Integer(required=True, default=DEFAULT_WRAP_UP_SECONDS)
    # A caller who hangs up sooner than this is not counted as abandoned.
    abandoned_threshold_seconds = fields.Integer(required=True, default=DEFAULT_ABANDONED_THRESHOLD_SECONDS)
    agent_status_policy = fields.Selection(AGENT_STATUS_POLICIES, required=True, default=DEFAULT_AGENT_STATUS_POLICY)
    # How many unanswered offers in a row put an agent on a break.
    agent_auto_unavailable_missed_calls = fields.Integer(required=True, default=DEFAULT_MISSED_CALLS)
    report_handle_time_mode = fields.Selection(
        REPORT_HANDLE_TIME_MODES, required=True, default=DEFAULT_REPORT_HANDLE_TIME_MODE,
    )
    report_export_policy = fields.Selection(REPORT_EXPORT_POLICIES, required=True, default=DEFAULT_REPORT_EXPORT_POLICY)
    monitor_agent_notice = fields.Selection(MONITOR_AGENT_NOTICES, required=True, default=DEFAULT_MONITOR_AGENT_NOTICE)

    _retention_days_range = models.Constraint(
        'CHECK(recording_retention_days BETWEEN %d AND %d)' % RETENTION_DAYS_RANGE,
        'recording_retention_days must be between %d and %d' % RETENTION_DAYS_RANGE,
    )
    _max_waiting_callers_range = models.Constraint(
        'CHECK(queue_default_max_waiting_callers BETWEEN %d AND %d)' % MAX_WAITING_CALLERS_RANGE,
        'queue_default_max_waiting_callers must be between %d and %d' % MAX_WAITING_CALLERS_RANGE,
    )
    _ring_seconds_range = models.Constraint(
        'CHECK(queue_ring_seconds BETWEEN %d AND %d)' % RING_SECONDS_RANGE,
        'queue_ring_seconds must be between %d and %d' % RING_SECONDS_RANGE,
    )
    _wrap_up_seconds_range = models.Constraint(
        'CHECK(queue_wrap_up_seconds BETWEEN %d AND %d)' % WRAP_UP_SECONDS_RANGE,
        'queue_wrap_up_seconds must be between %d and %d' % WRAP_UP_SECONDS_RANGE,
    )
    _abandoned_threshold_range = models.Constraint(
        'CHECK(abandoned_threshold_seconds BETWEEN %d AND %d)' % ABANDONED_THRESHOLD_SECONDS_RANGE,
        'abandoned_threshold_seconds must be between %d and %d' % ABANDONED_THRESHOLD_SECONDS_RANGE,
    )
    _missed_calls_range = models.Constraint(
        'CHECK(agent_auto_unavailable_missed_calls BETWEEN %d AND %d)' % MISSED_CALLS_RANGE,
        'agent_auto_unavailable_missed_calls must be between %d and %d' % MISSED_CALLS_RANGE,
    )

    @api.model
    def _liwan_current(self):
        """The database's one settings record, installed with the declared defaults by
        ``data/telephony_settings.xml``, or an empty recordset when that record is missing."""
        return self.env.ref('liwan_telephony.telephony_settings', raise_if_not_found=False)

    def _liwan_queue_agent_push(self):
        """Queue telling the agent this database's recording policy, once this transaction has committed.

        The pbx must never hold a policy Odoo rolled back, so the request leaves after the commit: the pbx may lag
        Odoo by one save and never lead it. A policy that turns recording off also stops the recorders of the calls
        that are up, because the dialplan read the previous policy when they started and nothing else ends them before
        they hang up: both requests leave after the commit, the policy first, and the stop is still asked when the
        policy push failed, because the recorders are running either way. A push that fails is a logged warning naming
        the database, the row keeps the choice the manager made, and the next save sends the saved policy and asks for
        the stop again.
        """
        self.ensure_one()
        database = self.env.cr.dbname
        agent = self.env['liwan.telephony.agent']
        config = agent._liwan_config()
        if not (config[0] and config[1]):
            return
        payload = {
            'database': database,
            'policy': self.recording_policy,
            'announce': self.recording_announcement,
        }
        stopping = self.recording_policy == 'off'

        def push():
            try:
                agent._liwan_request('PUT', RECORDING_CONFIG_PATH, payload, config=config)
            except ApiError as error:
                _log_failed_push(database, error.message)
            except Exception as error:  # noqa: BLE001 - a postcommit hook must not raise after the commit
                _log_failed_push(database, type(error).__name__)
            if stopping:
                agent._liwan_stop_recordings(config=config)

        self.env.cr.postcommit.add(push)

    def _liwan_queue_agent_config_push(self):
        """Queue telling the agent how this database's queues ring, once this transaction has committed."""
        self.ensure_one()
        self.env['liwan.telephony.agent']._liwan_request_after_commit('PUT', QUEUE_CONFIG_PATH, {
            'database': self.env.cr.dbname,
            'ring_seconds': self.queue_ring_seconds,
            'wrap_up_seconds': self.queue_wrap_up_seconds,
            'auto_unavailable_missed_calls': self.agent_auto_unavailable_missed_calls,
        })


def _log_failed_push(database, reason):
    _logger.warning(
        'liwan_telephony: the agent did not take the recording policy of database %s: %s', database, reason,
    )
