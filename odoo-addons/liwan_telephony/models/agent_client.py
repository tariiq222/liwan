# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The one place that calls the company's ``pbx-agent`` (design 12.3, 12.6).

The addon asks it for four things about recordings: the policy a manager saved, the stop of the recorders a policy
turn-off leaves running, the signed link, and the deletion of the recordings it no longer keeps.

The agent answers on the package's private network and verifies every reverse-direction request with an HMAC-SHA256
signature over ``<timestamp>\\n<METHOD>\\n<path>\\n<body>`` using the key derived from ``liwan.telephony.events_key_root``
(or a direct 64-hex ``liwan.telephony.reverse_key``). Those settings are system parameters, which only an Odoo
administrator reads: this service holds the one elevated read, so no route reads them itself. A call that fails answers
a fixed message, because the exception text names hosts and paths and never reaches a browser. The request goes
straight to the configured address: no proxy of the environment sees it and no redirect is followed, so the signed
request never reaches another host. A test replaces ``_liwan_send`` and needs no network.
"""
import hashlib
import hmac
import http.client
import json
import logging
import re
import time
import urllib.error
import urllib.request

from odoo import api, models

from odoo.addons.liwan_api.controllers.common import ApiError

_logger = logging.getLogger(__name__)

AGENT_TIMEOUT_SECONDS = 5
# A person is waiting on a recording link and the agent only signs a token for it.
LINK_TIMEOUT_SECONDS = 2
AGENT_URL_PARAMETER = 'liwan.telephony.agent_url'
AGENT_KEY_ROOT_PARAMETER = 'liwan.telephony.events_key_root'
AGENT_KEY_PARAMETER = 'liwan.telephony.reverse_key'
REVERSE_LABEL = 'liwan-telephony-reverse/v1'
TIMESTAMP_HEADER = 'X-Liwan-Telephony-Timestamp'
SIGNATURE_HEADER = 'X-Liwan-Telephony-Signature'
DATABASE_HEADER = 'X-Liwan-Telephony-Database'
HEX_KEY_PATTERN = re.compile(r'^[0-9a-fA-F]{64}$')
AGENT_NOT_CONFIGURED = 'The telephony package is not configured for this company.'
AGENT_UNREACHABLE = 'The telephone system did not answer.'
AGENT_BAD_ANSWER = 'The telephone system returned an unexpected answer.'
AGENT_NOT_FOUND = 'The requested telephony resource was not found.'
DEMO_DISABLED = 'A demo workspace does not reach the telephone system.'
STOP_RECORDINGS_PATH = '/recordings/stop'


def _valid_hex_key(value):
    return isinstance(value, str) and bool(HEX_KEY_PATTERN.fullmatch(value))


def _liwan_sign_reverse(key_hex, timestamp, method, path, body_bytes):
    """Sign an Odoo → pbx-agent request with the reverse HMAC key (design 12.6)."""
    canonical = f'{timestamp}\n{method.upper()}\n{path}\n'.encode('ascii') + body_bytes
    return hmac.new(bytes.fromhex(key_hex), canonical, hashlib.sha256).hexdigest()


class _RefuseRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect answer stays the HTTP error it is."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_AGENT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _RefuseRedirect())


class LiwanTelephonyAgent(models.AbstractModel):
    _name = 'liwan.telephony.agent'
    _description = 'LiwanOS telephony agent client'

    @api.model
    def _liwan_config(self):
        """Return ``(base_url, key_hex)`` or ``(None, None)`` when the agent is not configured, and always in a demo
        workspace, which has no phone system to reach.

        System parameters are readable by ``base.group_system`` only: this is the one elevated read of the agent
        settings across the addon.
        """
        if not self.env['liwan.entitlement.service']._liwan_external_comms_allowed():
            return None, None
        params = self.env['ir.config_parameter'].sudo()
        base = (params.get_param(AGENT_URL_PARAMETER) or '').strip().rstrip('/')
        if not base:
            return None, None
        root = (params.get_param(AGENT_KEY_ROOT_PARAMETER) or '').strip()
        if _valid_hex_key(root):
            key = hmac.new(
                bytes.fromhex(root),
                f'{REVERSE_LABEL}\n{self.env.cr.dbname}'.encode(),
                hashlib.sha256,
            ).hexdigest()
            return base, key
        reverse_key = (params.get_param(AGENT_KEY_PARAMETER) or '').strip()
        if _valid_hex_key(reverse_key):
            return base, reverse_key.lower()
        return None, None

    @api.model
    def _liwan_is_configured(self):
        """Whether the deployment has both an agent address and a valid reverse signing key."""
        base, key = self._liwan_config()
        return bool(base and key)

    @api.model
    def _liwan_request(
        self, method, path, body=None, *, not_found_message=None, config=None, timeout=AGENT_TIMEOUT_SECONDS,
    ):
        """Send a signed request to the agent's ``path`` and return the JSON object it answered.

        503 ``unavailable`` when the deployment names no agent, the network fails or the agent answers 5xx, 404
        ``not_found`` when the agent answers 404, and 502 ``bad_gateway`` when the agent rejects the request with any
        other 4xx or returns anything other than a JSON object. ``config`` is the ``(base_url, key_hex)`` pair an
        after-commit caller read before its transaction committed; the default reads the saved configuration.
        A demo workspace is refused with 403 ``demo_external_disabled``, whatever ``config`` says.
        """
        if not self.env['liwan.entitlement.service']._liwan_external_comms_allowed():
            raise ApiError(403, 'demo_external_disabled', DEMO_DISABLED)
        base, key = config or self._liwan_config()
        if not base or not key:
            raise ApiError(503, 'unavailable', AGENT_NOT_CONFIGURED)
        verb = method.upper()
        if body is not None:
            payload = json.dumps(body, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
        else:
            payload = b''
        timestamp = str(int(time.time()))
        headers = {
            TIMESTAMP_HEADER: timestamp,
            SIGNATURE_HEADER: _liwan_sign_reverse(key, timestamp, verb, path, payload),
            DATABASE_HEADER: self.env.cr.dbname,
        }
        if body is not None:
            headers['Content-Type'] = 'application/json'
        url = f'{base}{path}'
        try:
            answer = self._liwan_send(verb, url, payload, headers, timeout)
        except urllib.error.HTTPError as error:
            _logger.warning('liwan_telephony: the agent answered %s for %s %s', error.code, verb, path)
            if error.code == 404:
                raise ApiError(404, 'not_found', not_found_message or AGENT_NOT_FOUND) from error
            if error.code >= 500:
                raise ApiError(503, 'unavailable', AGENT_UNREACHABLE) from error
            raise ApiError(502, 'bad_gateway', AGENT_BAD_ANSWER) from error
        except (OSError, http.client.HTTPException) as error:
            _logger.warning('liwan_telephony: the agent did not answer %s %s: %s', verb, path, type(error).__name__)
            raise ApiError(503, 'unavailable', AGENT_UNREACHABLE) from error
        except ValueError as error:
            _logger.warning('liwan_telephony: the agent returned unreadable JSON for %s %s', verb, path)
            raise ApiError(502, 'bad_gateway', AGENT_BAD_ANSWER) from error
        if not isinstance(answer, dict):
            raise ApiError(502, 'bad_gateway', AGENT_BAD_ANSWER)
        return answer

    @api.model
    def _liwan_request_after_commit(self, method, path, body=None, *, check_answer=None):
        """Send ``method path`` once this transaction has committed, so the agent never holds what Odoo rolled back.

        A deployment with no agent has nothing to tell. A request that fails is a logged warning naming the database.
        ``check_answer(answer)`` returns the reason the agent's answer is a problem, or ``None``; a reason is logged the same way.
        """
        config = self._liwan_config()
        if not (config[0] and config[1]):
            return
        database = self.env.cr.dbname

        def send():
            try:
                answer = self._liwan_request(method, path, body, config=config)
                reason = check_answer(answer) if check_answer else None
                if reason:
                    _log_failed_request(database, method, path, reason)
            except ApiError as error:
                _log_failed_request(database, method, path, error.message)
            except Exception as error:  # noqa: BLE001 - a postcommit hook must not raise after the commit
                _log_failed_request(database, method, path, type(error).__name__)

        self.env.cr.postcommit.add(send)

    @api.model
    def _liwan_stop_recordings(self, *, config=None):
        """Ask the agent to stop recording every call that is up, and report what it did not confirm.

        The dialplan reads the recording policy when a call starts, so a call already up keeps recording after the
        switch is turned off: this is the request that ends it, and it leaves after the off policy so the pbx never
        holds a stop without the policy behind it. It names no calls, because the policy is the database's and the
        agent is the party that sees every live channel of it; the calls Odoo has rows for are not the whole set (a
        branch's call and a call whose events were lost are live all the same). The agent answers the calls it stopped;
        a request it refuses, or an answer that is not a stopped list, is reported with the database's name and the
        next save asks again.
        """
        database = self.env.cr.dbname
        try:
            answer = self._liwan_request('POST', STOP_RECORDINGS_PATH, {'database': database}, config=config)
        except ApiError as error:
            _logger.warning(
                'liwan_telephony: the agent did not stop the recordings of database %s: %s', database, error.message,
            )
            return
        if not isinstance(answer.get('stopped'), list):
            _logger.warning(
                'liwan_telephony: the agent answered an unexpected recording stop report for database %s', database,
            )

    def _liwan_send(self, method, url, payload, headers, timeout):
        """The one network call of the addon. A test replaces this method so no test needs a network."""
        data = payload if payload else None
        agent_request = urllib.request.Request(url, data=data, headers=headers, method=method)
        with _AGENT_OPENER.open(agent_request, timeout=timeout) as response:
            return json.loads(response.read() or b'{}')


def _log_failed_request(database, method, path, reason):
    _logger.warning(
        'liwan_telephony: the agent did not take %s %s of database %s: %s', method, path, database, reason,
    )
