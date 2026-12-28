# Part of Odoo. See LICENSE file for full copyright and licensing details.
from .common import LiwanQueueRouteCase

PUBLIC = '/api/v1/public/queue'


class LiwanQueueDeviceCase(LiwanQueueRouteCase):
    """The queue fixture plus devices and callers without a session."""

    def setUp(self):
        super().setUp()
        # What an anonymous request runs as: the public user, without elevation.
        self.guest = self.env['liwan.queue.guest'].with_user(self.env.ref('base.public_user'))

    def bound(self, kind='kiosk', queues=None, company=None):
        """``(device, secret)`` of a device bound to COMPANY that has not claimed its token."""
        company = company or self.env.company
        queues = self.queue_a if queues is None else queues
        _device, code, secret = self.guest._liwan_new_pairing()
        Device = self.env['liwan.queue.device'].with_company(company)
        return Device._liwan_bind(code, kind, 'Entrance', queues), secret

    def paired(self, kind='kiosk', queues=None, company=None):
        """``(device, token)`` of a device in use."""
        device, _secret = self.bound(kind, queues, company)
        return device, self.guest._liwan_claim_token(device)

    def ask(self, path, json=None):
        """The response to an anonymous POST on PATH, below the public queue routes. It must set no cookie."""
        self.authenticate(None, None)
        response = self.api('POST', f'{PUBLIC}/{path}', json=json or {})
        self.assertNotIn('set-cookie', {key.lower() for key in response.headers}, path)
        return response

    def answer(self, path, json=None, status=200):
        response = self.ask(path, json)
        self.assertEqual(response.status_code, status, f'{path}: {response.text}')
        return response.json()

    def spend(self, scope, record, count):
        """Charge COUNT requests to the budget SCOPE of RECORD."""
        for _ in range(count):
            self.env['liwan.api.public.limit']._liwan_count_read(scope, record.id)
