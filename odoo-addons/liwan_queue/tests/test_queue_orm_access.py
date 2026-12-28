# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import LiwanQueueCase

CONFIG_MODELS = (
    'liwan.queue.settings', 'liwan.queue.queue', 'liwan.queue.point', 'liwan.queue.priority', 'liwan.queue.hours',
)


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
