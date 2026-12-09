# Part of Odoo. See LICENSE file for full copyright and licensing details.
import base64
import json
import os
from datetime import timedelta
from unittest.mock import MagicMock, patch

import requests

from odoo import Command, fields
from odoo.tests import new_test_user

from odoo.addons.liwan_api.tests.common import LiwanApiCase
from odoo.addons.liwan_core.models.secret_box import KEY_ID_ENV, KEYS_ENV
from odoo.addons.liwan_integrations_sa.providers import tiktok as integration_tiktok

PASSWORD = 'inbox_pass_123'
PHONE_ID = '100000000001'
BUSINESS_ACCOUNT_ID = '200000000001'
ACCESS_TOKEN = 'EAAB-access-token-0123456789'
APP_SECRET = 'app-secret-0123456789abcdef'
TIKTOK_BUSINESS_ID = 'business-open-id-1'
TIKTOK_ACCESS_TOKEN = 'tiktok-access-token-1'
TIKTOK_REFRESH_TOKEN = 'tiktok-refresh-token-1'


def tiktok_grant(open_id=TIKTOK_BUSINESS_ID, access_token=TIKTOK_ACCESS_TOKEN, refresh_token=TIKTOK_REFRESH_TOKEN,
                 expires_in=timedelta(days=1), refresh_in=timedelta(days=365), scopes=None):
    """A TikTok authorization as the service's provider module returns it, expiring `expires_in` from now."""
    now = fields.Datetime.now()
    return integration_tiktok.TokenGrant(
        open_id=open_id, scopes=frozenset(integration_tiktok.SCOPES if scopes is None else scopes),
        access_token=access_token, refresh_token=refresh_token,
        expires_at=now + expires_in, refresh_expires_at=now + refresh_in,
    )


def store_event(env, channel, payload):
    """Store one delivery of `channel` through the model's only writer, as a webhook arrives.

    `payload` is a parsed envelope, or the text/bytes it was read from. A replay of a stored delivery
    returns an empty recordset, exactly as the hook controllers see it.
    """
    raw = payload if isinstance(payload, bytes) else (
        payload.encode() if isinstance(payload, str) else json.dumps(payload).encode()
    )
    return env['liwan.inbox.event']._liwan_store(channel, raw)


# Every key of InboxMessageSchema (packages/contracts/src/inbox/index.ts).
MESSAGE_KEYS = {
    'id', 'direction', 'kind', 'body', 'author', 'template', 'delivery_state', 'error', 'error_code', 'unconfirmed',
    'attachments', 'reply_to', 'reactions', 'location', 'interactive', 'commerce', 'selected_option', 'flow_response',
    'automated', 'campaign', 'created_at', 'media_failed',
}


# Every key of InboxChannelSchema (packages/contracts/src/inbox/index.ts).
CHANNEL_KEYS = {
    'id', 'name', 'kind', 'state', 'department', 'connection', 'phone_number_id', 'last_error', 'last_event_at', 'health',
    'needs_reconnect', 'tiktok_welcome_audit', 'tiktok_questions_enabled', 'tiktok_prompts_enabled',
}
# Every key of the `connection` object of a channel.
CONNECTION_KEYS = {'id', 'provider', 'external_id', 'label', 'app_id', 'state', 'status_message'}

# Every key of InboxTemplateSchema.
TEMPLATE_KEYS = {
    'id', 'name', 'language', 'category', 'status', 'status_reason', 'quality', 'header', 'body', 'body_examples', 'footer',
    'buttons', 'add_security_recommendation', 'code_expiration_minutes', 'otp_button_text', 'param_count', 'editable',
    'supported',
}


