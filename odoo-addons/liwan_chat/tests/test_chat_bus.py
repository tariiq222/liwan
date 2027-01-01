# Part of Odoo. See LICENSE file for full copyright and licensing details.
import json

from odoo import Command
from odoo.http import root
from odoo.tests import new_test_user, tagged

from odoo.addons.bus.tests.common import WebsocketCase
from odoo.addons.liwan_api.tests.common import LiwanApiCase, set_probe_feature


@tagged('post_install', '-at_install', 'liwan')
class TestChatBusMembership(WebsocketCase, LiwanApiCase):
    """Already-open sockets enforce membership without a client resubscribe."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.peer = new_test_user(
            cls.env, login='bus_peer', password='bus_peer_pass_123',
            groups='liwan_core.group_employee',
        )
        cls.third = new_test_user(cls.env, login='bus_third', groups='liwan_core.group_employee')

    def _group(self, name):
        return self.env['discuss.channel'].with_user(self.employee)._create_group(
            (self.employee | self.peer | self.third).partner_id.ids, name=name,
        )

    def _open_peer_socket(self):
        self.env.cr.precommit.run()
        session = self.authenticate('bus_peer', 'bus_peer_pass_123')
        socket = self.websocket_connect(cookie=f'session_id={session.sid};')
        self.subscribe(socket, [], self.env['bus.bus']._bus_last_id())
        return socket

    def _assert_delivery_after_revocation(self, socket, removed, retained):
        bus = self.env['bus.bus']
        bus._sendone(removed, 'membership_probe', {'kind': 'revoked'})
        bus._sendone((removed, 'internal_users'), 'membership_probe', {'kind': 'revoked_internal'})
        bus._sendone(retained, 'membership_probe', {'kind': 'retained'})
        bus._sendone((retained, 'internal_users'), 'membership_probe', {'kind': 'retained_internal'})
        bus._sendone(self.peer.partner_id, 'membership_probe', {'kind': 'personal'})
        self.trigger_notification_dispatching([removed, retained, self.peer.partner_id])
        delivered = []
        while 'personal' not in delivered:
            notifications = json.loads(socket.recv())
            delivered.extend(
                item['message']['payload']['kind'] for item in notifications
                if item['message']['type'] == 'membership_probe'
            )
        self.assertEqual(delivered, ['retained', 'retained_internal', 'personal'])

    def test_removed_member_open_socket_keeps_only_authorized_subscriptions(self):
        removed, retained = self._group('Removed'), self._group('Retained')
        socket = self._open_peer_socket()
        # HttpCase.authenticate deletes its previous session; keep the peer's socket alive.
        self.addCleanup(root.session_store.delete, self.session)
        self.session = None
        self.authenticate('api_emp', 'api_emp_pass_123')
        response = self.api('DELETE', f'/api/v1/chat/conversations/{removed.id}/members/{self.peer.id}')
        self.assertEqual(response.status_code, 200, response.text)
        self._assert_delivery_after_revocation(socket, removed, retained)

    def test_leaving_member_open_socket_keeps_only_authorized_subscriptions(self):
        removed, retained = self._group('Left'), self._group('Retained')
        socket = self._open_peer_socket()
        response = self.api('POST', f'/api/v1/chat/conversations/{removed.id}/leave', {})
        self.assertEqual(response.status_code, 200, response.text)
        self._assert_delivery_after_revocation(socket, removed, retained)

    def test_poll_rechecks_membership_for_native_and_qualified_channel_formats(self):
        removed, retained = self._group('Removed'), self._group('Retained')
        removed.with_user(self.peer)._action_unfollow(partner=self.peer.partner_id)
        bus = self.env['bus.bus']
        last = bus._bus_last_id()
        bus._sendone(removed, 'membership_probe', {'kind': 'revoked'})
        bus._sendone((removed, 'internal_users'), 'membership_probe', {'kind': 'revoked_internal'})
        bus._sendone(retained, 'membership_probe', {'kind': 'retained'})
        bus._sendone((retained, 'internal_users'), 'membership_probe', {'kind': 'retained_internal'})
        bus._sendone('unrelated_private_token', 'membership_probe', {'kind': 'unrelated'})
        self.env.cr.precommit.run()
        database = self.env.cr.dbname
        formats = (
            [removed, (removed, 'internal_users'), retained, (retained, 'internal_users')],
            [(database, 'discuss.channel', removed.id), (database, 'discuss.channel', removed.id, 'internal_users'),
             (database, 'discuss.channel', retained.id), (database, 'discuss.channel', retained.id, 'internal_users')],
            [[database, 'discuss.channel', removed.id], [database, 'discuss.channel', removed.id, 'internal_users'],
             [database, 'discuss.channel', retained.id], [database, 'discuss.channel', retained.id, 'internal_users']],
        )
        for channels in formats:
            with self.subTest(channels=channels):
                notifications = bus.with_user(self.peer)._poll([*channels, 'unrelated_private_token'], last)
                probes = [item for item in notifications if item['message']['type'] == 'membership_probe']
                self.assertEqual(
                    [item['message']['payload']['kind'] for item in probes],
                    ['retained', 'retained_internal', 'unrelated'],
                )
                self.assertEqual(bus.with_user(self.peer)._poll(
                    [*channels, 'unrelated_private_token'], last, [item['id'] for item in notifications],
                ), [])

    def test_poll_does_not_deliver_foreign_company_or_nonmember_channels(self):
        company = self.env['res.company'].create({'name': 'Foreign bus company'})
        foreign = self.env['discuss.channel'].create({
            'name': 'Foreign group', 'channel_type': 'group', 'company_id': company.id,
            'channel_member_ids': [Command.create({'partner_id': self.peer.partner_id.id})],
        })
        private = self.env['discuss.channel'].with_user(self.employee)._create_group(
            (self.employee | self.third).partner_id.ids, name='Nonmember group',
        )
        bus = self.env['bus.bus']
        last = bus._bus_last_id()
        bus._sendone(foreign, 'membership_probe', {'kind': 'foreign'})
        bus._sendone(private, 'membership_probe', {'kind': 'nonmember'})
        bus._sendone(self.peer.partner_id, 'membership_probe', {'kind': 'personal'})
        self.env.cr.precommit.run()
        delivered = bus.with_user(self.peer)._poll([foreign, private, self.peer.partner_id], last)
        self.assertEqual(
            [item['message']['payload']['kind'] for item in delivered if item['message']['type'] == 'membership_probe'],
            ['personal'],
        )

    def test_disabled_chat_keeps_non_chat_subscriptions(self):
        channel = self._group('Disabled chat')
        set_probe_feature(self, 'chat.enabled', False)
        bus = self.env['bus.bus']
        last = bus._bus_last_id()
        bus._sendone(channel, 'membership_probe', {'kind': 'disabled'})
        bus._sendone(self.peer.partner_id, 'membership_probe', {'kind': 'personal'})
        self.env.cr.precommit.run()
        delivered = bus.with_user(self.peer)._poll([channel, self.peer.partner_id], last)
        self.assertEqual(
            [item['message']['payload']['kind'] for item in delivered if item['message']['type'] == 'membership_probe'],
            ['personal'],
        )

    def test_chat_ineligible_member_keeps_non_chat_subscriptions(self):
        user = new_test_user(self.env, login='bus_ineligible', groups='base.group_user')
        channel = self.env['discuss.channel'].with_user(self.employee)._create_group(
            (self.employee | self.third | user).partner_id.ids, name='Ineligible member',
        )
        bus = self.env['bus.bus']
        last = bus._bus_last_id()
        bus._sendone(channel, 'membership_probe', {'kind': 'ineligible'})
        bus._sendone(user.partner_id, 'membership_probe', {'kind': 'personal'})
        self.env.cr.precommit.run()
        delivered = bus.with_user(user)._poll([channel, user.partner_id], last)
        self.assertEqual(
            [item['message']['payload']['kind'] for item in delivered if item['message']['type'] == 'membership_probe'],
            ['personal'],
        )
