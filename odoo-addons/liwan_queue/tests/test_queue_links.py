# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import tagged

from .common import LiwanQueueCase
from .fake_consumer import FakeConsumer
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

KIND = 'test.kind'


@tagged('post_install', '-at_install', 'liwan')
class TestQueueLinks(LiwanQueueCase):

    def setUp(self):
        super().setUp()
        self.service = self.env['liwan.queue.service']
        self.consumer = FakeConsumer(self, KIND)

    def _ensure(self, *links, queue=None, **kwargs):
        return self.service._liwan_ensure_ticket(queue or self.queue_a, list(links), 'booked', **kwargs)

    def _links_of(self, ticket):
        return [(link.kind, link.ref) for link in ticket.link_ids]

    def test_ensure_ticket_returns_the_open_ticket_of_any_link(self):
        first = self._ensure((KIND, '7'), display_label='N. A.')
        self.assertEqual((first.source, first.priority_class, first.display_label), ('consumer', 'booked', 'N. A.'))
        again = self._ensure((KIND, '7'), queue=self.queue_b)
        self.assertEqual(again, first)
        self.assertEqual(len(first.step_ids), 1)
        self.assertEqual(self._links_of(first), [(KIND, '7')])
        self.assertEqual(self.service._liwan_ticket_for((KIND, '7')), first)
        self.assertFalse(self.service._liwan_ticket_for((KIND, '8')))

    def test_an_integer_ref_is_the_same_link_as_its_text(self):
        ticket = self._ensure((KIND, 7))
        self.assertEqual(self._links_of(ticket), [(KIND, '7')])
        self.assertEqual(self._ensure((KIND, 7), (KIND, '7')), ticket)
        self.assertEqual(self._links_of(ticket), [(KIND, '7')])
        self.assertEqual(self.service._liwan_ticket_for((KIND, 7)), ticket)

    def test_an_empty_ref_is_a_programming_error(self):
        ticket = self._ensure((KIND, '7'))
        for ref in (False, None, ''):
            for operation in (
                lambda ref=ref: self._ensure((KIND, ref)),
                lambda ref=ref: self._ensure((KIND, '7'), (KIND, ref)),
                lambda ref=ref: self.issue(links=[(KIND, ref)]),
                lambda ref=ref: self.service._liwan_ticket_for((KIND, ref)),
            ):
                with self.subTest(ref=ref), self.assertRaises(ValueError):
                    operation()
        self.assertEqual(self._links_of(ticket), [(KIND, '7')])
        self.assertEqual(self.env['liwan.queue.ticket.link'].search([('kind', '=', KIND)]), ticket.link_ids)

    def test_a_link_is_looked_up_in_the_current_company(self):
        ticket = self._ensure((KIND, '7'))
        elsewhere = self.service.with_company(self.other_company)
        self.assertFalse(elsewhere._liwan_ticket_for((KIND, '7')))
        self.assertEqual(self.service._liwan_ticket_for((KIND, '7')), ticket)

    def test_ensure_ticket_adds_the_links_the_ticket_lacks(self):
        other = FakeConsumer(self, 'test.other')
        ticket = self._ensure((KIND, '7'))
        self.assertEqual(self._ensure((other.kind, '1'), (KIND, '7'), (other.kind, '1')), ticket)
        self.assertEqual(self._links_of(ticket), [(KIND, '7'), (other.kind, '1')])
        self.assertEqual(self.service._liwan_ticket_for((other.kind, '1')), ticket)
        self.assertEqual([event for _step, event in self.consumer.events], ['issued'])

    def test_links_of_two_open_tickets_are_409_link_conflict(self):
        first, second = self._ensure((KIND, '7')), self._ensure((KIND, '8'))
        with self.assertRaises(LiwanAccessRule) as caught:
            self._ensure((KIND, '7'), (KIND, '8'), (KIND, '9'))
        self.assertEqual((caught.exception.code, caught.exception.status), ('link_conflict', 409))
        self.assertEqual(caught.exception.details, {'ticket_ids': sorted((first | second).ids)})
        self.assertEqual((self._links_of(first), self._links_of(second)), ([(KIND, '7')], [(KIND, '8')]))
        self.assertFalse(self.service._liwan_ticket_for((KIND, '9')))

    def test_ensure_ticket_refuses_an_unregistered_kind(self):
        with self.assertRaises(ValueError):
            self._ensure(('test.unknown', '1'))
        ticket = self._ensure((KIND, '7'))
        with self.assertRaises(ValueError):
            self._ensure((KIND, '7'), ('test.unknown', '1'))
        self.assertEqual(self._links_of(ticket), [(KIND, '7')])
        # A consumer switched off registers nothing new, and the links it already gave stay.
        self.consumer.enabled = False
        with self.assertRaises(ValueError):
            self._ensure((KIND, '8'))
        self.assertEqual(self._ensure((KIND, '7')), ticket)

    def test_a_closed_ticket_frees_its_link(self):
        closed = self._ensure((KIND, '7'))
        with self.service._liwan_writing():
            closed.write({'state': 'closed'})
        self.assertFalse(self.service._liwan_ticket_for((KIND, '7')))
        reopened = self._ensure((KIND, '7'))
        self.assertNotEqual(reopened, closed)
        self.assertEqual((closed.link_ids.ticket_state, reopened.link_ids.ticket_state), ('closed', 'open'))

    def test_issued_event_reaches_the_links_hook(self):
        ticket = self.issue(issuer='device-5', request_key='attempt-0123456789')
        self.issue(issuer='device-5', request_key='attempt-0123456789')
        self.assertEqual(self.consumer.events, [(ticket.step_ids.id, 'issued')])

    def test_an_unknown_event_is_a_programming_error(self):
        with self.assertRaises(ValueError):
            self.service._liwan_emit(self.issue().step_ids, 'started')

    def test_hooks_answer_nothing_without_a_consumer(self):
        ticket = self._ensure((KIND, '7'))
        self.consumer.promised[ticket.id] = ticket.step_ids.queued_at
        self.consumer.owns = True
        self.consumer.enabled = False
        Links = self.env['liwan.queue.links']
        self.assertEqual(Links._liwan_link_kinds(), frozenset())
        self.assertEqual(Links._liwan_promised_times(ticket), {})
        self.assertIsNone(Links._liwan_service_owner(ticket.step_ids))
        self.assertEqual(Links._liwan_dump_link(ticket.link_ids), {'kind': KIND})
        self.assertFalse(Links._liwan_kiosk_check_in(self.env.company))

    def test_stacked_consumers_each_answer_for_their_own_kind(self):
        other = FakeConsumer(self, 'test.other', owns=True)
        ticket, others = self._ensure((KIND, '7')), self._ensure((other.kind, '1'))
        self.consumer.promised[ticket.id] = other.promised[others.id] = ticket.step_ids.queued_at
        Links = self.env['liwan.queue.links']
        self.assertEqual(Links._liwan_link_kinds(), {KIND, other.kind})
        self.assertEqual(set(Links._liwan_promised_times(ticket | others)), {ticket.id, others.id})
        self.assertIsNone(Links._liwan_service_owner(ticket.step_ids))
        self.assertEqual(Links._liwan_service_owner(others.step_ids), other.kind)
        self.assertEqual(Links._liwan_dump_link(ticket.link_ids), {'kind': KIND, 'ref': '7'})
        self.assertEqual(Links._liwan_dump_link(others.link_ids), {'kind': other.kind, 'ref': '1'})
        self.assertEqual(self.consumer.events, other.events)
