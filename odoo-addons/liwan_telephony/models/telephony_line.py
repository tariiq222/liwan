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
import logging
import re

from odoo import api, fields, models
from odoo.exceptions import ValidationError

from odoo.addons.liwan_api.controllers.common import ApiError

_logger = logging.getLogger(__name__)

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
        database = self.env.cr.dbname
        line_id = self.id
        agent = self.env['liwan.telephony.agent']
        config = agent._liwan_config()
        if not (config[0] and config[1]):
            return
        payload = self._liwan_agent_payload()

        def push():
            try:
                agent._liwan_request('PUT', f'/lines/{line_id}', payload, config=config)
            except ApiError as error:
                _log_failed_sync(database, line_id, error.message)
            except Exception as error:  # noqa: BLE001 - a postcommit hook must not raise after the commit
                _log_failed_sync(database, line_id, type(error).__name__)

        self.env.cr.postcommit.add(push)

    @api.model
    def _liwan_queue_agent_delete(self, line_id):
        """Queue deleting ``line_id`` on ``pbx-agent`` once this transaction has committed."""
        database = self.env.cr.dbname
        agent = self.env['liwan.telephony.agent']
        config = agent._liwan_config()
        if not (config[0] and config[1]):
            return

        def remove():
            try:
                agent._liwan_request('DELETE', f'/lines/{line_id}', config=config)
            except ApiError as error:
                _log_failed_delete(database, line_id, error.message)
            except Exception as error:  # noqa: BLE001 - a postcommit hook must not raise after the commit
                _log_failed_delete(database, line_id, type(error).__name__)

        self.env.cr.postcommit.add(remove)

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

    @api.constrains('extension_id', 'queue_id', 'company_id')
    def _check_destination_company(self):
        for record in self:
            for target in (record.extension_id, record.queue_id):
                if target and target.company_id != record.company_id:
                    raise ValidationError(
                        self.env._('The routed destination must belong to the same company as the line.'),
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
        return {'did': self.number, 'target_type': self.destination_type, 'target': target}


def _log_failed_sync(database, line_id, reason):
    _logger.warning(
        'liwan_telephony: the agent did not take line %s of database %s: %s', line_id, database, reason,
    )


def _log_failed_delete(database, line_id, reason):
    _logger.warning(
        'liwan_telephony: the agent did not delete line %s of database %s: %s', line_id, database, reason,
    )
