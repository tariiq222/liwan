# Part of Odoo. See LICENSE file for full copyright and licensing details.
import json
import uuid

from odoo import Command, api, fields, models
from odoo.exceptions import ValidationError

from .constants import DELIVERY_RETENTION, EVENT_BODY_MAX_BYTES, FEATURE

PURGE_BATCH = 1000
OCCURRED_AT_FORMAT = '%Y-%m-%dT%H:%M:%SZ'


def serialise(envelope):
    """The exact body of an event: compact JSON, UTF-8 text, keys in the order of the envelope (spec section 3); None when
    ``envelope`` is not plain JSON (a value that is not JSON, a NaN, a lone surrogate)."""
    try:
        body = json.dumps(envelope, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
        body.encode('utf-8')
    except (TypeError, ValueError):
        return None
    return body


def absent_paths(data, personal, prefix=''):
    """The dotted paths of the template ``personal`` that ``data`` does not have."""
    absent = []
    for key, replacement in personal.items():
        if key not in data or (isinstance(replacement, dict) and not isinstance(data[key], dict)):
            absent.append(prefix + key)
        elif isinstance(replacement, dict):
            absent += absent_paths(data[key], replacement, f'{prefix}{key}.')
    return absent


def without_personal(data, personal):
    """``data`` with the values of the template ``personal`` in place of its own; a key ``data`` lacks is not added."""
    replaced = dict(data)
    for key in personal.keys() & data.keys():
        replacement = personal[key]
        if isinstance(replacement, dict):
            replacement = without_personal(data[key], replacement) if isinstance(data[key], dict) else None
        replaced[key] = replacement
    return replaced


class LiwanIntegrationEventCounter(models.Model):
    """The last sequence number of one company. Written only by ``_liwan_next_sequence`` and ``_liwan_serialize_emitters``
    of ``liwan.integration.event``."""
    _name = 'liwan.integration.event.counter'
    _description = 'LiwanOS outbound event sequence counter'
    _liwan_scope = 'company'

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade')
    last_sequence = fields.Integer(required=True, default=0)

    _company_unique = models.Constraint('UNIQUE(company_id)', 'A company has one event counter.')


class LiwanIntegrationEvent(models.Model):
    """The outbox: one signed event of one company, stored as the exact body every attempt sends (spec section 3).

    An application emits through ``_liwan_emit`` inside its own transaction; nothing is sent from there. The delivery
    cron sends the events' dispatches. Events are kept 30 days.

    When a customer is erased, the events that carry its data are redacted in place and never cancelled: a pending one
    is still sent, under the same id and sequence, with the replacement values its type declares.
    """
    _name = 'liwan.integration.event'
    _description = 'LiwanOS outbound event'
    _liwan_scope = 'company'
    _order = 'id desc'

    company_id = fields.Many2one('res.company', required=True, index=True, ondelete='cascade')
    # The envelope `id`: UUID version 4, lowercase; a redelivery carries the same one.
    event_uuid = fields.Char(required=True, copy=False, index=True)
    event_type = fields.Char(required=True, index=True)
    sequence = fields.Integer(required=True, copy=False)
    occurred_at = fields.Datetime(required=True, index=True)
    body = fields.Text(required=True, copy=False)
    # The parties whose personal data the body carries (not everyone the event relates to), archived ones included.
    partner_ids = fields.Many2many(
        'res.partner', relation='liwan_integration_event_partner_rel', column1='event_id', column2='partner_id',
        context={'active_test': False}, copy=False,
    )
    redacted_at = fields.Datetime(copy=False, readonly=True)

    _event_uuid_unique = models.Constraint('UNIQUE(event_uuid)', 'An event id is unique.')
    _company_sequence_unique = models.Constraint('UNIQUE(company_id, sequence)', 'A sequence number is used once per company.')
    _sequence_positive = models.Constraint('CHECK(sequence >= 1)', 'A sequence number starts at 1.')

    @api.model
    def _liwan_emit(self, event_type, data, partners):
        """Record the event ``event_type`` with ``data`` for the endpoints of the current company that receive it.

        The one call an application makes, inside its own transaction::

            self.env['liwan.integration.event']._liwan_emit('finance.invoice.paid', {'invoice_id': invoice.id, ...}, partner)

        ``partners`` is the parties whose personal data ``data`` carries, so that an erase finds the event; it is empty
        exactly when the type declares no personal data. A type that no addon registered, partners that do not match the
        type, or data without a declared personal path is a programming error (``ValidationError``), refused before
        anything else is asked, so it also shows where nobody listens. Nothing is recorded while the
        owning application's feature (or ``integrations.enabled``) is closed, and nothing when no active endpoint of
        the company receives the type: no sequence number is spent on an event nobody gets. The event and one dispatch
        per receiving endpoint are written in the caller's transaction, so a rollback leaves no trace and nothing is
        ever sent. No network I/O and no commit happen here. Returns the event, or an empty recordset.
        """
        registry = self.env['liwan.integration.registry']
        definition = registry._liwan_event_type_map().get(event_type)
        if definition is None:
            raise ValidationError(self.env._('The event type %(type)s is not registered.', type=event_type))
        if not isinstance(data, dict):
            raise ValidationError(self.env._('The data of an event is an object.'))
        self._liwan_check_personal(definition, data, partners)
        service = self.env['liwan.entitlement.service']
        if not (registry._liwan_event_type_open(definition) and service._liwan_feature_included(FEATURE)):
            return self.browse()
        # Elevated on purpose (one documented case in tools/arch_documented_sudo.json): the application that emits
        # holds no ACL row on the outbox models, and the company is given explicitly instead of by record rule.
        outbox = self.sudo()
        company = self.env.company
        endpoints = outbox.env['liwan.integration.endpoint'].search(
            [('company_id', '=', company.id), ('state', '=', 'active')],
        ).filtered(lambda endpoint: event_type in endpoint.event_types)
        if not endpoints:
            return outbox.browse()
        # Not a flushing savepoint: that would run and clear the caller's precommit callbacks and policy markers
        # (``cr.precommit.data``). The sequence number is taken by SQL and the store raises before it writes anything
        # the ORM holds, so rolling the savepoint back gives the number back and leaves the cache alone.
        with self.env.cr.savepoint(flush=False):
            return outbox._liwan_store(company, event_type, data, partners, endpoints)

    @api.model
    def _liwan_check_personal(self, definition, data, partners):
        """Refuse an emit whose ``data`` or ``partners`` do not match the personal data its type declares."""
        if not isinstance(partners, models.BaseModel) or partners._name != 'res.partner':
            raise ValidationError(self.env._('The partners of an event are contacts.'))
        absent = absent_paths(data, definition['personal'])
        if absent:
            raise ValidationError(self.env._(
                'The data of the event %(type)s has no %(paths)s.', type=definition['type'], paths=', '.join(absent),
            ))
        if bool(definition['personal']) != bool(partners):
            raise ValidationError(self.env._(
                'The event %(type)s names its partners exactly when it carries personal data.', type=definition['type'],
            ))

    def _liwan_store(self, company, event_type, data, partners, endpoints):
        """Take the next sequence number, build the body and write the event and its dispatches."""
        sequence = self._liwan_next_sequence(company.id)
        occurred_at = fields.Datetime.now()
        event_uuid = str(uuid.uuid4())
        body = serialise({
            'id': event_uuid, 'type': event_type, 'version': 1, 'sequence': sequence,
            'occurred_at': occurred_at.strftime(OCCURRED_AT_FORMAT), 'data': data,
        })
        if body is None:
            raise ValidationError(self.env._('The data of an event must be JSON.'))
        if len(body.encode('utf-8')) > EVENT_BODY_MAX_BYTES:
            raise ValidationError(self.env._('An event is at most %(size)s KB.', size=EVENT_BODY_MAX_BYTES // 1024))
        event = self.create({
            'company_id': company.id, 'event_uuid': event_uuid, 'event_type': event_type, 'sequence': sequence,
            'occurred_at': occurred_at, 'body': body, 'partner_ids': [Command.set(partners.ids)],
        })
        self.env['liwan.integration.dispatch'].create([
            {'event_id': event.id, 'endpoint_id': endpoint.id, 'company_id': company.id, 'next_attempt_at': occurred_at}
            for endpoint in endpoints
        ])
        return event

    @api.model
    def _liwan_next_sequence(self, company_id):
        """The next sequence number of ``company_id``, strictly increasing and gap-free.

        One atomic upsert on the company's counter row: the row stays locked until the business transaction ends, so
        numbers are unique, gap-free and follow commit order, and a rollback gives the number back. A second emitter of
        the company that is still running does not take the next number from its own snapshot: under REPEATABLE READ it
        waits for the first transaction and then fails with a serialization error. An HTTP caller is retried by Odoo;
        a cron emitter is not, and must catch the error and run again.
        """
        self.env.cr.execute(
            'INSERT INTO liwan_integration_event_counter (company_id, last_sequence) VALUES (%s, 1) '
            'ON CONFLICT (company_id) DO UPDATE SET last_sequence = liwan_integration_event_counter.last_sequence + 1 '
            'RETURNING last_sequence',
            (company_id,),
        )
        return self.env.cr.fetchone()[0]

    # --- the erase of a customer ---

    @api.model
    def _liwan_serialize_emitters(self):
        """Make this transaction and every emitter of the session's companies conflict on the companies' counter rows.

        An emitter that read a customer before its erase could otherwise commit the old values right after it. Both
        write the counter row, so under REPEATABLE READ one of them fails with a serialization error and its retry reads
        the other's result. The sequence number does not move.
        """
        self.env.cr.execute(
            'INSERT INTO liwan_integration_event_counter (company_id, last_sequence) '
            'SELECT company_id, 0 FROM unnest(%s) AS company_id ORDER BY company_id '
            'ON CONFLICT (company_id) DO UPDATE SET last_sequence = liwan_integration_event_counter.last_sequence',
            (self.env.companies.ids,),
        )

    def _liwan_redact(self):
        """Replace the personal values in the stored bodies, once per event; return the events redacted now.

        The envelope, the row and its dispatches and log stay as they are, whatever the state of the delivery. The data
        of a type that is no longer registered is emptied: nobody can say what in it is personal.
        """
        registered = self.env['liwan.integration.registry']._liwan_event_type_map()
        events = self.filtered(lambda event: not event.redacted_at)
        now = fields.Datetime.now()
        for event in events:
            envelope = json.loads(event.body)
            definition = registered.get(event.event_type)
            envelope['data'] = without_personal(envelope['data'], definition['personal']) if definition else {}
            event.write({'body': serialise(envelope), 'redacted_at': now})
        return events

    @api.model
    def _liwan_purge_old(self):
        """Delete the events past their 30 days with their dispatches and log rows, and forget expired previous secrets.

        Daily cron, root user.
        """
        cutoff = fields.Datetime.now() - DELIVERY_RETENTION
        cron = self.env['ir.cron']
        while True:
            old = self.search([('occurred_at', '<', cutoff)], limit=PURGE_BATCH)
            if not old:
                break
            old.unlink()
            if cron._commit_progress(len(old)) <= 0:
                return
        self.env['liwan.integration.endpoint']._liwan_clear_expired_previous()
