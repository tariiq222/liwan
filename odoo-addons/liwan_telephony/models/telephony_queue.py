# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A queue: callers wait on one number until one of its member extensions answers.

``pbx-agent`` runs the queue; this model is the configuration it is given. A caller nobody answered goes to the typed
no-answer destination: exactly the target column that ``no_answer_type`` names is set, and ``hangup`` names none.
Queue numbers and extension numbers share the tenant's one dialling namespace, so neither may take a number of the
other.
"""
import logging
import time
from datetime import timedelta, timezone

from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .feature_registry import EVENTS_FEATURE, IVR_FEATURE, QUEUES_FEATURE
from .telephony_extension import EXTENSION_NUMBER, refuse_emergency_numbers
from .telephony_ivr import guard_ivr_reference, lock_ivr_reference
from .telephony_line import DID_DESTINATION_TYPES, E164
from .telephony_routing import guard_personal_reference
from odoo.addons.liwan_api.controllers.common import ApiError

STRATEGIES = (
    ('ring_all', 'Ring all'),
    ('longest_idle', 'Longest idle'),
    ('round_robin', 'Round robin'),
    ('sequential', 'In member order'),
    ('random', 'Random'),
    ('fewest_calls', 'Fewest calls'),
)
HOLD_MUSIC = (('default', 'Hold music'), ('ringback', 'Ringing tone'), ('silence', 'Silence'))
QUEUE_RECORDING = (('policy', 'Follow the recording policy'), ('never', 'Never'))
DESTINATION_TYPES = (
    *DID_DESTINATION_TYPES,
    ('announcement', 'Announcement'),
    ('external', 'External number'),
    ('hangup', 'Hang up'),
)
ANNOUNCEMENTS = (('unavailable', 'Unavailable'), ('try_later', 'Try again later'), ('closed', 'Closed'))
QUEUE_NAME_MAX_LENGTH = 80
# Inclusive (min, max) windows; the database CHECKs and the API parser read these pairs.
MAX_WAIT_SECONDS_RANGE = (10, 7200)
NO_ANSWER_RETRIES_RANGE = (0, 20)
# Zero is no limit.
MAX_WAITING_CALLERS_RANGE = (0, 500)
POSITION_ANNOUNCEMENT_SECONDS_RANGE = (15, 300)
DEFAULT_MAX_WAIT_SECONDS = 300
CALLBACK_DELAY_SECONDS_RANGE = (15, 300)
DEFAULT_CALLBACK_DELAY_SECONDS = 30
CALLBACK_LEASE_SECONDS = 300
CALLBACK_RENEW_SECONDS = 120
DEFAULT_NO_ANSWER_RETRIES = 3
DEFAULT_POSITION_ANNOUNCEMENT = False
DEFAULT_POSITION_ANNOUNCEMENT_SECONDS = 45
DEFAULT_QUEUE_RECORDING = 'policy'
DEFAULT_NO_ANSWER_TYPE = 'hangup'
_logger = logging.getLogger(__name__)


class LiwanTelephonyQueue(models.Model):
    _name = 'liwan.telephony.queue'
    # As the settings: whether the calls of a queue are recorded is the tenant's; archiving one records nothing more or less.
    _liwan_approval_fields = frozenset({'recording'})
    _liwan_approval_open = {'active': 'An archived queue takes no call, so there is none to record.'}
    _description = 'Telephony queue'
    _liwan_scope = 'company'
    _order = 'number'
    _rec_name = 'name'

    name = fields.Char(required=True)
    number = fields.Char(required=True, index=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        'res.company', required=True, default=lambda self: self.env.company, index=True,
    )
    strategy = fields.Selection(
        STRATEGIES, required=True,
        default=lambda self: self.env['liwan.telephony.settings']._liwan_current().queue_default_strategy,
    )
    max_wait_seconds = fields.Integer(required=True, default=DEFAULT_MAX_WAIT_SECONDS)
    no_answer_retries = fields.Integer(required=True, default=DEFAULT_NO_ANSWER_RETRIES)
    max_waiting_callers = fields.Integer(
        required=True,
        default=lambda self: self.env['liwan.telephony.settings']._liwan_current().queue_default_max_waiting_callers,
    )
    hold_music = fields.Selection(
        HOLD_MUSIC, required=True,
        default=lambda self: self.env['liwan.telephony.settings']._liwan_current().queue_default_hold_music,
    )
    position_announcement = fields.Boolean(default=DEFAULT_POSITION_ANNOUNCEMENT)
    wait_time_announcement = fields.Boolean(default=False)
    position_announcement_seconds = fields.Integer(required=True, default=DEFAULT_POSITION_ANNOUNCEMENT_SECONDS)
    recording = fields.Selection(QUEUE_RECORDING, required=True, default=DEFAULT_QUEUE_RECORDING)
    callback_enabled = fields.Boolean(default=False)
    callback_delay_seconds = fields.Integer(required=True, default=DEFAULT_CALLBACK_DELAY_SECONDS)
    callback_prompt_id = fields.Many2one('liwan.telephony.prompt', ondelete='restrict', index='btree_not_null')
    # Delivery checkpoint, not customer policy. Revisions fence delayed signed queue updates.
    callback_revision = fields.Char(required=True, default='0')
    callback_sync_pending = fields.Boolean(default=False, index=True)
    callback_sync_enabled = fields.Boolean(default=False)
    callback_expires_at = fields.Datetime()
    no_answer_type = fields.Selection(DESTINATION_TYPES, required=True, default=DEFAULT_NO_ANSWER_TYPE)
    no_answer_extension_id = fields.Many2one(
        'liwan.telephony.extension', ondelete='restrict', index='btree_not_null',
    )
    no_answer_queue_id = fields.Many2one('liwan.telephony.queue', ondelete='restrict', index='btree_not_null')
    no_answer_announcement = fields.Selection(ANNOUNCEMENTS)
    no_answer_number = fields.Char()
    member_ids = fields.One2many('liwan.telephony.queue.member', 'queue_id')

    _number_unique = models.Constraint('unique(number)', 'A queue number is unique across the tenant.')
    _number_digits = models.Constraint(
        f"CHECK(number ~ '{EXTENSION_NUMBER}')", 'A queue number is 2 to 10 digits.',
    )
    _name_length = models.Constraint(
        f'CHECK(char_length(btrim(name)) BETWEEN 1 AND {QUEUE_NAME_MAX_LENGTH})',
        f'A queue name is 1 to {QUEUE_NAME_MAX_LENGTH} characters.',
    )
    _max_wait_range = models.Constraint(
        'CHECK(max_wait_seconds BETWEEN %d AND %d)' % MAX_WAIT_SECONDS_RANGE,
        'max_wait_seconds must be between %d and %d' % MAX_WAIT_SECONDS_RANGE,
    )
    _no_answer_retries_range = models.Constraint(
        'CHECK(no_answer_retries BETWEEN %d AND %d)' % NO_ANSWER_RETRIES_RANGE,
        'no_answer_retries must be between %d and %d' % NO_ANSWER_RETRIES_RANGE,
    )
    _max_waiting_callers_range = models.Constraint(
        'CHECK(max_waiting_callers BETWEEN %d AND %d)' % MAX_WAITING_CALLERS_RANGE,
        'max_waiting_callers must be between %d and %d' % MAX_WAITING_CALLERS_RANGE,
    )
    _position_announcement_seconds_range = models.Constraint(
        'CHECK(position_announcement_seconds BETWEEN %d AND %d)' % POSITION_ANNOUNCEMENT_SECONDS_RANGE,
        'position_announcement_seconds must be between %d and %d' % POSITION_ANNOUNCEMENT_SECONDS_RANGE,
    )
    _callback_delay_range = models.Constraint(
        'CHECK(callback_delay_seconds BETWEEN %d AND %d)' % CALLBACK_DELAY_SECONDS_RANGE,
        'callback_delay_seconds must be between %d and %d' % CALLBACK_DELAY_SECONDS_RANGE,
    )
    _callback_policy = models.Constraint(
        'CHECK(NOT callback_enabled OR (callback_prompt_id IS NOT NULL AND callback_delay_seconds < max_wait_seconds))',
        'An enabled callback needs consent audio and an offer before the maximum wait.',
    )
    _no_answer_target = models.Constraint(
        "CHECK((no_answer_extension_id IS NOT NULL) = (no_answer_type = 'extension')"
        " AND (no_answer_queue_id IS NOT NULL) = (no_answer_type = 'queue')"
        " AND (no_answer_announcement IS NOT NULL) = (no_answer_type = 'announcement')"
        " AND (no_answer_number IS NOT NULL) = (no_answer_type = 'external'))",
        'The no-answer destination names exactly the target of its type.',
    )
    _no_answer_number_e164 = models.Constraint(
        f"CHECK(no_answer_number ~ '{E164.pattern}')", 'The no-answer number is in E.164.',
    )

    @api.constrains('callback_enabled', 'callback_prompt_id', 'callback_delay_seconds', 'max_wait_seconds', 'company_id')
    def _check_callback_policy(self):
        for queue in self.filtered('callback_enabled'):
            for feature in (EVENTS_FEATURE, QUEUES_FEATURE, IVR_FEATURE):
                queue.env['liwan.entitlement.service'].require(feature)
            if not queue._liwan_callback_allowed():
                raise ApiError(422, 'invalid', self.env._('Callback requires an active default outbound SIP line in this company.'), field='callbackEnabled')

    @api.constrains('callback_prompt_id', 'company_id')
    def _check_callback_prompt_company(self):
        for queue in self:
            if queue.callback_prompt_id and queue.callback_prompt_id.company_id != queue.company_id:
                raise ApiError(422, 'invalid', self.env._('Choose a recording from this company.'), field='callbackPromptId')

    def _liwan_callback_allowed(self):
        self.ensure_one()
        service = self.env['liwan.entitlement.service']
        return (self.active and all(service._liwan_feature_write(key) for key in (EVENTS_FEATURE, QUEUES_FEATURE, IVR_FEATURE))
                and bool(self.env['liwan.telephony.line'].search_count([
                    ('company_id', '=', self.company_id.id), ('active', '=', True),
                    ('kind', '=', 'sip_trunk'), ('is_default_outbound', '=', True),
                ])))

    @api.model_create_multi
    def create(self, vals_list):
        if any({'callback_revision', 'callback_sync_pending', 'callback_sync_enabled', 'callback_expires_at'}.intersection(values) for values in vals_list):
            raise ApiError(403, 'forbidden', self.env._('Callback delivery state is managed by the service.'))
        records = super().create(vals_list)
        records._liwan_mark_callback_pending()
        return records

    def _liwan_mark_callback_pending(self):
        for queue in self:
            lock_ivr_reference(queue)
            queue.invalidate_recordset(['callback_revision'])
            enabled = bool(queue.callback_enabled and queue._liwan_callback_allowed())
            super(LiwanTelephonyQueue, queue).write({
                'callback_revision': str(max(time.time_ns() // 1000, int(queue.callback_revision) + 1)),
                'callback_sync_pending': True,
                'callback_sync_enabled': enabled,
                'callback_expires_at': fields.Datetime.now() + timedelta(seconds=CALLBACK_LEASE_SECONDS) if enabled else False,
            })

    @api.model
    def _liwan_sync_callbacks(self):
        """A bounded durable outbox. Hold each queue lock through delivery and acknowledgement."""
        if not self.env['liwan.telephony.agent']._liwan_is_configured():
            return
        for queue in self.with_context(active_test=False).search(['|', ('callback_enabled', '=', True), ('callback_sync_enabled', '=', True)]):
            enabled = bool(queue.callback_enabled and queue._liwan_callback_allowed())
            renew = enabled and (not queue.callback_expires_at or queue.callback_expires_at <= fields.Datetime.now() + timedelta(seconds=CALLBACK_RENEW_SECONDS))
            if enabled != queue.callback_sync_enabled or renew:
                queue._liwan_mark_callback_pending()
        queues = self.with_context(active_test=False).search([('callback_sync_pending', '=', True)], order='callback_sync_enabled, callback_expires_at, write_date, id', limit=100)
        for queue in queues.try_lock_for_update(allow_referencing=True):
            queue.invalidate_recordset()
            try:
                queue.env['liwan.telephony.agent']._liwan_request('PUT', f'/queues/{queue.id}', queue._liwan_agent_payload())
            except ApiError as error:
                _logger.warning('Callback queue delivery remains pending for queue %s: %s', queue.id, error.code)
                continue
            super(LiwanTelephonyQueue, queue).write({'callback_sync_pending': False})

    @api.constrains('number')
    def _check_number_is_not_an_emergency_number(self):
        refuse_emergency_numbers(self.env, self.mapped('number'))

    @api.constrains('number')
    def _check_number_is_not_an_extension(self):
        extensions = self.env['liwan.telephony.extension'].with_context(active_test=False)
        if extensions.search_count([('number', 'in', self.mapped('number'))]):
            raise ValidationError(self.env._('An extension already has this number.'))

    @api.constrains('no_answer_extension_id', 'no_answer_queue_id', 'company_id')
    def _check_no_answer_company(self):
        for queue in self:
            for target in (queue.no_answer_extension_id, queue.no_answer_queue_id):
                if target and target.company_id != queue.company_id:
                    raise ValidationError(
                        self.env._('The no-answer destination must belong to the same company as the queue.'),
                    )

    @api.constrains('no_answer_queue_id')
    def _check_no_answer_cycle(self):
        """A caller nobody answers must leave the queues eventually: no queue overflows into itself, directly or
        through other queues."""
        if self._has_cycle('no_answer_queue_id'):
            raise ApiError(
                422, 'invalid', self.env._('The no-answer destination would send callers back to this queue.'),
                field='noAnswerDestination',
            )

    @api.constrains('no_answer_number')
    def _check_no_answer_number_is_not_a_line_number(self):
        """A call forwarded to one of the tenant's own numbers comes back in through the provider: a loop that is
        billed on every round."""
        numbers = [queue.no_answer_number for queue in self if queue.no_answer_number]
        if self.env['liwan.telephony.line.number'].search_count([('number', 'in', numbers)]):
            raise ApiError(
                422, 'invalid', self.env._('The no-answer number is one of your own line numbers.'),
                field='noAnswerDestination',
            )

    def write(self, vals):
        if {'callback_revision', 'callback_sync_pending', 'callback_sync_enabled', 'callback_expires_at'}.intersection(vals):
            raise ApiError(403, 'forbidden', self.env._('Callback delivery state is managed by the service.'))
        changed_targets = self.filtered(lambda row: (vals.get('active') is False and row.active)
            or row.company_id.id != vals.get('company_id', row.company_id.id)
            or row.number != vals.get('number', row.number))
        if changed_targets:
            guard_personal_reference(changed_targets, 'queue')
            guard_ivr_reference(changed_targets, 'queue')
        if vals.get('active') is False and self.env['liwan.telephony.business.hours'].search_count([
            ('closed_queue_id', 'in', self.ids),
        ]):
            raise ApiError(422, 'invalid', self.env._('Business hours route to this queue. Change the closed destination first.'))
        routing_change = {'no_answer_type', 'no_answer_extension_id', 'no_answer_queue_id'}.intersection(vals)
        if routing_change:
            self.env['liwan.telephony.routing.fence']._liwan_acquire(self.company_id)
        result = super().write(vals)
        if routing_change:
            self.env['liwan.telephony.extension']._liwan_check_personal_cycles()
        if set(vals) - {'callback_revision', 'callback_sync_pending', 'callback_sync_enabled', 'callback_expires_at'}:
            self._liwan_mark_callback_pending()
        return result

    def unlink(self):
        guard_personal_reference(self, 'queue')
        guard_ivr_reference(self, 'queue')
        return super().unlink()

    def _liwan_agent_payload(self):
        """The ``PUT /queues/<id>`` payload sent to ``pbx-agent`` for this queue; an archived member is left out."""
        self.ensure_one()
        callback = (self.callback_enabled and self._liwan_callback_allowed()
                    and self.callback_expires_at and self.callback_expires_at > fields.Datetime.now())
        return {
            'callback_enabled': bool(callback),
            'callback_delay_seconds': self.callback_delay_seconds,
            'callback_revision': int(self.callback_revision),
            'callback_expires_at': int(self.callback_expires_at.replace(tzinfo=timezone.utc).timestamp()) if callback else 0,
            'callback_prompt': {'id': self.callback_prompt_id.id, 'content_base64': self.callback_prompt_id.with_context(bin_size=False).content.decode('ascii')} if callback else None,
            'database': self.env.cr.dbname,
            'company_id': self.company_id.id,
            'name': self.name,
            'number': self.number,
            'strategy': self.strategy,
            'max_wait_seconds': self.max_wait_seconds,
            'no_answer_retries': self.no_answer_retries,
            'max_waiting_callers': self.max_waiting_callers,
            'hold_music': self.hold_music,
            'position_announcement': bool(self.position_announcement),
            'wait_time_announcement': bool(self.wait_time_announcement),
            'position_announcement_seconds': self.position_announcement_seconds,
            'recording': self.recording,
            'no_answer': {'type': self.no_answer_type, 'target': self._liwan_no_answer_target()},
            'members': [
                {'extension': member.extension_id.number, 'position': member.position}
                for member in self.member_ids.sorted('position')
                if member.extension_id.active
            ],
            'active': bool(self.active),
        }

    def _liwan_no_answer_target(self):
        """The agent's name for the no-answer target: an extension number, a queue id, an announcement key, an E.164
        number, or None for a hang-up."""
        self.ensure_one()
        if self.no_answer_type == 'extension':
            return self.no_answer_extension_id.number
        if self.no_answer_type == 'queue':
            return str(self.no_answer_queue_id.id)
        if self.no_answer_type == 'announcement':
            return self.no_answer_announcement
        if self.no_answer_type == 'external':
            return self.no_answer_number
        return None

    def _liwan_queue_agent_push(self):
        """Queue syncing this queue to ``pbx-agent`` once this transaction has committed."""
        self.ensure_one()
        self._liwan_mark_callback_pending()
        self.env['liwan.telephony.agent']._liwan_request_after_commit(
            'PUT', f'/queues/{self.id}', self._liwan_agent_payload(),
        )

    @api.model
    def _liwan_queue_agent_delete(self, queue_id):
        """Queue deleting ``queue_id`` on ``pbx-agent`` once this transaction has committed."""
        self.env['liwan.telephony.agent']._liwan_request_after_commit('DELETE', f'/queues/{queue_id}')


class LiwanTelephonyQueueMember(models.Model):
    _name = 'liwan.telephony.queue.member'
    _description = 'Telephony queue member'
    _liwan_scope = 'company'
    _order = 'queue_id, position, id'

    queue_id = fields.Many2one('liwan.telephony.queue', required=True, ondelete='cascade', index=True)
    extension_id = fields.Many2one('liwan.telephony.extension', required=True, ondelete='cascade', index=True)
    position = fields.Integer(required=True, default=1)
    company_id = fields.Many2one('res.company', related='queue_id.company_id', store=True, index=True)

    _member_unique = models.Constraint('unique(queue_id, extension_id)', 'An extension joins a queue once.')
    _position_positive = models.Constraint('CHECK(position >= 1)', 'A member position starts at 1.')

    @api.constrains('extension_id', 'company_id')
    def _check_extension_company(self):
        for member in self:
            if member.extension_id.company_id != member.company_id:
                raise ValidationError(self.env._('A queue member must belong to the same company as the queue.'))
