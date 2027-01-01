# Part of Odoo. See LICENSE file for full copyright and licensing details.
import base64
import hashlib
import hmac
import io
import json
import time
import wave

from odoo.fields import Command
from odoo.tests import new_test_user

from odoo.addons.liwan_api.tests.common import OPERATOR_CONTEXT, LiwanApiCase
from odoo.addons.liwan_telephony.controllers.telephony_events import (
    EVENTS_LABEL,
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    derived_key,
)
from odoo.addons.liwan_telephony.models.feature_registry import EVENTS_FEATURE

MANAGER_PASSWORD = 'telephony_manager_pass_123'
PHONE_USER_PASSWORD = 'telephony_phone_user_pass_123'
# The deployment's events key root, as the operator hands it to the package and the database.
EVENTS_KEY_ROOT = 'ab' * 32
AGENT_URL = 'http://pbx-agent.test:8080'
AGENT_KEY = 'cd' * 32
PARTNER_NUMBER = '+966500000000'
LINE_NUMBERS = ('+966500000001', '+966500000002')
CALL_SHAPE = frozenset({
    'id', 'linkedid', 'direction', 'state', 'remoteNumber', 'partner', 'user', 'extension', 'startedAt',
    'answeredAt', 'endedAt', 'durationSeconds', 'recordingState', 'companyId', 'line', 'queue', 'waitSeconds',
    'abandoned',
})
LINE_SHAPE = frozenset({
    'id', 'name', 'kind', 'mode', 'authMethod', 'providerHost', 'providerPort',
    'authUsername', 'numbers', 'remoteExtensionRanges', 'outboundFormat', 'callerId', 'maxConcurrent',
    'state', 'stateDetail', 'lastTestedAt', 'isDefaultOutbound',
})
LINE_WRITE_SHAPE = LINE_SHAPE | frozenset({'provisioning'})


def wav_content(*, seconds=1, rate=8000, channels=1):
    """Bounded silent input for company-owned audio tests; no external media or service."""
    output = io.BytesIO()
    with wave.open(output, 'wb') as audio:
        audio.setparams((channels, 2, rate, seconds * rate, 'NONE', 'not compressed'))
        audio.writeframes(b'\0\0' * rate * seconds * channels)
    return base64.b64encode(output.getvalue()).decode('ascii')


def set_feature(case, key, enabled=True):
    """Switch one feature, or set one limit, on the tenant profile the way the operator does."""
    profile = case.env.ref('liwan_platform.tenant_profile')
    features = {**(profile.features or {}), key: enabled}
    values = {'features': features}
    if enabled is False:
        registry = case.env['liwan.feature.registry']._liwan_feature_map()
        features.update({child: False for child, item in registry.items() if item.get('parent') == key})
        values['retained_read_features'] = [
            item for item in (profile.retained_read_features or []) if item != key
        ]
    profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write(values)


def envelope(event_id, linkedid='1764049999.9', database='test', **call):
    """The agent's event (contracts/src/telephony/event.ts), with ``call`` overridden by keyword."""
    return {
        'event_id': event_id,
        'database': database,
        'occurred_at': '2026-11-25T09:00:05.000000Z',
        'source': 'esl',
        'reconciled': False,
        'call': {
            'linkedid': linkedid,
            'uniqueid': linkedid,
            'channel': 'PJSIP/1001-00000001',
            'direction': 'in',
            'caller_number': '966500000000',
            'connected_number': '1001',
            'dialed_exten': '1001',
            'state': 'answered',
            'started_at': '2026-11-25T09:00:00.000000Z',
            'answered_at': '2026-11-25T09:00:05.000000Z',
            'ended_at': None,
            'line_id': None,
            'queue_id': None,
            'wait_seconds': None,
            'queue_outcome': None,
            **call,
        },
    }


def agent_envelope(event_id, extension='1001', database='test', changed_at='2026-11-25T09:00:05.000000Z'):
    """The agent's event for an agent the phone system put on a break after too many missed calls."""
    return {
        'event_id': event_id,
        'database': database,
        'occurred_at': changed_at,
        'source': 'esl',
        'reconciled': False,
        'agent': {'extension': extension, 'status': 'break', 'auto_reason': 'missed_calls', 'changed_at': changed_at},
    }


