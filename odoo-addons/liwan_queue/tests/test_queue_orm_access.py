# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import AccessError
from odoo.fields import Command
from odoo.tests import new_test_user, tagged

from .common import LiwanQueueCase
from .fake_consumer import FakeConsumer

CONFIG_MODELS = (
    'liwan.queue.settings', 'liwan.queue.queue', 'liwan.queue.point', 'liwan.queue.priority', 'liwan.queue.hours',
)
TICKET_MODELS = ('liwan.queue.ticket', 'liwan.queue.ticket.step', 'liwan.queue.ticket.link')
KIND = 'test.kind'


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestQueueOrmAccess(LiwanQueueCase):

    def setUp(self):
        super().setUp()
        self.settings = self.env['liwan.queue.settings'].create({})
        self.priority = self.env['liwan.queue.priority'].create({'name_ar': 'كبار السن', 'name_en': 'Elderly'})
        self.hours = self.env['liwan.queue.hours'].create({'weekday': 0, 'from_minute': 0, 'to_minute': 1440})
        self.records = (self.settings, self.queue_a, self.point_1, self.priority, self.hours)

    def test_agent_reads_config_and_cannot_write_it(self):
        for record in self.records:
            as_agent = record.with_user(self.agent)
            self.assertIn(as_agent, as_agent.search([]), record._name)
        for record, values in (
            (self.settings, {'recall_limit': 2}),
            (self.queue_a, {'sequence': 1}),
            (self.priority, {'weight': 2}),
            (self.hours, {'to_minute': 60}),
        ):
            with self.assertRaises(AccessError), self.cr.savepoint():
                record.with_user(self.agent).write(values)
        with self.assertRaises(AccessError), self.cr.savepoint():
            self.hours.with_user(self.agent).unlink()
        # Opening a point is the agent's one write; creating one is not.
        self.point_1.with_user(self.agent).write({'operator_id': self.agent.id})
        with self.assertRaises(AccessError), self.cr.savepoint():
            self.env['liwan.queue.point'].with_user(self.agent).create({'label': '3'})

    def test_manager_writes_config_and_outsider_reads_nothing(self):
        self.settings.with_user(self.manager).write({'recall_limit': 2})
        self.queue_a.with_user(self.manager).write({'sequence': 1})
        self.point_1.with_user(self.manager).write({'label': '9'})
        self.priority.with_user(self.manager).write({'weight': 2})
        self.env['liwan.queue.queue'].with_user(self.manager).create({
            'name_ar': 'خدمة', 'name_en': 'Service', 'public_label': 'خدمة', 'prefix': 'C',
        })
        self.hours.with_user(self.manager).unlink()
        for record in (self.settings, self.queue_a, self.point_1, self.priority):
            with self.assertRaises(AccessError), self.cr.savepoint():
                record.with_user(self.manager).unlink()
        for model in CONFIG_MODELS:
            with self.assertRaises(AccessError, msg=model), self.cr.savepoint():
                self.env[model].with_user(self.outsider).search([])

    def test_config_of_another_company_is_invisible(self):
        foreign = {'company_id': self.other_company.id}
        others = (
            self.env['liwan.queue.settings'].create(foreign),
            self.other_queue,
            self.env['liwan.queue.point'].create({**foreign, 'label': '1'}),
            self.env['liwan.queue.priority'].create({**foreign, 'name_ar': 'أ', 'name_en': 'A'}),
            self.env['liwan.queue.hours'].create({**foreign, 'weekday': 0, 'from_minute': 0, 'to_minute': 60}),
        )
        for other in others:
            as_manager = other.with_user(self.manager)
            self.assertNotIn(as_manager, as_manager.search([]), other._name)
            with self.assertRaises(AccessError, msg=other._name), self.cr.savepoint():
                as_manager.read(['company_id'])

    def _capability_user(self, capability):
        """A user of a custom role that holds CAPABILITY alone."""
        return new_test_user(
            self.env, login=f'only_{capability}', groups=f'liwan_core.group_employee,liwan_queue.group_cap_queue_{capability}',
        )

    def _ticket_records(self, company, queue):
        """A linked ticket of COMPANY for QUEUE as ``{model: record}``, its counter included."""
        FakeConsumer(self, KIND)
        ticket_id = self.env['liwan.queue.service'].with_company(company)._liwan_ensure_ticket(
            queue, [(KIND, str(queue.id))], 'booked',
        ).id
        ticket = self.env['liwan.queue.ticket'].browse(ticket_id)
        counter = self.env['liwan.queue.counter'].search([('queue_id', '=', queue.id)])
        return {record._name: record for record in (ticket, ticket.step_ids, ticket.link_ids, counter)}

    def test_each_capability_reads_the_tickets_of_its_company(self):
        records = self._ticket_records(self.env.company, self.queue_a)
        # settings.manage alone reads them too: refusing to archive a service with open tickets needs it.
        for capability in ('board_read', 'reports_read', 'settings_manage'):
            user = self._capability_user(capability)
            for model in TICKET_MODELS:
                self.assertEqual(self.env[model].with_user(user).search([]), records[model], f'{capability} {model}')
        for model in TICKET_MODELS:
            with self.assertRaises(AccessError, msg=model):
                self.env[model].with_user(self.outsider).search([])

    def test_only_issue_and_call_change_tickets_inside_the_service(self):
        ticket = self._ticket_records(self.env.company, self.queue_a)['liwan.queue.ticket']
        service = self.env['liwan.queue.service']
        for capability in ('board_read', 'reports_read', 'settings_manage'):
            own = ticket.with_user(self._capability_user(capability))
            for record, values in ((own, {'state': 'closed'}), (own.step_ids, {'sent_back': True}), (own.link_ids, {'ref': '0'})):
                with self.assertRaises(AccessError, msg=f'{capability} {record._name}'), service._liwan_writing():
                    record.write(values)
        for capability in ('tickets_issue', 'tickets_call'):
            own = ticket.with_user(self._capability_user(capability))
            with service._liwan_writing():
                own.step_ids.write({'sent_back': True})
            with self.assertRaises(AccessError, msg=capability), service._liwan_writing():
                own.unlink()

    def test_the_counter_is_read_by_settings_manage_alone_and_written_by_nobody(self):
        counter = self._ticket_records(self.env.company, self.queue_a)['liwan.queue.counter']
        with self.assertRaises(AccessError):
            counter.with_user(self.agent).read(['last'])
        as_manager = counter.with_user(self._capability_user('settings_manage'))
        self.assertEqual(as_manager.last, 1)
        with self.assertRaises(AccessError):
            as_manager.write({'last': 5})

    def test_tickets_of_another_company_are_invisible(self):
        for model, record in self._ticket_records(self.other_company, self.other_queue).items():
            self.assertEqual(len(record), 1, model)
            as_manager = record.with_user(self.manager)
            self.assertNotIn(as_manager, as_manager.search([]), model)
            with self.assertRaises(AccessError, msg=model):
                as_manager.read(['create_date'])

    def test_a_queue_role_in_one_company_opens_nothing_in_another(self):
        here = self._ticket_records(self.env.company, self.queue_a)
        there = self._ticket_records(self.other_company, self.other_queue)
        # The manager role is given in the main company only; the other company knows the user as an employee.
        self.manager.write({'company_ids': [Command.link(self.other_company.id)]})
        for model, record in there.items():
            Model = self.env[model].with_user(self.manager)
            self.assertEqual(Model.with_company(self.env.company).search([]), here[model], model)
            self.assertFalse(Model.with_company(self.other_company).search([]), model)
            with self.assertRaises(AccessError, msg=model):
                Model.with_company(self.other_company).browse(record.id).read(['create_date'])
        step = there['liwan.queue.ticket.step'].with_user(self.manager).with_company(self.other_company)
        with self.assertRaises(AccessError), self.env['liwan.queue.service']._liwan_writing():
            step.write({'sent_back': True})
