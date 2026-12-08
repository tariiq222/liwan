# Part of Odoo. See LICENSE file for full copyright and licensing details.
import json

from odoo.tests import new_test_user, tagged

from odoo.addons.bus.tests.common import WebsocketCase
from odoo.addons.bus.websocket import CloseCode
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT


@tagged('post_install', '-at_install', 'liwan')
class TestSuspendedTenantSocket(WebsocketCase):
    """A socket opened before a suspension does not survive it."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.record = cls.env.ref('liwan_platform.tenant_profile')
        cls.record._liwan_initialize_legacy_policy(
            cls.env['liwan.feature.registry']._liwan_installed_module_ids(),
        )
        cls.employee = new_test_user(
            cls.env, login='socket_emp', password='socket_emp_pass_123', groups='liwan_core.group_employee',
        )

    def _open_socket(self):
        session = self.authenticate('socket_emp', 'socket_emp_pass_123')
        socket = self.websocket_connect(cookie=f'session_id={session.sid};')
        self.subscribe(socket, [], self.env['bus.bus']._bus_last_id())
        return socket

    def _suspend(self):
        self.record.with_context(**{OPERATOR_CONTEXT: True}).write({'status': 'suspended'})
        self.env.flush_all()

    def test_the_next_notification_closes_the_socket_instead_of_reaching_it(self):
        socket = self._open_socket()
        self._suspend()
        self.env['bus.bus']._sendone(self.employee.partner_id, 'liwan_probe', {})
        self.trigger_notification_dispatching([self.employee.partner_id])
        self.assert_close_with_code(socket, CloseCode.SESSION_EXPIRED)

    def test_the_next_message_of_the_client_closes_the_socket(self):
        socket = self._open_socket()
        self._suspend()
        socket.send(json.dumps({'event_name': 'subscribe', 'data': {'channels': [], 'last': 0}}))
        self.assert_close_with_code(socket, CloseCode.SESSION_EXPIRED)
