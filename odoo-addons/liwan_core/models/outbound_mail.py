# Part of Odoo. See LICENSE file for full copyright and licensing details.
import email.policy
import hashlib
import logging
import threading
from contextvars import ContextVar
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from odoo import api, models
from odoo.tools import config

from . import mail_layout
from .sms_gateway import _signin_delivery_valid

_logger = logging.getLogger(__name__)


_SIGNIN_MAIL = ContextVar('liwan_signin_mail', default=None)


@dataclass(frozen=True, repr=False)
class _SigninMailDelivery:
    scope: object
    message: object
    digest: bytes


def _signin_mail_allowed(env, message):
    delivery = _SIGNIN_MAIL.get()
    return (type(delivery) is _SigninMailDelivery and delivery.message is message
            and delivery.digest == hashlib.sha256(message.as_bytes()).digest()
            and _signin_delivery_valid(env, delivery.scope, 'email', str(message['To'])))


class OutboundMailNotConfigured(ValueError):
    """A setting or the address the message needs is missing; its text names which and never carries an address or a code."""


class LiwanOutboundMail(models.AbstractModel):
    """The one place that reads the no-reply sender, composes the bilingual message and sends it after the commit.

    It elevates nothing: the sender is read through the cached ``ir.config_parameter`` accessor, and the send runs
    on its own cursor as the user the caller names, because ``ir.mail_server.send_email`` finds the server in its
    own elevated environment.
    """
    _name = 'liwan.outbound.mail'
    _description = 'LiwanOS outbound mail'
    _liwan_scope = 'global'

    @api.model
    def _liwan_sender(self):
        """The tenant's no-reply address, or ``None`` when none is configured."""
        sender = self.env['ir.config_parameter']._get_param('mail.default.from') or config.get('email_from')
        return sender if sender and '@' in sender else None

    @api.model
    def _liwan_base_url(self):
        """The tenant's public origin (``web.base.url``) without a trailing slash, or ``''`` when unset or not valid."""
        return mail_layout.valid_origin(self.env['res.users'].get_base_url())

    @api.model
    def _liwan_workspace(self, company=None):
        """The workspace's name as ``(Arabic, English)``: the root company's name, and the tenant's
        subdomain when the host is one (else the same name)."""
        arabic = (company or self.env.company).root_id.name
        return arabic, mail_layout.tenant_label(self._liwan_base_url()) or arabic

    @api.model
    def _liwan_compose(self, sender, recipient, subject, kicker, blocks, base_url=''):
        """One message in the shared layout (``mail_layout``): the HTML part and the plain-text part."""
        html, text = mail_layout.render(kicker, blocks, base_url)
        message = EmailMessage(policy=email.policy.SMTP)
        message['Message-Id'] = make_msgid()
        message['Subject'] = subject
        message['From'] = sender
        message['To'] = recipient
        message['Date'] = formatdate()
        message.set_content(text, charset='utf-8')
        message.add_alternative(html, subtype='html', charset='utf-8')
        return message

    @api.model
    def _liwan_send_after_commit(self, label, uid, build, on_sent=None, on_failed=None, *, signin_scope=None):
        """Send the message ``build(env)`` returns from a daemon thread, once the request has committed.

        The postcommit hook only starts the thread, so a slow SMTP server never changes how long the request
        takes. ``build`` and ``on_sent`` get the environment of the thread's own cursor (as ``uid``), and the
        sent message is committed together with whatever ``on_sent`` writes. Any failure is logged with its error
        class only (never the text or the address), plus the reason when it is a missing setting or address, then
        ``on_failed(registry)`` runs on a fresh cursor.
        """
        registry = self.env.registry

        def deliver():
            try:
                with registry.cursor() as cr:
                    env = api.Environment(cr, uid, {})
                    message = build(env)
                    delivery = _SigninMailDelivery(signin_scope, message, hashlib.sha256(message.as_bytes()).digest()) if signin_scope else None
                    delivery_token = _SIGNIN_MAIL.set(delivery)
                    try:
                        env['ir.mail_server'].send_email(message)
                    finally:
                        _SIGNIN_MAIL.reset(delivery_token)
                    if on_sent:
                        on_sent(env)
            except Exception as error:  # noqa: BLE001 - a thread must not die silently, whatever the cause
                reason = str(error) if isinstance(error, OutboundMailNotConfigured) else type(error).__name__
                _logger.warning('%s not delivered: %s', label, reason)
                if on_failed:
                    on_failed(registry)

        def start_delivery():
            threading.Thread(target=deliver, name='liwan-outbound-mail', daemon=True).start()

        self.env.cr.postcommit.add(start_delivery)
