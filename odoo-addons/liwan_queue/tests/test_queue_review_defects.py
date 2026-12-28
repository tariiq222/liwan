# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Defects the tester found by reading. Each test fails until the product is fixed."""
from odoo.exceptions import MissingError, ValidationError
from odoo.tests import tagged

from .device_case import LiwanQueueDeviceCase

# Files of the time zone database that name no zone of a place.
PSEUDO_ZONES = ('Factory', 'localtime', 'posixrules')


@tagged('post_install', '-at_install', 'liwan')
class TestQueueReviewDefects(LiwanQueueDeviceCase):

    def test_the_time_zone_setting_refuses_pseudo_zones(self):
        for zone in PSEUDO_ZONES:
            with self.subTest(zone=zone), self.assertRaises(ValidationError), self.cr.savepoint():
                self.env['liwan.queue.settings'].create({'timezone': zone})
        self.sign_in(self.manager)
        for zone in PSEUDO_ZONES:
            with self.subTest(zone=zone):
                # Each zone is a first save: an accepted one must not leave a row for the next.
                self.env['liwan.queue.settings'].search([]).unlink()
                refused = self.send('PATCH', 'settings', {'revision': 0, 'timezone': zone}, status=422)
                self.assertEqual(refused['field'], 'timezone')

    def test_an_archived_branch_is_closed_to_devices_and_visitors(self):
        branch = self.env['res.company'].create({'name': 'Queue closed branch', 'parent_id': self.env.company.id})
        device, token = self.paired(queues=self.env['liwan.queue.queue'], company=branch)
        settings = self.env['liwan.queue.settings'].create({'company_id': branch.id, 'mobile_issuing': True})
        queue = self.env['liwan.queue.queue'].create({
            'company_id': branch.id, 'name_ar': 'ج', 'name_en': 'C', 'public_label': 'ج', 'prefix': 'C',
        })
        ticket = self.env['liwan.queue.service'].with_company(branch)._liwan_issue(queue, source='mobile')
        branch.active = False
        for name, operation in (
            ('device', lambda: self.guest._liwan_device(device.id, token, 'kiosk')),
            ('entry', lambda: self.guest._liwan_branch(branch.id, settings.public_token)),
            ('ticket', lambda: self.guest._liwan_ticket(ticket.id, ticket.access_token)),
        ):
            with self.subTest(name), self.assertRaises(MissingError):
                operation()
