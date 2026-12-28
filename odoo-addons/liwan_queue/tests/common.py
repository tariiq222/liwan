# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo.tests import new_test_user

from odoo.addons.liwan_api.tests.common import LiwanApiCase


class LiwanQueueCase(LiwanApiCase):
    """The shared liwan_api fixture plus a Queue manager, a Queue agent and a user without access."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = cls._create_queue_user('queue_manager', 'Queue Manager', 'role_queue_manager')
        cls.agent = cls._create_queue_user('queue_agent', 'Queue Agent', 'role_queue_agent')
        cls.outsider = new_test_user(
            cls.env, login='queue_outsider', password='queue_outsider_pass_123',
            name='No Queue access', groups='base.group_user',
        )

    @classmethod
    def _create_queue_user(cls, login, name, role):
        user = new_test_user(
            cls.env, login=login, password=f'{login}_pass_123', name=name, groups='liwan_core.group_employee',
        )
        cls.env['liwan.access.service']._liwan_replace_assignments(user, [{
            'role_id': cls.env.ref(f'liwan_queue.{role}').id,
            'company_id': cls.env.company.id,
        }])
        return user
