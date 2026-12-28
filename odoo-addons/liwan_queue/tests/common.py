# Part of Odoo. See LICENSE file for full copyright and licensing details.
from freezegun import freeze_time

from odoo.tests import new_test_user

from odoo.addons.liwan_api.controllers.common import ApiError
from odoo.addons.liwan_api.tests.common import LiwanApiCase

BASE = '/api/v1/queue'
TICKET_KEYS = {
    'id', 'number', 'day', 'state', 'priority_class', 'priority', 'display_label', 'source', 'links', 'promised_at',
    'created_at', 'steps', 'actions',
}
STEP_KEYS = {
    'id', 'queue', 'state', 'outcome', 'entered_at', 'queued_at', 'sent_back', 'called_at', 'call_count', 'called_by',
    'point', 'destination', 'started_at', 'left_at', 'auto_closed', 'service_owned',
}
SERVICE_REF_KEYS = {'id', 'name_ar', 'name_en', 'public_label', 'prefix'}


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
        Queue = cls.env['liwan.queue.queue']
        cls.queue_a = Queue.create({'name_ar': 'الاستقبال', 'name_en': 'Reception', 'public_label': 'الاستقبال', 'prefix': 'A'})
        cls.queue_b = Queue.create({'name_ar': 'الصيدلية', 'name_en': 'Pharmacy', 'public_label': 'الصيدلية', 'prefix': 'B'})
        cls.point_1, cls.point_2 = cls.env['liwan.queue.point'].create([
            {'label': label, 'queue_ids': [(6, 0, (cls.queue_a | cls.queue_b).ids)]} for label in ('1', '2')
        ])
        cls.other_company = cls.env['res.company'].create({'name': 'Queue other branch'})
        cls.other_queue = Queue.create({
            'company_id': cls.other_company.id, 'name_ar': 'فرع آخر', 'name_en': 'Other branch',
            'public_label': 'فرع آخر', 'prefix': 'A',
        })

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

    def issue(self, queue=None, **kwargs):
        """A ticket of QUEUE (service A by default), from reception unless KWARGS say otherwise."""
        return self.env['liwan.queue.service']._liwan_issue(queue or self.queue_a, **{'source': 'reception', **kwargs})

    def call(self, ticket, point=None):
        """The current step of TICKET, called to POINT (point 1 by default)."""
        # What earlier moves freed is stored first, as between two requests: the unique index on the point reads it.
        self.env.flush_all()
        return self.env['liwan.queue.service']._liwan_mark_called(ticket.step_ids[-1:], point=point or self.point_1)

    def assert_refused(self, status, code, operation, *args, field=None):
        """OPERATION(*ARGS) raises an ``ApiError`` with STATUS, CODE and FIELD."""
        with self.assertRaises(ApiError) as caught:
            operation(*args)
        self.assertEqual((caught.exception.status, caught.exception.code, caught.exception.field), (status, code, field))

    def at(self, moment):
        """A block in which the clock stands at MOMENT (UTC)."""
        return freeze_time(moment)


class LiwanQueueRouteCase(LiwanQueueCase):
    """The queue fixture for HTTP tests of the staff routes."""

    def sign_in(self, user):
        self.authenticate(user.login, f'{user.login}_pass_123')

    def send(self, method, path, json=None, status=200):
        """The JSON answer of METHOD on PATH, below the queue routes, which must have STATUS."""
        response = self.api(method, f'{BASE}/{path}', json=json)
        self.assertEqual(response.status_code, status, f'{method} {path}: {response.text}')
        return response.json()

    def user_with(self, *capabilities):
        """A user of a custom role that holds CAPABILITIES in the current company."""
        login = '_'.join(['queue', *capabilities]).replace('.', '_')
        user = new_test_user(self.env, login=login, password=f'{login}_pass_123', groups='liwan_core.group_employee')
        permissions = self.env['liwan.access.permission'].search([('key', 'in', capabilities)])
        role = self.env['liwan.access.role'].create({
            'name_ar': login, 'type': 'custom', 'company_id': self.env.company.id, 'permission_ids': [(6, 0, permissions.ids)],
        })
        self.env['liwan.access.service']._liwan_replace_assignments(
            user, [{'role_id': role.id, 'company_id': self.env.company.id}],
        )
        return user

    def other_ticket(self):
        """A ticket of the other company."""
        service = self.env['liwan.queue.service'].with_company(self.other_company)
        return service._liwan_issue(self.other_queue, source='reception')

    def assert_ticket_shape(self, ticket):
        self.assertEqual(set(ticket), TICKET_KEYS)
        for step in ticket['steps']:
            self.assertEqual(set(step), STEP_KEYS)
            self.assertEqual(set(step['queue']), SERVICE_REF_KEYS)
