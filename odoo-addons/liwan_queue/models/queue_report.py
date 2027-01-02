# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

OUTCOMES = ('served', 'no_show', 'cancelled', 'transferred')


class LiwanQueueReport(models.AbstractModel):
    """What happened to the tickets of a range of branch days, computed on every read from the steps.

    It writes nothing. The rows hold records; the serializers give them their wire shape.
    """

    _name = 'liwan.queue.report'
    _description = 'LiwanOS queue report'
    _liwan_scope = 'global'

    @api.model
    def _liwan_report(self, company, first_day, last_day):
        """The tickets of COMPANY from the branch day FIRST_DAY to LAST_DAY, by service, service point and agent.

        A step with no service point (or no agent) has no row under that heading.
        """
        Step = self.env['liwan.queue.ticket.step']
        domain = [
            ('ticket_id.company_id', '=', company.id),
            ('ticket_id.day', '>=', first_day),
            ('ticket_id.day', '<=', last_day),
        ]
        # A ticket is issued into the service of its first step; a later step is a transfer or a return to the line.
        first_ids = {step_id for _ticket, step_id in Step._read_group(domain, ['ticket_id'], ['id:min'])}
        by_queue, by_point, by_agent = (
            [
                self._liwan_report_row(record, steps, first_ids if field == 'queue_id' else None)
                for record, steps in Step._read_group(domain, [field], ['id:recordset'])
                if record
            ]
            for field in ('queue_id', 'point_id', 'called_by_id')
        )
        return {
            'first_day': first_day,
            'last_day': last_day,
            'by_queue': by_queue,
            'by_point': by_point,
            'by_agent': by_agent,
        }

    @api.model
    def _liwan_report_row(self, record, steps, first_ids):
        """The figures of STEPS; ``issued`` counts those in FIRST_IDS and is None without it.

        The wait ends at the call. The service time is the queue's own, so a step without ``started_at`` has none, nor
        has one the day end closed: its ``left_at`` is when that ran.
        """
        called = steps.filtered('called_at')
        timed = steps.filtered(lambda step: step.started_at and step.left_at and not step.auto_closed)
        return {
            'record': record,
            'steps': steps,
            'issued': None if first_ids is None else len(first_ids.intersection(steps.ids)),
            'called': len(called),
            **{outcome: len(steps.filtered(lambda step: step.outcome == outcome)) for outcome in OUTCOMES},
            'avg_wait_seconds': self._liwan_average_seconds([(step.entered_at, step.called_at) for step in called]),
            'avg_service_seconds': self._liwan_average_seconds([(step.started_at, step.left_at) for step in timed]),
        }

    @api.model
    def _liwan_average_seconds(self, spans):
        """The mean length of the ``(start, end)`` SPANS in whole seconds, or None without any."""
        if not spans:
            return None
        return round(sum((end - start).total_seconds() for start, end in spans) / len(spans))
