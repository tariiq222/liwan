# Part of Odoo. See LICENSE file for full copyright and licensing details.
import json
import time
from unittest.mock import patch

from odoo import Command
from odoo.http import root
from odoo.tests import new_test_user, tagged

from odoo.addons.bus.tests.common import WebsocketCase
from odoo.addons.bus.websocket import CloseCode
from odoo.addons.liwan_api.session_company import (
    SOCKET_COMPANY_CONTEXT,
    WORKING_COMPANY_KEY,
)
from odoo.addons.liwan_api.tests.common import LiwanApiCase, set_probe_feature
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT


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

    def _open_peer_socket(self, company=None):
        self.env.cr.precommit.run()
        session = self.authenticate('bus_peer', 'bus_peer_pass_123')
        if company:
            response = self.api('POST', '/api/v1/me/company', {'company_id': company.id})
            self.assertEqual(response.status_code, 200, response.text)
        socket = self.websocket_connect(cookie=f'session_id={session.sid};')
        self.subscribe(socket, [], self.env['bus.bus']._bus_last_id())
        return socket

    def _remove_peer_as_employee(self, conversation, company=None):
        """Remove ``self.peer`` from ``conversation`` over HTTP as the employee.

        ``HttpCase.authenticate`` deletes the session it replaces and rebinds both ``session``
        and ``opener``, which would take the peer's session away from its open socket. The
        employee works in a session and opener of its own, patched in for the request only: the
        peer's are restored afterwards, also when the request fails, and both sessions are
        deleted when the test ends.
        """
        self.addCleanup(root.session_store.delete, self.session)
        with patch.object(self, 'session', None), patch.object(self, 'opener', None):
            employee = self.authenticate('api_emp', 'api_emp_pass_123')
            self.addCleanup(root.session_store.delete, employee)
            if company:
                switched = self.api('POST', '/api/v1/me/company', {'company_id': company.id})
                self.assertEqual(switched.status_code, 200, switched.text)
            return self.api(
                'DELETE', f'/api/v1/chat/conversations/{conversation.id}/members/{self.peer.id}',
            )

    def _assert_delivery_after_revocation(self, socket, removed, retained):
        bus = self.env['bus.bus']
        bus._sendone(removed, 'membership_probe', {'kind': 'revoked'})
        bus._sendone((removed, 'internal_users'), 'membership_probe', {'kind': 'revoked_internal'})
        bus._sendone(retained, 'membership_probe', {'kind': 'retained'})
        bus._sendone((retained, 'internal_users'), 'membership_probe', {'kind': 'retained_internal'})
        bus._sendone(self.peer.partner_id, 'membership_probe', {'kind': 'personal'})
        self.trigger_notification_dispatching([removed, retained, self.peer.partner_id])
        delivered = self._receive_probes(socket)
        self.assertEqual(delivered, ['retained', 'retained_internal', 'personal'])

    def _receive_probes(self, socket):
        delivered = []
        deadline = time.monotonic() + 5
        for _frame in range(20):
            remaining = deadline - time.monotonic()
            self.assertGreater(remaining, 0, 'personal delivery marker did not arrive within five seconds')
            socket.settimeout(remaining)
            raw = socket.recv()
            self.assertTrue(raw, 'socket closed before the personal delivery marker')
            delivered.extend(
                item['message']['payload']['kind'] for item in json.loads(raw)
                if item['message']['type'] == 'membership_probe'
            )
            if 'personal' in delivered:
                return delivered
        message = 'personal delivery marker did not arrive within twenty frames'
        raise self.failureException(message)

    def _company_groups(self):
        company = self.env['res.company'].create({'name': 'Chat bus branch B'})
        for user in self.employee | self.peer | self.third:
            user.company_ids = [Command.link(company.id)]
            for grant_company in self.env.company | company:
                self.env['liwan.access.assignment'].create({
                    'user_id': user.id, 'role_id': self.env.ref('liwan_core.role_employee').id,
                    'company_id': grant_company.id,
                })
        home = self._group('Home A')
        selected = self.env['discuss.channel'].with_user(self.employee).with_context(
            allowed_company_ids=[company.id], liwan_pinned_company_ids=[company.id],
        ).create({
            'name': 'Selected B', 'channel_type': 'group', 'company_id': company.id,
            'channel_member_ids': [
                Command.create({'partner_id': user.partner_id.id})
                for user in self.employee | self.peer | self.third
            ],
        })
        return company, home, selected

    def test_switched_company_socket_receives_selected_company_only(self):
        company, home, selected = self._company_groups()
        socket = self._open_peer_socket(company)
        bus = self.env['bus.bus']
        bus._sendone(home, 'membership_probe', {'kind': 'wrong_home'})
        bus._sendone(selected, 'membership_probe', {'kind': 'selected'})
        bus._sendone((selected, 'internal_users'), 'membership_probe', {'kind': 'selected_internal'})
        bus._sendone(self.peer.partner_id, 'membership_probe', {'kind': 'personal'})
        self.trigger_notification_dispatching([home, selected, self.peer.partner_id])
        self.assertEqual(self._receive_probes(socket), ['selected', 'selected_internal', 'personal'])

    def test_selected_company_without_projection_does_not_receive_home_company(self):
        company, home, selected = self._company_groups()
        first = self._open_peer_socket(company)
        first.close()
        stored = root.session_store.get(self.session.sid)
        self.assertEqual(stored[WORKING_COMPANY_KEY], company.id)
        context = dict(stored.context)
        context.pop(SOCKET_COMPANY_CONTEXT)
        stored.context = context
        root.session_store.save(stored)
        socket = self.websocket_connect(cookie=f'session_id={stored.sid};')
        # The client cannot opt back into A while the canonical session selects B.
        self.subscribe(socket, [f'discuss.channel_{home.id}'], self.env['bus.bus']._bus_last_id())
        bus = self.env['bus.bus']
        bus._sendone(home, 'membership_probe', {'kind': 'wrong_home'})
        bus._sendone(selected, 'membership_probe', {'kind': 'selected'})
        bus._sendone(self.peer.partner_id, 'membership_probe', {'kind': 'personal'})
        self.trigger_notification_dispatching([home, selected, self.peer.partner_id])
        self.assertEqual(self._receive_probes(socket), ['personal'])

    def test_removed_company_membership_blocks_branch_and_reconnects_at_home(self):
        company, home, selected = self._company_groups()
        socket = self._open_peer_socket(company)
        self.env['liwan.access.assignment'].search([
            ('user_id', '=', self.peer.id), ('company_id', '=', company.id),
        ]).unlink()
        self.peer.company_ids = [Command.unlink(company.id)]
        bus = self.env['bus.bus']
        bus._sendone(selected, 'membership_probe', {'kind': 'revoked_company'})
        bus._sendone(self.peer.partner_id, 'membership_probe', {'kind': 'personal'})
        self.trigger_notification_dispatching([selected, self.peer.partner_id])
        self.assertEqual(self._receive_probes(socket), ['personal'])
        self.assertEqual(self.api('GET', '/api/v1/me').json()['company']['id'], self.env.company.id)
        socket.close()
        socket = self.websocket_connect(cookie=f'session_id={self.session.sid};')
        self.subscribe(socket, [], bus._bus_last_id())
        bus._sendone(home, 'membership_probe', {'kind': 'home'})
        bus._sendone(selected, 'membership_probe', {'kind': 'revoked_company'})
        bus._sendone(self.peer.partner_id, 'membership_probe', {'kind': 'personal'})
        self.trigger_notification_dispatching([home, selected, self.peer.partner_id])
        self.assertEqual(self._receive_probes(socket), ['home', 'personal'])

    def test_switched_company_removal_preserves_another_branch_group(self):
        company, _home, removed = self._company_groups()
        retained = self.env['discuss.channel'].with_user(self.employee).with_context(
            allowed_company_ids=[company.id], liwan_pinned_company_ids=[company.id],
        ).create({
            'name': 'Retained B', 'channel_type': 'group', 'company_id': company.id,
            'channel_member_ids': [
                Command.create({'partner_id': user.partner_id.id})
                for user in self.employee | self.peer | self.third
            ],
        })
        socket = self._open_peer_socket(company)
        response = self._remove_peer_as_employee(removed, company)
        self.assertEqual(response.status_code, 200, response.text)
        self._assert_delivery_after_revocation(socket, removed, retained)

    def test_switched_company_socket_honors_platform_suspension(self):
        company, _home, selected = self._company_groups()
        socket = self._open_peer_socket(company)
        self.env['bus.bus']._sendone(self.peer.partner_id, 'membership_probe', {'kind': 'personal'})
        self.trigger_notification_dispatching([self.peer.partner_id])
        self.assertEqual(self._receive_probes(socket), ['personal'])
        self.env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True}).write({
            'status': 'suspended',
        })
        self.env.flush_all()
        self.env['bus.bus']._sendone(selected, 'membership_probe', {'kind': 'forbidden'})
        self.env['bus.bus']._sendone(self.peer.partner_id, 'membership_probe', {'kind': 'personal'})
        self.trigger_notification_dispatching([selected, self.peer.partner_id])
        opcode, payload = socket.recv_data()
        self.assertEqual(opcode, 8, payload)
        self.assertEqual(int.from_bytes(payload[:2], 'big'), CloseCode.SESSION_EXPIRED)

    def test_removed_member_open_socket_keeps_only_authorized_subscriptions(self):
        removed, retained = self._group('Removed'), self._group('Retained')
        socket = self._open_peer_socket()
        response = self._remove_peer_as_employee(removed)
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

    def test_poll_query_cost_stays_batched_across_many_group_targets(self):
        groups = [self._group(f'Poll cost {index}') for index in range(10)]
        self.env.cr.precommit.run()
        bus = self.env['bus.bus'].with_user(self.peer)
        last = self.env['bus.bus']._bus_last_id()
        measurements = []
        for channels in (groups[:1], groups):
            self.env.invalidate_all()
            bus.env['liwan.access.service']._liwan_clear_branch_cache()
            before = self.env.cr.sql_log_count
            started = time.perf_counter()
            bus._poll(channels, last)
            measurements.append((self.env.cr.sql_log_count - before, time.perf_counter() - started))
        self._logger.info('Chat poll measured 1 vs 10 group targets: %s (queries, seconds)', measurements)
        self.assertLessEqual(measurements[1][0], measurements[0][0] + 2)
