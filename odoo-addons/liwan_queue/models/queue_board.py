# Part of Odoo. See LICENSE file for full copyright and licensing details.
import hashlib

from odoo import api, fields, models

from .queue_calling import OCCUPYING_STATES
from .queue_settings import DEFAULTS
from .queue_transitions import OPEN_STATES

NEXT_LIMIT = 5
# How many of today's last served tickets give the average service time of a service.
SERVED_SAMPLE = 20
# How many of today's last calls a display shows.
CALLS_LIMIT = 10


class LiwanQueueBoard(models.AbstractModel):
    """What a branch looks like now, computed on every read from the steps. It writes nothing.

    The answers hold records and naive UTC times; the serializers give them their wire shape.
    """

    _name = 'liwan.queue.board'
    _description = 'LiwanOS queue board'
    _liwan_scope = 'global'

    @api.model
    def _liwan_board(self, company, user):
        """The services and service points of COMPANY; ``my_point`` is the one USER operates there."""
        now = fields.Datetime.now()
        in_company = [('company_id', '=', company.id)]
        queues = self.env['liwan.queue.queue'].search(in_company)
        points = self.env['liwan.queue.point'].search(in_company)
        Step = self.env['liwan.queue.ticket.step']
        occupying = Step.search([
            ('point_id', 'in', points.ids), ('state', 'in', OCCUPYING_STATES),
        ]).grouped('point_id')
        return {
            'day': self.env['liwan.queue.settings']._liwan_today(company, now),
            'server_time': now,
            'cursor': self._liwan_cursor(company),
            'my_point': points.filtered(lambda point: point.operator_id == user),
            'queues': [self._liwan_board_queue(queue, now) for queue in queues],
            'points': [{'point': point, 'current': occupying.get(point, Step).ticket_id} for point in points],
        }

    @api.model
    def _liwan_board_queue(self, queue, now):
        ordered = self.env['liwan.queue.ordering']._liwan_ordered_waiting(queue, now)
        steps = self.env['liwan.queue.ticket.step'].browse(ordered)
        # The same time the long-wait bell counts from.
        oldest = min(steps.mapped('queued_at'), default=None)
        return {
            'queue': queue,
            'issuing_open': self.env['liwan.queue.hours']._liwan_issuing_open(queue, now),
            'waiting': len(steps),
            'longest_wait_seconds': int((now - oldest).total_seconds()) if oldest else None,
            'next': steps[:NEXT_LIMIT].ticket_id,
        }

    @api.model
    def _liwan_cursor(self, company, queues=None, extra=()):
        """An opaque text that changes whenever an answer about COMPANY could. It is stored nowhere.

        QUEUES narrows the scope to some services, and EXTRA adds plain values the caller's answer depends on. Time
        alone moves two parts of it: the branch day, and whether each service is issuing now.
        """
        now = fields.Datetime.now()
        day = self.env['liwan.queue.settings']._liwan_today(company, now)
        in_company = [('company_id', '=', company.id)]
        in_queues, of_points, of_hours = in_company, in_company, in_company
        if queues is None:
            queues = self.env['liwan.queue.queue'].search(in_company)
        else:
            in_queues = [*in_company, ('id', 'in', queues.ids)]
            of_points = [*in_company, ('queue_ids', 'in', queues.ids)]
            of_hours = [*in_company, ('queue_id', 'in', [False, *queues.ids])]
        Hours = self.env['liwan.queue.hours']
        # By state and with the calls, because a write that started first may commit last: its older write_date then
        # changes no maximum, but it still moves a step or calls it again.
        steps = self.env['liwan.queue.ticket.step']._read_group(
            self._liwan_day_steps(company, queues, day), ['state'], ['write_date:max', '__count', 'call_count:sum'],
        )
        configuration = [
            self.env[model].with_context(active_test=False)._read_group(domain, [], ['write_date:max', '__count'])
            for model, domain in (
                ('liwan.queue.queue', in_queues),
                ('liwan.queue.point', of_points),
                ('liwan.queue.priority', in_company),
                ('liwan.queue.hours', of_hours),
                ('liwan.queue.settings', in_company),
            )
        ]
        issuing = [(queue.id, Hours._liwan_issuing_open(queue, now)) for queue in queues]
        parts = (day, issuing, sorted(steps), configuration, tuple(extra))
        return hashlib.sha256(repr(parts).encode()).hexdigest()

    @api.model
    def _liwan_day_steps(self, company, queues, day):
        """The domain of the steps in QUEUES of the branch day DAY.

        An open step of an earlier day still waits, until the day end closes it.
        """
        return [
            ('queue_id', 'in', queues.ids),
            '|', ('entered_at', '>=', self._liwan_day_start(company, day)), ('state', 'in', OPEN_STATES),
        ]

    @api.model
    def _liwan_waiting_ahead(self, step):
        """How many tickets are called before STEP; none once it does not wait."""
        if step.state != 'waiting':
            return 0
        return self.env['liwan.queue.ordering']._liwan_ordered_waiting(step.queue_id, fields.Datetime.now()).index(step.id)

    @api.model
    def _liwan_estimated_wait_minutes(self, queue, ahead):
        """The minutes until AHEAD tickets of QUEUE are served, from the last service times of today.

        None while the branch does not show it, before the first served ticket and while no service point is open. Only
        services the queue timed itself have a ``started_at``.
        """
        company = queue.company_id
        Settings = self.env['liwan.queue.settings']
        if not Settings._liwan_value(company, 'show_estimated_wait'):
            return None
        served = self.env['liwan.queue.ticket.step'].search([
            ('queue_id', '=', queue.id),
            ('entered_at', '>=', self._liwan_day_start(company, Settings._liwan_today(company))),
            ('outcome', '=', 'served'),
            ('started_at', '!=', False),
        ], order='left_at DESC, id DESC', limit=SERVED_SAMPLE)
        open_points = self.env['liwan.queue.point'].search_count([
            ('queue_ids', 'in', queue.ids), ('operator_id', '!=', False),
        ])
        if not served or not open_points:
            return None
        average = sum((step.left_at - step.started_at).total_seconds() for step in served) / len(served)
        return round(average * ahead / open_points / 60)

    @api.model
    def _liwan_slip(self, ticket):
        """What is printed for TICKET, or shown to its holder."""
        company, step = ticket.company_id, ticket.step_ids[-1:]
        settings = self.env['liwan.queue.settings']._liwan_for(company) or DEFAULTS
        ahead = self._liwan_waiting_ahead(step)
        return {
            'number': ticket.number,
            'branch_name': company.name,
            'queue_public_label': step.queue_id.public_label,
            'issued_at': ticket.create_date,
            'heading_ar': settings['ticket_heading_ar'] or company.name,
            'heading_en': settings['ticket_heading_en'] or company.name,
            'footer_ar': settings['ticket_footer_ar'] or None,
            'footer_en': settings['ticket_footer_en'] or None,
            'paper': settings['ticket_paper'],
            'output': settings['ticket_output'],
            'waiting_ahead': ahead,
            'estimated_wait_minutes': self._liwan_estimated_wait_minutes(step.queue_id, ahead),
        }

    @api.model
    def _liwan_day_start(self, company, day):
        """The first moment of the branch day DAY, as naive UTC."""
        return self.env['liwan.queue.service'].with_company(company)._liwan_branch_moment(day, 0)

    # What a device or a visitor sees. The caller passes a record the guest service opened, in its own environment.

    @api.model
    def _liwan_device_cursor(self, device):
        """The cursor of the answers to DEVICE.

        The branch name and the consumer's check-in are in the answers too, and no row of the queue tells their change.
        """
        company, queues = device.company_id, device.queue_ids
        check_in = self.env['liwan.queue.links']._liwan_kiosk_check_in(company)
        return self._liwan_cursor(company, queues=queues, extra=(queues.ids, device.kind, company.name, check_in))

    @api.model
    def _liwan_display_board(self, device):
        """The calls of today a display shows for the services of DEVICE, the newest first.

        A ticket still called comes before one that moved on, however old its call: a recall must reach the screen, and
        it does not change ``called_at``.
        """
        company = device.company_id
        Settings = self.env['liwan.queue.settings']
        day = Settings._liwan_today(company)
        # Within the steps the cursor covers, so a call is never shown or dropped behind an unchanged cursor.
        of_today = [
            *self._liwan_day_steps(company, device.queue_ids, day), ('called_at', '>=', self._liwan_day_start(company, day)),
        ]
        still_called, moved_on = (
            self.env['liwan.queue.ticket.step'].search(
                [*of_today, ('state', operator, 'called')], order='called_at DESC, id DESC', limit=CALLS_LIMIT,
            )
            for operator in ('=', '!=')
        )
        shown = (still_called + moved_on)[:CALLS_LIMIT]
        return {
            'branch_name': company.name,
            'announcement_language': Settings._liwan_value(company, 'announcement_language'),
            'shows_label': self._liwan_shows_label(company),
            'calls': shown.sorted(lambda step: (step.called_at, step.id), reverse=True),
        }

    @api.model
    def _liwan_kiosk_config(self, device):
        company = device.company_id
        return {
            'branch_name': company.name,
            'walk_in': self.env['liwan.queue.settings']._liwan_value(company, 'kiosk_walk_in') == 'allowed',
            'check_in': self.env['liwan.queue.links']._liwan_kiosk_check_in(company),
            'queues': self._liwan_public_services(device.queue_ids),
            'priorities': self._liwan_kiosk_priorities(company),
        }

    @api.model
    def _liwan_kiosk_priorities(self, company):
        """The priority categories a visitor may choose at a kiosk of COMPANY."""
        return self.env['liwan.queue.priority'].search([('company_id', '=', company.id), ('kiosk_selectable', '=', True)])

    @api.model
    def _liwan_entry_config(self, company):
        queues = self.env['liwan.queue.queue'].search([('company_id', '=', company.id)])
        return {'branch_name': company.name, 'queues': self._liwan_public_services(queues)}

    @api.model
    def _liwan_public_services(self, queues):
        """Each of QUEUES as a visitor sees it before taking a ticket; the wait is that of a ticket taken now."""
        now = fields.Datetime.now()
        waiting = dict(self.env['liwan.queue.ticket.step']._read_group(
            [('queue_id', 'in', queues.ids), ('state', '=', 'waiting')], ['queue_id'], ['__count'],
        ))
        return [{
            'queue': queue,
            'issuing_open': self.env['liwan.queue.hours']._liwan_issuing_open(queue, now),
            'waiting': waiting.get(queue, 0),
            'estimated_wait_minutes': self._liwan_estimated_wait_minutes(queue, waiting.get(queue, 0)),
        } for queue in queues]

    @api.model
    def _liwan_public_ticket(self, ticket):
        """What the holder of TICKET sees: its place in the line only while it waits."""
        company, step = ticket.company_id, ticket.step_ids[-1:]
        ahead = self._liwan_waiting_ahead(step) if step.state == 'waiting' else None
        return {
            'ticket': ticket,
            'step': step,
            'branch_name': company.name,
            'shows_label': self._liwan_shows_label(company),
            'waiting_ahead': ahead,
            'estimated_wait_minutes': None if ahead is None else self._liwan_estimated_wait_minutes(step.queue_id, ahead),
        }

    @api.model
    def _liwan_shows_label(self, company):
        """Whether the label of a ticket may leave the server on a public route."""
        return self.env['liwan.queue.settings']._liwan_value(company, 'display_identity') == 'label'
