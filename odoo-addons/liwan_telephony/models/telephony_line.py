# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A line: how a company's calls reach the outside world, and how they arrive.

Two technical modes (design section 5):

* mode ``a``: Liwan's Asterisk connects to the provider, and ``auth_method`` says how: an allowlisted address (``ip``)
  or a username and password (``credentials``).
* mode ``b``: a device at the company site (an FXO or GSM gateway) registers to Liwan.

The company's numbers on the line are rows of ``liwan.telephony.line.number``, each optionally routed to an internal
extension or a queue of the same company: ``destination_type`` names which, and only that target is set. No provider or gateway password is stored here: credentials are forwarded straight to
``pbx-agent`` and never persisted in Odoo.
"""
import re

from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .telephony_ivr import (
    guard_ivr_reference,
    lock_ivr_publications,
    lock_ivr_reference,
)
from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_telephony.models.feature_registry import IVR_FEATURE

KINDS = (
    ('sip_trunk', 'SIP trunk from a provider'),
    ('analog_gateway', 'Analog line through a gateway'),
    ('mobile_gateway', 'Mobile SIM through a gateway'),
)
MODES = (('a', 'Liwan connects to the provider'), ('b', 'The device registers to Liwan'))
AUTH_METHODS = (('ip', 'Provider allowlists our address'), ('credentials', 'Username and password'))
# Where a number of a line may send its calls.
DID_DESTINATION_TYPES = (('extension', 'Extension'), ('queue', 'Queue'))
LINE_STATES = (
    ('untested', 'Untested'),
    ('connected', 'Connected'),
    ('unregistered', 'Unregistered'),
    ('failed', 'Failed'),
)
NAME_MAX_LENGTH = 120
HOST_MAX_LENGTH = 253
USERNAME_MAX_LENGTH = 80
PASSWORD_MAX_LENGTH = 128
STATE_DETAIL_MAX_LENGTH = 255
# A provider host is a lower or mixed case host name or an IPv4 address: letters, digits, dots and inner hyphens.
PROVIDER_HOST = re.compile(r'^[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?$')
PORT_MIN, PORT_MAX = 1, 65535
DEFAULT_PROVIDER_PORT = 5060
CONCURRENT_MIN, CONCURRENT_MAX = 1, 1000
DEFAULT_MAX_CONCURRENT = 1
# The digits the provider wants before every dialled number; none means it wants the number as dialled.
DIAL_PREFIX_MAX_DIGITS = 10
# E.164: a plus, a country code that does not start with zero, and at most fifteen digits in all.
E164 = re.compile(r'^\+[1-9][0-9]{6,14}$')


class LiwanTelephonyLine(models.Model):
    _name = 'liwan.telephony.line'
    _description = 'Telephony line'
    _liwan_scope = 'company'
    _order = 'name'
    _rec_name = 'name'

    name = fields.Char(required=True)
    kind = fields.Selection(KINDS, required=True, default='sip_trunk')
    mode = fields.Selection(MODES, compute='_compute_mode', store=True)
    auth_method = fields.Selection(AUTH_METHODS, default='credentials', required=True)
    provider_host = fields.Char()
    provider_port = fields.Integer(default=DEFAULT_PROVIDER_PORT, required=True)
    auth_username = fields.Char()
    number_ids = fields.One2many('liwan.telephony.line.number', 'line_id')
    remote_range_ids = fields.One2many('liwan.telephony.line.remote.range', 'line_id')
    outbound_format = fields.Char(help='The digits the provider wants before every dialled number, for example 9665.')
    caller_id = fields.Char(help='The number shown to the called party.')
    max_concurrent = fields.Integer(default=DEFAULT_MAX_CONCURRENT, required=True)
    state = fields.Selection(LINE_STATES, required=True, default='untested')
    state_detail = fields.Char()
    last_tested_at = fields.Datetime()
    is_default_outbound = fields.Boolean(default=False)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        'res.company', required=True, default=lambda self: self.env.company, index=True,
    )

    @api.depends('kind')
    def _compute_mode(self):
        for line in self:
            line.mode = 'a' if line.kind == 'sip_trunk' else 'b'

    def _liwan_agent_payload(self, *, auth_password=None, generate_credentials=False):
        """The ``PUT /lines/<id>`` payload sent to ``pbx-agent`` for this line."""
        self.ensure_one()
        return {
            'database': self.env.cr.dbname,
            'company_id': self.company_id.id,
            'kind': self.kind,
            'mode': self.mode,
            'auth_method': self.auth_method,
            'provider_host': self.provider_host or None,
            'provider_port': self.provider_port,
            'auth_username': self.auth_username or None,
            'auth_password': auth_password,
            'outbound_format': self.outbound_format or None,
            'caller_id': self.caller_id or None,
            'max_concurrent': self.max_concurrent,
            'active': bool(self.active),
            'is_default_outbound': bool(self.is_default_outbound),
            'generate_credentials': bool(generate_credentials),
            'routes': [route for row in self.number_ids if (route := row._liwan_agent_route())],
        }

    def write(self, vals):
        if vals.get('active') is False or 'company_id' in vals:
            guard_ivr_reference(self, 'line')
        companies = self.company_id
        result = super().write(vals)
        if {'active', 'company_id', 'kind', 'is_default_outbound'}.intersection(vals):
            self.env['liwan.telephony.queue'].with_context(active_test=False).search([
                ('company_id', 'in', (companies | self.company_id).ids), ('callback_enabled', '=', True),
            ])._liwan_mark_callback_pending()
        return result

    def unlink(self):
        guard_ivr_reference(self, 'line')
        return super().unlink()

    def _liwan_set_default_outbound(self):
        """Mark this line as the sole default outbound line of its company."""
        self.ensure_one()
        others = self.with_context(active_test=False).search([
            ('company_id', '=', self.company_id.id),
            ('id', '!=', self.id),
            ('is_default_outbound', '=', True),
        ])
        if others:
            others.write({'is_default_outbound': False})
        if not self.is_default_outbound:
            self.write({'is_default_outbound': True})

    def _liwan_queue_agent_push(self):
        """Queue syncing this line to ``pbx-agent`` once this transaction has committed."""
        self.ensure_one()
        self._liwan_push_routing_dependencies()
        line_id = self.id

        def reload_pending(answer):
            # The write succeeded; the agent retries the trunk's reload on the next push of this line.
            if answer.get('gateway_reload_pending') is True:
                return f'line {line_id} was saved but its trunk reload is pending until the next push of the line'
            return None

        self.env['liwan.telephony.agent']._liwan_request_after_commit(
            'PUT', f'/lines/{line_id}', self._liwan_agent_payload(), check_answer=reload_pending,
        )

    def _liwan_push_routing_dependencies(self, *, after_commit=True):
        """Seed older cell snapshots' company ownership before accepting an opted-in DID."""
        self.ensure_one()
        followed = self.number_ids.filtered(lambda row: row._liwan_follows_business_hours())
        if not followed:
            return
        hours = self.env['liwan.telephony.business.hours'].search([('company_id', '=', self.company_id.id)], limit=1)
        extensions = followed.extension_id
        queues = followed.queue_id
        if not after_commit:
            extensions |= hours.closed_extension_id
            queues |= hours.closed_queue_id
        agent = self.env['liwan.telephony.agent']
        send = agent._liwan_request_after_commit if after_commit else agent._liwan_request
        for extension in extensions:
            send('PUT', f'/extensions/{extension.number}', {
                'database': self.env.cr.dbname, 'company_id': extension.company_id.id, 'active': bool(extension.active),
            })
        for queue in queues:
            send('PUT', f'/queues/{queue.id}', queue._liwan_agent_payload())
        if after_commit and hours:
            hours._liwan_queue_agent_push()

    @api.model
    def _liwan_queue_agent_delete(self, line_id):
        """Queue deleting ``line_id`` on ``pbx-agent`` once this transaction has committed."""
        self.env['liwan.telephony.agent']._liwan_request_after_commit('DELETE', f'/lines/{line_id}')

    def _liwan_record_support_credentials(self, *, reset):
        """Vendor support, when it is the caller, was given the device credentials of this gateway line, new or RESET: the
        customer's access log keeps who and which line, never the credentials."""
        self.ensure_one()
        service = self.env['liwan.access.service']
        if service._liwan_is_vendor_support(self.env.user):
            self.env['liwan.access.audit']._liwan_log(
                'support.line_credentials_issued', self.company_id, company=service._liwan_policy_company(),
                after={'line_id': self.id, 'line': self.name, 'reset': reset},
            )

    @api.model
    def _liwan_extract_provisioning(self, answer):
        """Extract one-time gateway provisioning credentials from ``pbx-agent``'s answer, or ``None``.

        The device password is returned once to the caller and is never stored on ``liwan.telephony.line``.
        """
        if not isinstance(answer, dict):
            return None
        raw_username = answer.get('device_username')
        password = answer.get('device_password')
        raw_host = answer.get('sip_host')
        sip_port = answer.get('sip_port')
        if not isinstance(raw_username, str) or not isinstance(password, str) or not isinstance(raw_host, str):
            return None
        username = raw_username.strip()
        sip_host = raw_host.strip()
        if (
            not username or len(username) > USERNAME_MAX_LENGTH
            or not password.strip() or len(password) > PASSWORD_MAX_LENGTH
            or not sip_host or len(sip_host) > HOST_MAX_LENGTH
            or type(sip_port) is not int or not PORT_MIN <= sip_port <= PORT_MAX
        ):
            return None
        return {
            'deviceUsername': username,
            'devicePassword': password,
            'sipHost': sip_host,
            'sipPort': sip_port,
        }


