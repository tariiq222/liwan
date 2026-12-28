# Part of Odoo. See LICENSE file for full copyright and licensing details.
from collections import deque
from datetime import timedelta
from heapq import merge

from odoo import api, models


class LiwanQueueOrdering(models.AbstractModel):
    """The order in which waiting tickets are called, computed on every read from the steps.

    Special tickets always go first, the heaviest category before the others. The rest follow the ``call_order`` of
    their service; a new value of ``CALL_ORDERS`` is one more branch of ``_liwan_by_call_order``.
    """

    _name = 'liwan.queue.ordering'
    _description = 'LiwanOS queue ordering'
    _liwan_scope = 'global'

    @api.model
    def _liwan_ordered_waiting(self, queues, now, pick=None):
        """The ids of the steps waiting for QUEUES, the next one to call first.

        PICK, ``booked`` or ``walk_in``, narrows the ordinary tickets of the services called in ``separate`` lists.
        """
        waiting = self.env['liwan.queue.ticket.step'].search(
            [('queue_id', 'in', queues.ids), ('state', '=', 'waiting')], order='queued_at, id',
        )
        lists = []
        for queue, steps in waiting.grouped('queue_id').items():
            special = steps.filtered('ticket_id.priority_id')
            ordinary = self._liwan_by_call_order(queue, steps - special, now, pick)
            lists.append(special.sorted(self._liwan_rank) + ordinary)
        # The lists are not sorted by rank as a whole: merging compares only the first remaining step of each service.
        return [step.id for step in merge(*lists, key=self._liwan_rank)]

    @api.model
    def _liwan_rank(self, step):
        """Special first by weight (an ordinary ticket has none), then the oldest."""
        return -step.ticket_id.priority_id.weight, step.queued_at, step.id

    @api.model
    def _liwan_by_call_order(self, queue, steps, now, pick):
        """STEPS, the ordinary ones waiting for QUEUE from the oldest, in the order of that service."""
        booked = steps.filtered(lambda step: step.ticket_id.priority_class == 'booked')
        walk_in = steps - booked
        if queue.call_order == 'promised_time':
            in_window = self._liwan_in_window(queue, booked)
            return in_window + (steps - in_window)
        if queue.call_order == 'booked_first':
            return booked + walk_in
        if queue.call_order == 'ratio':
            return self._liwan_by_ratio(queue, booked, walk_in, now)
        if queue.call_order == 'separate' and pick:
            return booked if pick == 'booked' else walk_in
        return steps

    @api.model
    def _liwan_in_window(self, queue, booked):
        """The steps of BOOKED that arrived within the window of QUEUE around their appointment, by appointment."""
        promised = self.env['liwan.queue.links']._liwan_promised_times(booked.ticket_id)
        before, after = timedelta(minutes=queue.window_before_minutes), timedelta(minutes=queue.window_after_minutes)

        def in_window(step):
            time = promised.get(step.ticket_id.id)
            # A sent back ticket waits as an ordinary one: its appointment would call it again at once.
            return bool(time) and not step.sent_back and time - before <= step.entered_at <= time + after

        return booked.filtered(in_window).sorted(lambda step: (promised[step.ticket_id.id], step.queued_at, step.id))

    @api.model
    def _liwan_by_ratio(self, queue, booked, walk_in, now):
        """``booked_ratio`` booked steps for each walk-in one, going on from what QUEUE called today."""
        company = queue.company_id
        today = self.env['liwan.queue.settings']._liwan_today(company, now)
        called = dict(self.env['liwan.queue.ticket.step']._read_group(
            [
                ('queue_id', '=', queue.id), ('called_at', '!=', False), ('ticket_id.day', '=', today),
                # No step is older than its ticket's day; the bound lets the index on the entry time serve the count.
                ('entered_at', '>=', self.env['liwan.queue.board']._liwan_day_start(company, today)),
            ],
            ['ticket_id.priority_class'], ['__count'],
        ))
        booked_calls, walk_in_calls = called.get('booked', 0), called.get('walk_in', 0)
        booked_left, walk_in_left = deque(booked.ids), deque(walk_in.ids)
        ordered = []
        while booked_left and walk_in_left:
            if booked_calls >= queue.booked_ratio * (walk_in_calls + 1):
                ordered.append(walk_in_left.popleft())
                walk_in_calls += 1
            else:
                ordered.append(booked_left.popleft())
                booked_calls += 1
        return booked.browse([*ordered, *booked_left, *walk_in_left])
