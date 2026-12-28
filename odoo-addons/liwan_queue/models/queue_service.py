# Part of Odoo. See LICENSE file for full copyright and licensing details.
from contextlib import contextmanager

from psycopg2.errors import UniqueViolation

from odoo import api, fields, models
from odoo.exceptions import AccessError, ConcurrencyError
from odoo.fields import Command, Domain

from .queue_links import EVENTS
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_core.models.protected_write import marked

WRITING_MARKER = 'liwan_queue.service_writing'
# Refusal codes of the wire contract.
INVALID = 'invalid'
NOT_FOUND = 'not_found'
LINK_CONFLICT = 'link_conflict'


class LiwanQueueServiceWritten(models.AbstractModel):
    """A record only ``liwan.queue.service`` writes, whatever access the caller has."""

    _name = 'liwan.queue.service.written'
    _description = 'Record written by the queue service'
    _liwan_scope = 'global'

    def _liwan_check_service_writing(self):
        if WRITING_MARKER not in self.env.cr.precommit.data:
            raise AccessError(self.env._('Tickets change only through the queue service.'))

    @api.model_create_multi
    def create(self, vals_list):
        self._liwan_check_service_writing()
        return super().create(vals_list)

    def write(self, vals):
        self._liwan_check_service_writing()
        return super().write(vals)

    def unlink(self):
        self._liwan_check_service_writing()
        return super().unlink()


