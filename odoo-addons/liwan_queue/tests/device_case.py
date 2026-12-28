# Part of Odoo. See LICENSE file for full copyright and licensing details.
from .common import LiwanQueueRouteCase
from odoo.addons.liwan_api.tests.common import set_probe_feature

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

    def assert_capped(self, path, json, scope, record, limit):
        """The request is answered up to LIMIT times a minute on the budget SCOPE of RECORD, then refused."""
        self.spend(scope, record, limit - 1)
        self.answer(path, json)
        self.assertEqual(self.answer(path, json, status=429)['code'], 'rate_limited')

    def assert_spent(self, scope, record, count):
        """COUNT requests were charged to the budget SCOPE of RECORD."""
        counter = self.env['liwan.api.public.limit'].search([('scope', '=', scope), ('res_id', '=', record.id)])
        self.assertEqual(sum(counter.mapped('reads')), count)

    def assert_refused_alike(self, refused, valid, feature):
        """The requests of REFUSED, ``{case: (path, body)}``, get one 404, as do those of VALID once FEATURE is closed.

        So does an unknown field without a token: a 422 there would tell that the feature is on.
        """
        for path, body in valid:
            self.answer(path, body)
        answers = {case: self.ask(path, body) for case, (path, body) in refused.items()}
        answers.update({f'unknown field, no token on {path}': self.ask(path, {'unexpected': 'x'}) for path, _body in valid})
        set_probe_feature(self, feature, enabled=False)
        answers.update({f'closed feature on {path}': self.ask(path, body) for path, body in valid})
        expected = next(iter(answers.values())).json()
        self.assertEqual(set(expected), {'code', 'message'})
        self.assertEqual(expected['code'], 'not_found')
        for case, response in answers.items():
            self.assertEqual((response.status_code, response.json()), (404, expected), case)

    def archive_branch(self, branch):
        """Archive BRANCH as a request after the one that made it does: what its creation left to compute is stored first.

        Accounting gives a new branch a bank account and checks at the next flush that it has an active company.
        """
        self.env.flush_all()
        branch.active = False

    def make_branch_read_only(self):
        """Put the current company over the purchased number of branches."""
        self.env['liwan.tenant.branch'].create({
            'branch_uid': 'queue-ro', 'company_id': self.env.company.id, 'operation_id': 'op-queue', 'read_only': True,
        })

    def suspend_for_payment(self):
        self.patch(
            type(self.env['liwan.entitlement.service']), '_liwan_effective_state',
            lambda model, profile=None: 'payment_suspended',
        )

    def close_issuing(self):
        """Give the branch issuing hours on another weekday only."""
        today = self.env['liwan.queue.settings']._liwan_local_now(self.env.company).weekday()
        self.env['liwan.queue.hours'].create({'weekday': (today + 3) % 7, 'from_minute': 0, 'to_minute': 1440})
