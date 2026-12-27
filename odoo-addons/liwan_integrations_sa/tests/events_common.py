# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Shared fixtures of the outbound event tests: three registered test event types, a fake DNS and a fake network seam."""
import ipaddress
import logging
import socket
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

from odoo import fields

from .common import LiwanIntegrationsCase, extend_registry
from odoo.addons.liwan_api.tests.common import PROBE_FEATURE
from odoo.addons.liwan_integrations_sa.models import webhook_sender
from odoo.addons.liwan_integrations_sa.models.webhook_sender import SendFailure

INVOICE = 'test_events.invoice.paid'
LEAD = 'test_events.lead.created'
# The one test type that carries personal data, at the top level and nested.
PROFILE = 'test_events.profile.changed'
PROFILE_PERSONAL = {'customer': {'name': 'Erased', 'ref': None}, 'portal_url': None}
TYPES = (
    {'type': INVOICE, 'owner': 'liwan_integrations_sa', 'feature': PROBE_FEATURE, 'personal': {}},
    {'type': LEAD, 'owner': 'liwan_integrations_sa', 'feature': PROBE_FEATURE, 'personal': {}},
    {'type': PROFILE, 'owner': 'liwan_integrations_sa', 'feature': PROBE_FEATURE, 'personal': PROFILE_PERSONAL},
)
URL = 'https://hooks.example.com/in'
PUBLIC_ADDRESS = '93.184.216.34'


class LogCapture(logging.Handler):
    """Every message any logger emits while it is attached."""

    def __init__(self):
        super().__init__(level=logging.DEBUG)
        self.messages = []

    def emit(self, record):
        self.messages.append(record.getMessage())


class FakeResponse:
    """An HTTP answer: ``chunks`` are served first, then (if ``endless``) 4 KiB chunks forever."""

    def __init__(self, status, chunks=(), endless=False):
        self.status = status
        self.chunks = list(chunks)
        self.endless = endless
        self.served = 0

    def read1(self, size):
        if self.chunks:
            chunk = self.chunks.pop(0)
        elif self.endless:
            chunk = b'x' * size
        else:
            return b''
        self.served += len(chunk)
        return chunk


class FakeConnection:
    """Stands in for ``http.client.HTTPSConnection``: records what it was asked and answers ``response`` or raises."""
    instances = []
    response = FakeResponse(200)
    failure = None
    # A test that moves a fake clock: ``request`` advances ``clock['now']`` by ``delay``.
    clock = None
    delay = 0
    # A test that needs a slow receiver: ``reader(sock)`` runs when the answer is read, and may block or raise.
    reader = None

    def __init__(self, host, port=None, timeout=None, context=None):
        self.host, self.port, self.timeout, self.context = host, port, timeout, context
        self.sock = MagicMock()
        self.tunnel = None
        self.sent = None
        self.closed = False
        FakeConnection.instances.append(self)

    def set_tunnel(self, host, port=None):
        self.tunnel = (host, port)

    def request(self, method, path, body=None, headers=None):
        self.sent = {'method': method, 'path': path, 'body': body, 'headers': dict(headers or {})}
        if FakeConnection.clock is not None:
            FakeConnection.clock['now'] += FakeConnection.delay
        if FakeConnection.failure is not None:
            raise FakeConnection.failure

    def getresponse(self):
        if FakeConnection.reader is not None:
            FakeConnection.reader(self.sock)
        return FakeConnection.response

    def close(self):
        self.closed = True


class EventsCase(LiwanIntegrationsCase):
    """Three registered event types, a fake DNS (public by default) and a fake network seam; nothing reaches the network."""

    def setUp(self):
        super().setUp()
        extend_registry(self, method_overrides={'_liwan_event_type_definitions': lambda model: TYPES})
        self.dns = {}
        self.opened = []
        self.answers = []
        self.proxy = None
        # A test cursor cannot commit: the cron's progress commits are recorded instead.
        self.commits = MagicMock(return_value=float('inf'))
        self.startPatcher(patch.object(type(self.env['ir.cron']), '_commit_progress', self.commits))
        self.commits_at_open = []
        webhook = type(self.env['liwan.integration.webhook'])
        self.real_open = webhook._liwan_open
        self.real_proxy_for = webhook_sender.proxy_for
        self.patch(webhook, '_liwan_resolve', self.fake_resolve)
        self.patch(webhook, '_liwan_open', self.fake_open)
        self.patch(webhook_sender, 'proxy_for', lambda host: self.proxy)
        self.Endpoint = self.env['liwan.integration.endpoint']
        self.Event = self.env['liwan.integration.event']
        self.Dispatch = self.env['liwan.integration.dispatch']
        self.Delivery = self.env['liwan.integration.delivery']

    def fake_resolve(self, host, port):
        found = self.dns.get(host, [PUBLIC_ADDRESS])
        if found is None:
            raise socket.gaierror(socket.EAI_NONAME, 'not found')
        return [ipaddress.ip_address(item) for item in found]

    def fake_open(self, request):
        """Record the request and answer the next queued status (200 when none); an exception in the queue is raised and
        a callable in it is called with the request (to record the order of calls, or to act while the call is open)."""
        self.opened.append(request)
        self.commits_at_open.append(self.commits.call_count)
        answer = self.answers.pop(0) if self.answers else 200
        if callable(answer):
            answer = answer(request)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def fail_with(self, *errors, status=None):
        """Queue ``errors`` (fixed classes) as failed attempts, or ``status`` forever when only that is given."""
        self.answers.extend(SendFailure(error) for error in errors)
        if status is not None:
            self.answers.extend([status] * 20)

    def make_endpoint(self, url=URL, types=(INVOICE,), company=None, name='Receiver'):
        """``(endpoint, secret)`` of an active endpoint of ``company`` (the current one by default)."""
        endpoint = self.Endpoint.with_company(company or self.env.company)
        return endpoint._liwan_create_endpoint({'name': name, 'url': url, 'event_types': list(types)})

    def emit(self, event_type=INVOICE, data=None, company=None, partners=None):
        model = self.Event.with_company(company or self.env.company)
        partners = self.env['res.partner'] if partners is None else partners
        return model._liwan_emit(event_type, {'invoice_id': 7} if data is None else data, partners)

    def emit_profile(self, partner, company=None):
        """An event about ``partner`` that carries its name, its reference and a portal address."""
        return self.emit(PROFILE, {
            'customer': {'id': partner.id, 'name': partner.name, 'ref': partner.ref or None}, 'plan': 'yearly',
            'portal_url': f'https://portal.example.com/{partner.ref}',
        }, company=company, partners=partner)

    def dispatch_of(self, event, endpoint):
        return self.Dispatch.search([('event_id', '=', event.id), ('endpoint_id', '=', endpoint.id)])

    def attempt(self, dispatch, now=None):
        dispatch._liwan_attempt_due(now or dispatch.next_attempt_at)
        dispatch.invalidate_recordset()
        dispatch.endpoint_id.invalidate_recordset()

    def now(self):
        return fields.Datetime.now()

    @contextmanager
    def captured_logs(self):
        handler = LogCapture()
        root = logging.getLogger()
        level = root.level
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)
        try:
            yield handler
        finally:
            root.removeHandler(handler)
            root.setLevel(level)
