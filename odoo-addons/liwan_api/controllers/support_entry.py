# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A fresh server-to-server support handoff; no token is accepted in a URL."""
import ipaddress
import os

from psycopg2.errors import LockNotAvailable

from odoo import http
from odoo.exceptions import AccessError
from odoo.http import request

from odoo.addons.liwan_api.controllers.common import ApiError, api_handler
from odoo.addons.liwan_platform.models.ir_http import SUPPORT_VISIT_KEY
from odoo.addons.liwan_platform.support_entry import (
    SupportEntryConfigError,
    SupportEntryRefused,
    load_support_entry_config,
    verify_support_entry,
)


def _refuse():
    raise ApiError(403, 'support_entry_refused', 'Support entry refused')


class SupportEntryController(http.Controller):
    @http.route('/api/v1/auth/support/enter', type='json2', auth='public', methods=['POST'],
                readonly=False, max_content_length=4096)
    @api_handler
    def enter_support(self, **payload):
        session = request.session
        httprequest = request.httprequest
        if (set(payload) != {'token'} or httprequest.args or session.uid or session.get('pre_uid')
                or session.get(SUPPORT_VISIT_KEY) or session.get('pre_login')
                or httprequest.headers.get('X-Liwan-Support-Entry') != 'server-to-server'
                or 'Origin' in httprequest.headers or any(key.lower().startswith('sec-fetch-') for key, _value in httprequest.headers)):
            _refuse()
        visits = request.env['liwan.support.visit']._liwan_operator_visits()
        try:
            config = visits._liwan_broker_config()
            # ProxyFix keeps the actual socket source here; never trust a forwarded peer.
            source = httprequest.environ.get('werkzeug.proxy_fix.orig', {}).get('REMOTE_ADDR', httprequest.environ.get('REMOTE_ADDR'))
            if not config or str(ipaddress.ip_address(source)) not in config.peers:
                _refuse()
            keys = load_support_entry_config(os.environ, commercial_mode='saas')
            claims = verify_support_entry(payload['token'], keys.public_keys, workspace_id=config.workspace_id)
            visit = visits._liwan_redeem(claims)
        except (ValueError, TypeError, AccessError, LockNotAvailable, SupportEntryConfigError, SupportEntryRefused):
            _refuse()
        # Stock finalize creates the native session token and requests a hard
        # rotation. SessionStore.rotate replaces the token for the new sid.
        worker = visit.worker_user_id
        session['pre_login'] = worker.login
        session['pre_uid'] = worker.id
        session.finalize(request.env)
        session[SUPPORT_VISIT_KEY] = visit.entry_id
        request.update_env(user=worker.id)
        return {'ok': True}