class LiwanTelephonyLineNumber(models.Model):
    _name = 'liwan.telephony.line.number'
    _description = 'Telephony line number'
    _liwan_scope = 'company'
    _order = 'line_id, number'

    line_id = fields.Many2one('liwan.telephony.line', required=True, ondelete='cascade', index=True)
    number = fields.Char(required=True)
    follow_business_hours = fields.Boolean(default=False)
    destination_type = fields.Selection(DID_DESTINATION_TYPES)
    extension_id = fields.Many2one('liwan.telephony.extension', ondelete='restrict', index=True)
    queue_id = fields.Many2one('liwan.telephony.queue', ondelete='restrict', index='btree_not_null')
    company_id = fields.Many2one('res.company', related='line_id.company_id', store=True, index=True)

    _number_unique = models.Constraint('unique(line_id, number)', 'A line lists each of its numbers once.')
    _number_e164 = models.Constraint(
        "CHECK(number ~ '^\\+[1-9][0-9]{6,14}$')", 'A line number is in E.164.',
    )

    # ``IS NOT DISTINCT FROM``: a plain ``=`` is NULL for an untyped row, and a CHECK that is NULL passes.
    _destination_target = models.Constraint(
        "CHECK((extension_id IS NOT NULL) = (destination_type IS NOT DISTINCT FROM 'extension')"
        " AND (queue_id IS NOT NULL) = (destination_type IS NOT DISTINCT FROM 'queue'))",
        'A line number routes to the target its destination type names.',
    )

    def write(self, vals):
        if {'number', 'line_id', 'destination_type', 'extension_id', 'queue_id'} & set(vals):
            lock_ivr_publications(self)
        for row in self:
            changed_identity = any(key in vals and vals[key] != (row.line_id.id if key == 'line_id' else row.number) for key in ('number', 'line_id'))
            invalid_route = False
            if {'destination_type', 'extension_id', 'queue_id'} & set(vals):
                kind = vals.get('destination_type', row.destination_type)
                if kind == 'extension':
                    target = self.env['liwan.telephony.extension'].browse(vals.get('extension_id', row.extension_id.id))
                elif kind == 'queue':
                    target = self.env['liwan.telephony.queue'].browse(vals.get('queue_id', row.queue_id.id))
                else:
                    target = False
                if target:
                    lock_ivr_reference(target)
                    target.invalidate_recordset(['active', 'company_id'])
                invalid_route = not target or not target.active or target.company_id != row.company_id
                if kind == 'queue' and not self.env['liwan.entitlement.service']._liwan_feature_included('telephony.queues'):
                    invalid_route = True
            if changed_identity or invalid_route:
                guard_ivr_reference(row, 'number')
        return super().write(vals)

    def unlink(self):
        guard_ivr_reference(self, 'number')
        return super().unlink()

    @api.constrains('extension_id', 'queue_id', 'company_id')
    def _check_destination_company(self):
        for record in self:
            for target in (record.extension_id, record.queue_id):
                if target and target.company_id != record.company_id:
                    raise ValidationError(
                        self.env._('The routed destination must belong to the same company as the line.'),
                    )

    @api.constrains('follow_business_hours', 'company_id')
    def _check_business_hours(self):
        for row in self.filtered('follow_business_hours'):
            hours = self.env['liwan.telephony.business.hours'].search([('company_id', '=', row.company_id.id)], limit=1)
            if not hours.closed_type:
                raise ApiError(422, 'invalid', self.env._('Configure a closed destination before following business hours.'), field='numbers')

    @api.constrains('number')
    def _check_number_is_not_a_no_answer_number(self):
        """The other side of the queue's rule: a queue that forwards to this number would call itself back."""
        queues = self.env['liwan.telephony.queue'].with_context(active_test=False)
        if queues.search_count([('no_answer_number', 'in', self.mapped('number'))]):
            raise ApiError(
                422, 'invalid', self.env._('A queue sends unanswered calls to this number. Change the queue first.'),
                field='numbers',
            )

    def _liwan_agent_route(self):
        """The agent's route for this number, or None when it routes nowhere or to an archived target."""
        self.ensure_one()
        if self.destination_type == 'extension' and self.extension_id.active:
            target = self.extension_id.number
        elif self.destination_type == 'queue' and self.queue_id.active:
            target = str(self.queue_id.id)
        else:
            return None
        return {
            'did': self.number, 'target_type': self.destination_type, 'target': target,
            'follow_business_hours': self._liwan_follows_business_hours(),
        }

    def _liwan_follows_business_hours(self):
        """Whether the agent applies the business hours to this number: the stored opt-in while the tenant has the IVR
        feature. Withdrawing the feature leaves the stored flag as it is, and the agent is told ``false``."""
        self.ensure_one()
        return bool(self.follow_business_hours) and self.env['liwan.entitlement.service']._liwan_feature_included(
            IVR_FEATURE,
        )
