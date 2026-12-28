# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo.exceptions import AccessError, MissingError
from odoo.tests import tagged

from .device_case import LiwanQueueDeviceCase


@tagged('post_install', '-at_install', 'liwan')
class TestQueueGuest(LiwanQueueDeviceCase):

    def _refused(self, operation, *args):
        with self.assertRaises(MissingError, msg=args):
            operation(*args)

    def test_the_public_user_reads_no_device_ticket_or_settings_itself(self):
        for model in ('liwan.queue.device', 'liwan.queue.ticket', 'liwan.queue.settings'):
            with self.assertRaises(AccessError, msg=model):
                self.guest.env[model].search([])

    def test_token_is_stored_only_as_a_hash(self):
        device, secret = self.bound()
        self.env.flush_all()
        token = self.guest._liwan_claim_token(device)
        self.env.flush_all()
        self.env.cr.execute('SELECT * FROM liwan_queue_device WHERE id = %s', [device.id])
        row = self.env.cr.dictfetchone()
        self.assertTrue(row['token_hash'])
        for column, value in row.items():
            self.assertNotIn(token, str(value), column)
            self.assertNotIn(secret, str(value), column)
        self.assertEqual((row['pairing_code'], row['pairing_secret_hash'], row['pairing_expires_at']), (None, None, None))

    def test_guest_device_is_pinned_to_its_company(self):
        branch = self.env['res.company'].create({'name': 'Queue branch', 'parent_id': self.env.company.id})
        for company, queues in ((self.env.company, self.queue_a), (branch, self.env['liwan.queue.queue'])):
            paired, token = self.paired(queues=queues, company=company)
            device = self.guest._liwan_device(paired.id, token, 'kiosk')
            self.assertEqual((device, device.env.company), (paired, company))
            self.assertEqual(device.env.company, device.company_id)
            self.assertTrue(device.env.su)
        self.assertFalse(self.guest.env.su)

    def test_deleted_device_wrong_token_and_wrong_kind_are_404(self):
        device, token = self.paired('display')
        other, other_token = self.paired('display')
        for args in (
            (device.id, token, 'kiosk'),
            (device.id, other_token, 'display'),
            (device.id, token[:-1], 'display'),
            (device.id, device.token_hash, 'display'),
            (device.id, '', 'display'),
            (device.id, None, 'display'),
            (device.id, False, 'display'),
            (device.id, '\ud800', 'display'),
            (str(device.id), token, 'display'),
            (0, token, 'display'),
            (2 ** 40, token, 'display'),
        ):
            self._refused(self.guest._liwan_device, *args)
        self.assertEqual(self.guest._liwan_device(device.id, token, 'display'), device)
        device_id = device.id
        device.unlink()
        self._refused(self.guest._liwan_device, device_id, token, 'display')
        self.assertEqual(self.guest._liwan_device(other.id, other_token, 'display'), other)

    def test_a_device_without_a_token_opens_with_nothing(self):
        device, secret = self.bound()
        for token in ('', None, False, secret):
            self._refused(self.guest._liwan_device, device.id, token, 'kiosk')

    def test_a_device_outside_the_tenant_root_is_404(self):
        device, token = self.paired(queues=self.other_queue, company=self.other_company)
        self._refused(self.guest._liwan_device, device.id, token, 'kiosk')
        self.assertFalse(self.guest._liwan_in_tenant(self.other_company))
        self.assertFalse(self.guest._liwan_in_tenant(self.env['res.company']))

    def test_guest_ticket_opens_with_its_own_token_alone(self):
        ticket, other = self.issue(), self.issue()
        opened = self.guest._liwan_ticket(ticket.id, ticket.access_token)
        self.assertEqual((opened, opened.env.company), (ticket, ticket.company_id))
        for token in (other.access_token, '', None, False):
            self._refused(self.guest._liwan_ticket, ticket.id, token)
        self._refused(self.guest._liwan_ticket, other.id + 1000, ticket.access_token)
        foreign = self.other_ticket()
        self._refused(self.guest._liwan_ticket, foreign.id, foreign.access_token)

    def test_guest_ticket_refuses_yesterdays_ticket(self):
        ticket = self.issue()
        with self.env['liwan.queue.service']._liwan_writing():
            ticket.write({'day': ticket.day - timedelta(days=1)})
        self._refused(self.guest._liwan_ticket, ticket.id, ticket.access_token)

    def test_guest_branch_needs_its_token_and_phone_issuing(self):
        Settings = self.env['liwan.queue.settings']
        settings = Settings.create({'mobile_issuing': True})
        company = settings.company_id
        opened = self.guest._liwan_branch(company.id, settings.public_token)
        self.assertEqual((opened, opened.env.company), (settings, company))
        foreign = Settings.create({'company_id': self.other_company.id, 'mobile_issuing': True})
        for args in (
            (company.id, foreign.public_token),
            (company.id, None),
            (self.other_company.id, foreign.public_token),
            (0, settings.public_token),
        ):
            self._refused(self.guest._liwan_branch, *args)
        settings.mobile_issuing = False
        self._refused(self.guest._liwan_branch, company.id, settings.public_token)

    def test_an_archived_branch_is_closed_to_devices_and_visitors(self):
        branch = self.env['res.company'].create({'name': 'Queue closed branch', 'parent_id': self.env.company.id})
        device, token = self.paired(queues=self.env['liwan.queue.queue'], company=branch)
        settings = self.env['liwan.queue.settings'].create({'company_id': branch.id, 'mobile_issuing': True})
        queue = self.env['liwan.queue.queue'].create({
            'company_id': branch.id, 'name_ar': 'ج', 'name_en': 'C', 'public_label': 'ج', 'prefix': 'C',
        })
        ticket = self.env['liwan.queue.service'].with_company(branch)._liwan_issue(queue, source='mobile')
        self.archive_branch(branch)
        for name, operation in (
            ('device', lambda: self.guest._liwan_device(device.id, token, 'kiosk')),
            ('entry', lambda: self.guest._liwan_branch(branch.id, settings.public_token)),
            ('ticket', lambda: self.guest._liwan_ticket(ticket.id, ticket.access_token)),
        ):
            with self.subTest(name), self.assertRaises(MissingError):
                operation()