class LiwanTelephonyCase(LiwanApiCase):
    """The shared liwan_api fixture plus a telephony manager, a phone user, a customer, a line, extensions and a
    call.

    ``manager`` holds every telephony capability and ``customers.read`` in the main company; ``phone_user`` holds
    ``telephony.use`` alone, so the own-calls rule is what decides what each of them sees, and no customer name is
    readable without the customers capability.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.manager = new_test_user(
            cls.env, login='telephony_manager', password=MANAGER_PASSWORD,
            name='Telephony Manager', groups='liwan_core.group_employee',
        )
        cls.phone_user = new_test_user(
            cls.env, login='telephony_phone_user', password=PHONE_USER_PASSWORD,
            name='Phone User', groups='liwan_core.group_employee',
        )
        service = cls.env['liwan.access.service']
        # Reading a customer's name needs the customers capability: the manager holds it beside the telephony role.
        customers_reader = cls.env['liwan.access.role'].create({
            'key': 'telephony_customers_reader', 'name_ar': 'قارئ العملاء', 'name_en': 'Customers reader',
            'type': 'custom',
            'permission_ids': [(6, 0, cls.env['liwan.access.permission'].search([
                ('key', '=', 'customers.read'),
            ]).ids)],
        })
        service._liwan_replace_assignments(cls.manager, [
            {'role_id': cls.env.ref('liwan_telephony.role_telephony_manager').id, 'company_id': cls.company.id},
            {'role_id': customers_reader.id, 'company_id': cls.company.id},
        ])
        service._liwan_replace_assignments(cls.phone_user, [{
            'role_id': cls.env.ref('liwan_core.role_employee').id, 'company_id': cls.company.id,
        }])
        cls.outsider = new_test_user(
            cls.env, login='telephony_outsider', password='telephony_outsider_pass_123',
            name='No Telephony access', groups='base.group_user',
        )
        cls.partner = cls.env['res.partner'].create({
            'name': 'Alia Customer', 'is_company': True, 'phone': PARTNER_NUMBER, 'liwan_party': True,
        })
        cls.extension = cls.env['liwan.telephony.extension'].create({
            'number': '1001', 'user_id': cls.manager.id,
        })
        cls.spare_extension = cls.env['liwan.telephony.extension'].create({'number': '1002'})
        cls.line = cls.env['liwan.telephony.line'].create({
            'name': 'Main trunk',
            'kind': 'sip_trunk',
            'auth_method': 'credentials',
            'provider_host': 'sip.provider.test',
            'number_ids': [
                (0, 0, {
                    'number': LINE_NUMBERS[0], 'destination_type': 'extension', 'extension_id': cls.extension.id,
                }),
                (0, 0, {'number': LINE_NUMBERS[1]}),
            ],
        })
        cls.call = cls.env['liwan.telephony.call'].create({
            'linkedid': '1764049999.1',
            'direction': 'in',
            'state': 'answered',
            'remote_number': PARTNER_NUMBER,
            'extension_number': '1001',
            'partner_id': cls.partner.id,
            'extension_id': cls.extension.id,
            'user_id': cls.manager.id,
            'started_at': '2026-11-25 09:00:00',
            'answered_at': '2026-11-25 09:00:05',
            'ended_at': '2026-11-25 09:02:05',
        })
        cls.events_user = cls.env.ref('liwan_telephony.user_telephony_events')

    def sign_in(self, user, password):
        self.authenticate(user.login, password)

    def create_numbers_naming_nobody(self):
        """``{reason: number}``: the numbers the main company knows but that belong to no single active customer of it."""
        numbers = {
            'an employee': '+966500000011', 'a contact that is no customer': '+966500000012',
            'two customers': '+966500000013', 'a customer of another branch': '+966500000014',
            'an archived customer': '+966500000015',
        }
        branch = self.env['res.company'].create({'name': 'Customers branch', 'parent_id': self.company.id})
        self.phone_user.partner_id.phone = numbers['an employee']
        self.env['res.partner'].create([
            {'name': 'Supplier', 'phone': numbers['a contact that is no customer']},
            {'name': 'First', 'phone': numbers['two customers'], 'liwan_party': True},
            {'name': 'Second', 'phone': numbers['two customers'], 'liwan_party': True, 'company_id': self.company.id},
            {'name': 'Private', 'phone': numbers['a customer of another branch'], 'liwan_party': True,
             'company_id': branch.id},
            {'name': 'Archived', 'phone': numbers['an archived customer'], 'liwan_party': True, 'active': False},
        ])
        return numbers

    def create_call_in(self, company, linkedid, user, **values):
        """A call of ``company``, owned by ``user``, created outside the session's current company."""
        return self.env['liwan.telephony.call'].with_company(company).create({
            'linkedid': linkedid, 'direction': 'out', 'state': 'ended', 'remote_number': '+966511111111',
            'user_id': user.id, 'company_id': company.id,
            'started_at': '2026-11-26 10:00:00', 'ended_at': '2026-11-26 10:01:00', **values,
        })

    def new_company(self, name):
        return self.env['res.company'].sudo().create({'name': name})

    def new_telephony_user(self, login, home, *memberships):
        """A person whose home company is ``home`` and who belongs to every company in ``memberships``."""
        user = new_test_user(
            self.env, login=login, password=PHONE_USER_PASSWORD, name=login,
            groups='liwan_core.group_employee', company_id=home.id,
        )
        user.company_ids = [Command.set([company.id for company in memberships])]
        return user

    def assign_roles(self, user, *grants):
        """Grant the ``(role, company)`` pairs to ``user``; returns the created assignment rows."""
        return self.env['liwan.access.assignment'].sudo().create([
            {'user_id': user.id, 'role_id': role.id, 'company_id': company.id}
            for role, company in grants
        ])

    def two_company_reader(self, login):
        """A caller who reads the whole log in the main company and only uses the phone in an independent one.

        ``colleague`` works only in the second company and owns the call it must keep hidden from the caller. The
        second company is independent (no ``parent_id``), so a grant in the main company never reaches it by
        inheritance: only the capability group Odoo unions across the caller's companies can widen the rows.
        """
        company = self.new_company('Independent company')
        caller = self.new_telephony_user(login, company, self.company, company)
        colleague = self.new_telephony_user(f'{login}_colleague', company, company)
        self.assign_roles(
            caller,
            (self.env.ref('liwan_telephony.role_telephony_manager'), self.company),
            (self.env.ref('liwan_core.role_employee'), company),
        )
        self.assign_roles(colleague, (self.env.ref('liwan_core.role_employee'), company))
        return company, caller, colleague

    def grant_use_and_listen(self, user, company):
        """Add the listening capability in ``company`` without the whole-log capability."""
        permissions = self.env['liwan.access.permission'].search([
            ('key', 'in', ['telephony.use', 'telephony.recordings.listen']),
        ])
        role = self.env['liwan.access.role'].with_company(company).create({
            'key': 'telephony_use_and_listen', 'name_ar': 'مستمع المكالمات', 'name_en': 'Call listener',
            'type': 'custom', 'permission_ids': [Command.set(permissions.ids)],
        })
        return self.assign_roles(user, (role, company))

    def set_agent(self, url=AGENT_URL, reverse_key=AGENT_KEY, key_root=None):
        """Name the company's agent the way the deployment does."""
        params = self.env['ir.config_parameter'].sudo()
        params.set_param('liwan.telephony.agent_url', url)
        if key_root is not None:
            params.set_param('liwan.telephony.events_key_root', key_root)
        if reverse_key is not None:
            params.set_param('liwan.telephony.reverse_key', reverse_key)

    def patch_agent(self, handler):
        """Replace ``_liwan_send`` on ``liwan.telephony.agent`` with ``handler(method, url, payload, headers)``."""
        agent = type(self.env['liwan.telephony.agent'])
        self.patch(
            agent,
            '_liwan_send',
            lambda _model, method, url, payload, headers, _timeout: handler(method, url, payload, headers),
        )


