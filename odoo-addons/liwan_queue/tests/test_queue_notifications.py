# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.tests import new_test_user, tagged

from .common import LiwanQueueCase
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

KIND = 'queue.long_wait'
ISSUED, TOO_EARLY = '2026-01-05 07:00:00', '2026-01-05 07:05:00'
LATE, LATER = '2026-01-05 07:11:00', '2026-01-05 07:16:00'


@tagged('post_install', '-at_install', 'liwan')
class TestQueueNotifications(LiwanQueueCase):

    def setUp(self):
        super().setUp()
        self.env['liwan.queue.settings'].create({'timezone': 'Asia/Riyadh'})
        self.queue_a.long_wait_minutes = 10

    def _tick(self, moment):
        with self.at(moment):
            self.env['liwan.queue.service']._liwan_tick()

    def _messages(self):
        return self.env['mail.message'].search([('liwan_notification_kind', '=', KIND)])

    def _bell(self, user):
        items = self.env['liwan.notify.service'].with_user(user)._liwan_list(20)['items']
        return [item for item in items if item['kind'] == KIND]

    def test_long_wait_bells_each_manager_once_per_step(self):
        with self.at(ISSUED):
            self.issue(), self.issue()
        self._tick(TOO_EARLY)
        self.assertFalse(self._messages())
        self._tick(LATE)
        self._tick(LATER)
        managers = self.env['liwan.access.service']._liwan_users_with_capability(
            self.env.company, 'queue.settings.manage',
        )
        self.assertIn(self.manager, managers)
        self.assertNotIn(self.agent, managers)
        messages = self._messages()
        self.assertEqual(len(messages), 2 * len(managers))
        for user in managers:
            self.assertEqual(len(messages.filtered(lambda message: message.partner_ids == user.partner_id)), 2)

    def test_long_wait_never_bells_vendor_support(self):
        self.env['liwan.entitlement.service']._liwan_profile().with_context(
            **{OPERATOR_CONTEXT: True},
        ).write({'support_access_enabled': True})
        support = new_test_user(
            self.env, login='queue_support', groups='liwan_core.group_vendor_support',
            company_id=self.env.company.id, company_ids=[Command.set(self.env.company.ids)],
        )
        self.assertTrue(self.env['liwan.access.service']._liwan_has_capability(support, 'queue.settings.manage'))
        with self.at(ISSUED):
            self.issue()
        self._tick(LATE)
        recipients = self._messages().partner_ids
        self.assertIn(self.manager.partner_id, recipients)
        self.assertNotIn(support.partner_id, recipients)

    def test_long_wait_zero_sends_nothing(self):
        self.queue_a.long_wait_minutes = 0
        with self.at(ISSUED):
            self.issue()
        self._tick(LATER)
        self.assertFalse(self._messages())

    def test_bell_text_names_the_service_and_no_ticket(self):
        with self.at(ISSUED):
            ticket = self.issue()
        self._tick(LATE)
        [row] = self._bell(self.manager)
        self.assertIn(self.queue_a.name_en, row['title'])
        self.assertNotIn(ticket.number, row['title'])
        for message in self._messages():
            self.assertNotIn(ticket.number, f'{message.subject} {message.body}')

    def test_bell_text_is_in_the_recipients_language(self):
        self.env['res.lang']._activate_lang('ar_001')
        self.manager.lang = 'ar_001'
        with self.at(ISSUED):
            self.issue()
        self._tick(LATE)
        [message] = self._messages().filtered(lambda message: message.partner_ids == self.manager.partner_id)
        self.assertEqual(message.subject, f'طال انتظار أحد الزوار في خدمة {self.queue_a.name_ar}.')

    def test_bell_row_is_listed_only_for_a_settings_manager(self):
        with self.at(ISSUED):
            self.issue()
        self._tick(LATE)
        [row] = self._bell(self.manager)
        self.assertEqual(set(row), {'id', 'kind', 'queue_id', 'title', 'created_at', 'is_read', 'href'})
        self.assertEqual((row['queue_id'], row['is_read'], row['href']), (self.queue_a.id, False, '/queue/board'))
        # A row addressed to someone who does not manage the settings stays hidden.
        self.env['liwan.notify.service']._liwan_deliver(
            'liwan.queue.queue', self.queue_a.id, KIND, self.agent.partner_id, 'x',
        )
        self.assertFalse(self._bell(self.agent))