class LiwanQueueService(models.AbstractModel):
    """The only writer of tickets, steps and links. It runs in the caller's environment."""

    _name = 'liwan.queue.service'
    _description = 'LiwanOS queue service'
    _liwan_scope = 'global'

    @api.model
    def _liwan_writing(self):
        """Allow ticket, step and link writes inside the block.

        A savepoint or a commit clears the marker with the cursor's other precommit data, so keep both out of the block.
        """
        return marked(self.env, {WRITING_MARKER: ()})

    @contextmanager
    def _liwan_replaying_duplicates(self):
        """Turn a duplicate request key or open link into the error Odoo's request retry replays.

        The other row was committed after this transaction's snapshot, so only a replay can find it.
        """
        try:
            yield
        except UniqueViolation as error:
            Ticket, Link = self.env['liwan.queue.ticket'], self.env['liwan.queue.ticket.link']
            replayed = (Ticket._request_key_unique.full_name(Ticket), Link._open_link_unique.full_name(Link))
            if error.diag.constraint_name not in replayed:
                raise
            message = 'the same ticket was issued by a concurrent transaction; retry transaction'
            raise ConcurrencyError(message) from error

    @api.model
    def _liwan_emit(self, step, event):
        if event not in EVENTS:
            message = f'unknown queue event {event!r}'
            raise ValueError(message)
        self.env['liwan.queue.links']._liwan_on_step_event(step, event)

    @api.model
    def _liwan_issue(
        self, queue, *, source, priority_class='walk_in', priority=None, display_label=None, links=(), issuer=None,
        request_key=None,
    ):
        """A new ticket waiting for QUEUE, or the one ISSUER already got today with the same REQUEST_KEY.

        ISSUER is ``user-<id>``, ``device-<id>`` or ``entry-<company id>``. LINKS must have no open ticket: a consumer
        issues through ``_liwan_ensure_ticket``.
        """
        if request_key:
            issued = self._liwan_issued(issuer, request_key)
            if issued:
                return issued
        company = self.env.company
        now = fields.Datetime.now()
        day = self.env['liwan.queue.settings']._liwan_today(company, now)
        queue = self._liwan_active_record(queue)
        if not queue:
            raise LiwanAccessRule(NOT_FOUND, self.env._('This service does not exist.'), field='queue_id', status=404)
        self._liwan_check_priority(priority_class, priority)
        self._liwan_check_link_kinds(links)
        last = self.env['liwan.queue.counter']._liwan_next(queue, day)
        with self._liwan_writing(), self._liwan_replaying_duplicates():
            ticket = self.env['liwan.queue.ticket'].create({
                'company_id': company.id,
                'number': '%s-%03d' % (queue.prefix, last),
                'day': day,
                'priority_class': priority_class,
                'priority_id': priority.id if priority else False,
                'display_label': display_label,
                'source': source,
                'request_key': self._liwan_stored_key(issuer, request_key) if request_key else False,
                'step_ids': [Command.create({'queue_id': queue.id, 'entered_at': now, 'queued_at': now})],
                'link_ids': self._liwan_link_commands(links),
            })
        self._liwan_emit(ticket.step_ids, 'issued')
        self._liwan_notify_operators(queue)
        return ticket

    @api.model
    def _liwan_issued(self, issuer, request_key):
        """The ticket ISSUER already got today with REQUEST_KEY, or an empty recordset."""
        company = self.env.company
        return self.env['liwan.queue.ticket'].search([
            ('company_id', '=', company.id),
            ('day', '=', self.env['liwan.queue.settings']._liwan_today(company)),
            ('request_key', '=', self._liwan_stored_key(issuer, request_key)),
        ])

    @api.model
    def _liwan_stored_key(self, issuer, request_key):
        if not issuer:
            message = 'a request key needs its issuer'
            raise ValueError(message)
        return f'{issuer}:{request_key}'

    @api.model
    def _liwan_ensure_ticket(self, queue, links, priority_class, display_label=None):
        """The open ticket holding any of LINKS (``(kind, ref)`` pairs), given those it lacks, or a new one for QUEUE."""
        links = self._liwan_normalized_links(links)
        ticket = self._liwan_open_tickets(links)
        if len(ticket) > 1:
            raise LiwanAccessRule(
                LINK_CONFLICT, self.env._('These records already have different open tickets.'), status=409,
                details={'ticket_ids': sorted(ticket.ids)},
            )
        if not ticket:
            return self._liwan_issue(
                queue, source='consumer', priority_class=priority_class, display_label=display_label, links=links,
            )
        held = {(link.kind, link.ref) for link in ticket.link_ids}
        missing = [link for link in links if link not in held]
        if missing:
            self._liwan_check_link_kinds(missing)
            with self._liwan_writing(), self._liwan_replaying_duplicates():
                # Through the ticket, not the link model: this also updates the ticket's row, so a concurrent close of
                # the ticket conflicts with it instead of leaving an open link on a closed ticket.
                ticket.write({'link_ids': self._liwan_link_commands(missing)})
        return ticket

    @api.model
    def _liwan_ticket_for(self, link):
        """The open ticket of LINK, a ``(kind, ref)`` pair, in the current company, or an empty recordset."""
        return self._liwan_open_tickets([link])

    @api.model
    def _liwan_open_tickets(self, links):
        held = Domain.OR(
            Domain('kind', '=', kind) & Domain('ref', '=', ref) for kind, ref in self._liwan_normalized_links(links)
        )
        return self.env['liwan.queue.ticket.link'].search(
            held & Domain('ticket_state', '=', 'open') & Domain('company_id', '=', self.env.company.id),
        ).ticket_id

    @api.model
    def _liwan_link_commands(self, links):
        return [Command.create({'kind': kind, 'ref': ref}) for kind, ref in self._liwan_normalized_links(links)]

    @api.model
    def _liwan_normalized_links(self, links):
        """LINKS without repeats and with each ref as the text it is stored as: a consumer may pass a record id."""
        links = list(links)
        without_ref = sorted({kind for kind, ref in links if not ref})
        if without_ref:
            message = f'links without a ref: {without_ref}'
            raise ValueError(message)
        return list(dict.fromkeys((kind, str(ref)) for kind, ref in links))

    @api.model
    def _liwan_check_link_kinds(self, links):
        unknown = {kind for kind, _ref in links} - self.env['liwan.queue.links']._liwan_link_kinds()
        if unknown:
            message = f'unregistered link kinds: {sorted(unknown)}'
            raise ValueError(message)

    @api.model
    def _liwan_check_priority(self, priority_class, priority):
        if priority_class == 'special':
            valid = bool(priority and self._liwan_active_record(priority))
        else:
            valid = not priority
        if not valid:
            raise LiwanAccessRule(
                INVALID, self.env._('A special ticket, and no other, needs an active priority category.'),
                field='priority_id',
            )

    @api.model
    def _liwan_active_record(self, record):
        """RECORD when it is active and of the current company, else an empty recordset."""
        return self.env[record._name].with_context(active_test=True).search([
            ('id', '=', record.id), ('company_id', '=', self.env.company.id),
        ])
