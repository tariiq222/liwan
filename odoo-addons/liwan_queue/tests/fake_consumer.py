# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.modules.registry import Registry
from odoo.tests import get_db_name


class FakeConsumer:
    """A test-only consumer application: it extends the six hooks of ``liwan.queue.links`` for the length of CASE.

    Each hook wraps the implementation it finds, as a bridge's ``super()`` call does, so consumers can be stacked.
    With ``enabled`` false every hook answers as if this consumer were not installed. ``owns`` makes it the owner of
    the steps whose ticket carries a link of its kind. ``events`` holds the ``(step id, event)`` pairs it received and
    ``promised`` maps a ticket id to its appointment (naive UTC).
    """

    def __init__(self, case, kind, owns=False):
        self.kind = kind
        self.owns = owns
        self.enabled = True
        self.events = []
        self.promised = {}
        links = Registry(get_db_name())['liwan.queue.links']
        for hook, extend in (
            ('_liwan_link_kinds', self._link_kinds),
            ('_liwan_promised_times', self._promised_times),
            ('_liwan_service_owner', self._service_owner),
            ('_liwan_on_step_event', self._on_step_event),
            ('_liwan_dump_link', self._dump_link),
            ('_liwan_kiosk_check_in', self._kiosk_check_in),
        ):
            case.patch(links, hook, self._wrap(getattr(links, hook), extend))

    def _wrap(self, wrapped, extend):
        def hook(model, *args):
            answer = wrapped(model, *args)
            return extend(answer, *args) if self.enabled else answer
        return hook

    def _link_kinds(self, kinds):
        return kinds | {self.kind}

    def _promised_times(self, times, tickets):
        return {**times, **{ticket_id: self.promised[ticket_id] for ticket_id in tickets.ids if ticket_id in self.promised}}

    def _service_owner(self, owner, step):
        return self.kind if self.owns and self.kind in step.ticket_id.link_ids.mapped('kind') else owner

    def _on_step_event(self, _answer, step, event):
        self.events.append((step.id, event))

    def _dump_link(self, shape, link):
        return {**shape, 'ref': link.ref} if link.kind == self.kind else shape

    def _kiosk_check_in(self, _answer, _company):
        return True