class LiwanInboxCase(LiwanApiCase):
    """Agents, a supervisor and a manager, one department, one channel and a conversation factory."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        key = base64.urlsafe_b64encode(os.urandom(32)).decode()
        env_patch = patch.dict(os.environ, {KEYS_ENV: f'k1:{key}', KEY_ID_ENV: 'k1'})
        env_patch.start()
        cls.addClassCleanup(env_patch.stop)
        cls.agent = cls._user('inbox_agent', 'inbox_agent')
        cls.agent2 = cls._user('inbox_agent2', 'inbox_agent')
        cls.supervisor = cls._user('inbox_supervisor', 'inbox_supervisor')
        cls.manager = cls._user('inbox_manager', 'inbox_manager')
        cls.reader_only = cls._capability_user('inbox_reader_only', 'inbox.conversations.read')
        cls.templates_only = cls._capability_user('inbox_templates_only', 'inbox.templates.manage')
        cls.outsider = new_test_user(
            cls.env, login='inbox_outsider', password=PASSWORD, name='No inbox access', groups='base.group_user',
        )
        cls.department = cls.env['liwan.inbox.department'].create({'name': 'Support', 'member_ids': [(6, 0, cls.agent.ids)]})
        cls.other_department = cls.env['liwan.inbox.department'].create({'name': 'Sales'})
        # The pinned public origin provisioning writes; the hook URL of a channel is built from it.
        cls.env['ir.config_parameter'].sudo().set_param('web.base.url', 'https://liwan.test')
        cls.channel = cls.make_channel()
        cls.settings = cls.env['liwan.inbox.settings']._get_for_company()
        cls.counter = 0

    def setUp(self):
        super().setUp()
        # Crons commit after every item; a test transaction must never commit, so the commit is counted instead.
        self.commits = MagicMock(return_value=float('inf'))
        patcher = patch.object(type(self.env['ir.cron']), '_commit_progress', self.commits)
        patcher.start()
        self.addCleanup(patcher.stop)

    @classmethod
    def _user(cls, login, role):
        user = new_test_user(cls.env, login=login, password=PASSWORD, name=login, groups='liwan_core.group_employee')
        cls.env['liwan.access.service']._liwan_replace_assignments(user, [{
            'role_id': cls.env.ref(f'liwan_inbox.role_{role}').id, 'company_id': cls.env.company.id,
        }])
        return user

    @classmethod
    def _capability_user(cls, login, key):
        """An employee whose only inbox grant is the capability `key`, through a custom role."""
        user = new_test_user(cls.env, login=login, password=PASSWORD, name=login, groups='liwan_core.group_employee')
        role = cls.env['liwan.access.role'].create({
            'key': login, 'name_ar': login, 'name_en': login, 'type': 'custom',
            'permission_ids': [Command.set(cls.env['liwan.access.permission'].search([('key', '=', key)]).ids)],
        })
        cls.env['liwan.access.service']._liwan_replace_assignments(user, [{'role_id': role.id, 'company_id': cls.env.company.id}])
        return user

    @classmethod
    def make_connection(cls, external_id=BUSINESS_ACCOUNT_ID, company=None, **values):
        """The connected Meta connection of `external_id` in `company` (the current one), made once: its secrets are the fixtures."""
        company = company or cls.env.company
        Connection = cls.env['liwan.integration.connection']
        connection = Connection.search([
            ('company_id', '=', company.id), ('provider', '=', 'meta'), ('external_id', '=', external_id),
        ])
        if connection:
            return connection
        connection = Connection.create({
            'company_id': company.id, 'provider': 'meta', 'external_id': external_id, 'state': 'connected', **values,
        })
        connection._liwan_store_secrets({'access_token': ACCESS_TOKEN, 'app_secret': APP_SECRET})
        connection._liwan_generate_secrets()
        return connection

    @classmethod
    def make_tiktok_connection(cls, business_id=TIKTOK_BUSINESS_ID, authorization=None, company=None):
        """A connected TikTok connection that holds `authorization` (a fresh one of `business_id` by default)."""
        company = company or cls.env.company
        authorization = authorization or tiktok_grant(open_id=business_id)
        connection = cls.env['liwan.integration.connection'].create({
            'company_id': company.id, 'provider': 'tiktok', 'external_id': authorization.open_id,
        })
        connection._liwan_oauth_store(authorization, 'liwan_shop')
        return connection

    @classmethod
    def make_channel(cls, phone_id=PHONE_ID, business_account_id=BUSINESS_ACCOUNT_ID, **values):
        """A connected WhatsApp channel on the Meta account `business_account_id` of its owner company."""
        company = cls.env['res.company'].browse(values['owner_company_id']) if values.get('owner_company_id') else cls.env.company
        return cls.env['liwan.inbox.channel'].create({
            'name': 'Main WhatsApp', 'phone_number_id': phone_id, 'state': 'connected',
            'connection_id': cls.make_connection(business_account_id, company).id, **values,
        })

    @classmethod
    def make_tiktok_channel(cls, business_id=TIKTOK_BUSINESS_ID, authorization=None, **values):
        """A connected TikTok channel on a connected TikTok connection."""
        company = cls.env['res.company'].browse(values['owner_company_id']) if values.get('owner_company_id') else cls.env.company
        connection = cls.make_tiktok_connection(business_id, authorization, company)
        return cls.env['liwan.inbox.channel'].create({
            'name': 'TikTok shop', 'kind': 'tiktok', 'state': 'connected', 'connection_id': connection.id, **values,
        })

    @classmethod
    def verify_token(cls, channel):
        """The webhook handshake token of the channel's connection."""
        return channel.connection_id._liwan_secret('verify_token')

    @classmethod
    def store_event(cls, channel, payload):
        """Store one delivery of `channel` through the model's only writer, as a webhook arrives.

        `payload` is a parsed envelope (or the raw text/bytes it was read from). A replay of a stored
        delivery returns an empty recordset, exactly as the hook controllers see it.
        """
        return store_event(cls.env, channel, payload)

    @classmethod
    def make_template(cls, channel=None, **values):
        """An approved template; `button_ids` and `example_ids` are given as plain dicts."""
        cls.counter += 1
        values = {
            'channel_id': (channel or cls.channel).id, 'name': f'template_{cls.counter}', 'language': 'ar',
            'category': 'utility', 'status': 'approved', 'body': 'Hello', 'provider_template_id': f'9{cls.counter:09d}', **values,
        }
        values['button_ids'] = [(0, 0, {'sequence': i, **button}) for i, button in enumerate(values.get('button_ids', ()))]
        values['example_ids'] = [(0, 0, {'position': i, 'example': e}) for i, e in enumerate(values.get('example_ids', ()), start=1)]
        return cls.env['liwan.inbox.template'].create(values)

    @classmethod
    def make_conversation(cls, channel=None, minutes_ago=5, **values):
        """A conversation with one inbound message `minutes_ago` minutes old."""
        cls.counter += 1
        channel = channel or cls.channel
        company = values.pop('company', channel.owner_company_id)
        contact = cls.env['liwan.inbox.contact'].create({
            'name': f'Customer {cls.counter}', 'phone': f'+96650000{cls.counter:04d}', 'company_id': company.id,
        })
        identity = cls.env['liwan.inbox.contact.identity'].create({
            'contact_id': contact.id, 'channel_kind': 'whatsapp', 'address': f'96650000{cls.counter:04d}',
            'company_id': company.id,
        })
        conversation = cls.env['liwan.inbox.conversation'].create({
            'channel_id': channel.id, 'contact_id': contact.id, 'identity_id': identity.id,
            'company_id': company.id, **values,
        })
        cls.env['liwan.inbox.message'].create({
            'conversation_id': conversation.id, 'company_id': company.id, 'direction': 'in',
            'body': f'Hello {cls.counter}', 'delivery_state': 'received',
            'date': fields.Datetime.now() - timedelta(minutes=minutes_ago),
        })
        return conversation

    def run_outbox_offline(self):
        """Run the outbox and prove it called Meta never (a reply that cannot be sent fails before any request)."""
        with patch.object(requests, 'request') as request:
            self.env['liwan.inbox.message']._liwan_run_outbox()
        self.assertEqual(request.call_count, 0)

    def login(self, user):
        self.authenticate(user.login, PASSWORD)

    def set_mode(self, mode):
        """Fixture-only conversion of the tenant between the two commercial modes."""
        source = {'saas': 'control_plane', 'non_saas': 'local_policy'}[mode]
        profile = self.env.ref('liwan_platform.tenant_profile')
        self.env.cr.execute(
            'UPDATE liwan_tenant_profile SET commercial_mode=%s, entitlement_source=%s, valid_until=NULL WHERE id=%s',
            [mode, source, profile.id],
        )
        profile.invalidate_recordset()

    def get(self, path):
        return self.api('GET', path)

    def patch_conversation(self, conversation, payload, revision=None):
        """PATCH a conversation with the revision its editor read: the current one unless `revision` is given."""
        conversation.invalidate_recordset(['revision'])
        body = {'revision': conversation.revision if revision is None else revision, **payload}
        return self.api('PATCH', f'/api/v1/inbox/conversations/{conversation.id}', body)

    def assertError(self, response, status, code):
        self.assertEqual((response.status_code, response.json().get('code')), (status, code), response.text)

    def reload(self, *records):
        for record in records:
            record.invalidate_recordset()
        return records[0] if len(records) == 1 else records