class LiwanTelephonyEventsCase(LiwanTelephonyCase):
    """The feature and the events key on, to post events signed exactly as the agent signs them."""

    def setUp(self):
        super().setUp()
        set_feature(self, EVENTS_FEATURE)
        self.env['ir.config_parameter'].sudo().set_param('liwan.telephony.events_key_root', EVENTS_KEY_ROOT)

    def make_envelope(self, event_id, linkedid='1764049999.9', **call):
        """Build an event envelope targeting this test database."""
        return envelope(event_id, linkedid=linkedid, database=self.env.cr.dbname, **call)

    def event_headers(self, payload, when=None, signature=None):
        """The two proof headers over the agent's exact bytes: sorted keys, no spaces, UTF-8 kept."""
        when = int(time.time()) if when is None else when
        body = self.event_body(payload)
        key = derived_key(EVENTS_KEY_ROOT, self.env.cr.dbname, EVENTS_LABEL)
        expected = signature if signature is not None else hmac.new(
            bytes.fromhex(key), str(when).encode() + b'\n' + body, hashlib.sha256,
        ).hexdigest()
        return {TIMESTAMP_HEADER: str(when), SIGNATURE_HEADER: expected}

    def event_body(self, payload):
        return json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')

    def post_event(self, payload, when=None, signature=None, headers=None):
        """Post ``payload`` as the agent does. ``headers`` replaces the two proof headers entirely."""
        sent = self.event_headers(payload, when=when, signature=signature) if headers is None else headers
        return self.url_open(
            '/api/v1/telephony/events',
            data=self.event_body(payload),
            headers={'Content-Type': 'application/json', **sent},
            method='POST',
        )
