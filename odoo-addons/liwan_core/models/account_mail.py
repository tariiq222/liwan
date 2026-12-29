# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging
from datetime import timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo

from markupsafe import Markup

from odoo import SUPERUSER_ID, api, fields, models

from odoo.addons.liwan_core.models.account_token import TOKEN_TTL
from odoo.addons.liwan_core.models.login_code import CODE_TTL
from odoo.addons.liwan_core.models.mail_layout import (
    Button,
    Code,
    Heading,
    Note,
    Text,
    bold,
)
from odoo.addons.liwan_core.models.outbound_mail import OutboundMailNotConfigured
from odoo.addons.liwan_core.models.sms_gateway import (
    _SIGNIN_DELIVERY,
    _signin_delivery_valid,
)

_logger = logging.getLogger(__name__)

LINK_PATHS = {'invite': '/join', 'reset': '/reset-password'}
# Notices whose button opens a plain page of the tenant (no token in the address).
PAGE_PATHS = {'new_connection': '/forgot-password'}
SAUDI_TIME = ZoneInfo('Asia/Riyadh')
INVITE_HOURS = TOKEN_TTL['invite'] // timedelta(hours=1)
RESET_MINUTES = TOKEN_TTL['reset'] // timedelta(minutes=1)
CODE_MINUTES = CODE_TTL // timedelta(minutes=1)


def _subject(*parts):
    """One header line: the parts joined by a dot, with any line break in a company name folded away."""
    return ' · '.join(' '.join(str(part).split()) for part in parts)


def _invite(name, workspace, link):
    ws_ar, ws_en = workspace
    return {
        'subject': _subject(f'دعوة للانضمام إلى {ws_ar}', f'You are invited to join {ws_en}'),
        'kicker': ('دعوة', 'Invitation'),
        'blocks': (
            Heading(f'دعوة للانضمام إلى {ws_ar}', Markup('You are invited to join {}').format(bold(ws_en))),
            Text(
                Markup('مرحبًا {}، تمت دعوتك إلى مساحة عمل {} على نظام ليوان. حدّد رقم جوالك وكلمة مرورك لتبدأ.').format(
                    bold(name), bold(ws_ar)),
                Markup('Hello {}, you were invited to the {} workspace on LiwanOS. Set your mobile number '
                       'and password to get started.').format(bold(name), bold(ws_en)),
            ),
            Button('قبول الدعوة', 'Accept invitation', link),
            Note(f'الرابط صالح {INVITE_HOURS} ساعة ويعمل مرة واحدة. لم تتوقع الدعوة؟ تجاهلها.',
                 f"The link is valid for {INVITE_HOURS} hours and works once. Didn't expect it? Ignore it."),
        ),
    }


def _reset(name, workspace, link):
    ws_ar, ws_en = workspace
    return {
        'subject': _subject(f'إعادة تعيين كلمة المرور في {ws_ar}', f'Reset your password for {ws_en}'),
        'kicker': ('كلمة المرور', 'Password'),
        'blocks': (
            Heading('إعادة تعيين كلمة المرور', Markup('Reset your password for {}').format(bold(ws_en))),
            Text(
                Markup('مرحبًا {}، وصلنا طلب لإعادة تعيين كلمة مرورك. اختر كلمة مرور جديدة من الرابط.').format(bold(name)),
                Markup('Hello {}, we received a request to reset your password. Choose a new one with the link.').format(
                    bold(name)),
            ),
            Button('اختيار كلمة مرور جديدة', 'Choose a new password', link),
            Note(f'الرابط صالح {RESET_MINUTES} دقيقة ويعمل مرة واحدة. لم تطلب ذلك؟ تجاهل الرسالة.',
                 f"The link is valid for {RESET_MINUTES} minutes and works once. Didn't ask? Ignore this email."),
        ),
    }


def _login_throttled(name, workspace):
    ws_ar, ws_en = workspace
    return {
        'subject': _subject('محاولات دخول فاشلة على حسابك', 'Failed sign-in attempts on your account'),
        'kicker': ('أمان الحساب', 'Account security'),
        'blocks': (
            Heading('محاولات دخول فاشلة على حسابك', 'Failed sign-in attempts on your account'),
            Text(
                Markup('مرحبًا {}، سُجلت عدة محاولات دخول فاشلة على حسابك في {}، فقُيّد الدخول إليه مؤقتًا.').format(
                    bold(name), bold(ws_ar)),
                Markup('Hello {}, we recorded several failed sign-in attempts on your {} account, so sign-in '
                       'was limited for a while.').format(bold(name), bold(ws_en)),
            ),
            Note('لست أنت؟ أعد تعيين كلمة المرور من صفحة الدخول.',
                 'Was it not you? Reset your password from the sign-in page.'),
        ),
    }


def _new_connection(name, workspace, link, when, device=None):
    """The sign-in notice: ``when`` is an aware datetime, shown in Riyadh time; ``device`` a short browser label."""
    ws_ar, ws_en = workspace
    stamp = when.astimezone(SAUDI_TIME).strftime('%Y-%m-%d %H:%M')
    via_ar = Markup(' من {}').format(bold(device)) if device else ''
    via_en = Markup(' from {}').format(bold(device)) if device else ''
    return {
        'subject': _subject('تسجيل دخول من جهاز جديد', 'New sign-in to your account'),
        'kicker': ('أمان الحساب', 'Account security'),
        'blocks': (
            Heading('تسجيل دخول من جهاز جديد', 'New sign-in to your account'),
            Text(
                Markup('مرحبًا {}، سُجّل دخول إلى حسابك في {}{} في {} (بتوقيت الرياض).').format(
                    bold(name), bold(ws_ar), via_ar, bold(stamp)),
                Markup('Hello {}, your {} account was signed in to{} on {} (Riyadh time).').format(
                    bold(name), bold(ws_en), via_en, bold(stamp)),
            ),
            Button('تغيير كلمة المرور', 'Change your password', link),
            Note('إذا لم تكن أنت، غيّر كلمة المرور الآن.', 'If this was not you, change your password now.'),
        ),
    }


def _login_code(code, workspace):
    ws_ar, ws_en = workspace
    return {
        'subject': _subject(code, f'رمز الدخول إلى {ws_ar}', f'Your sign-in code for {ws_en}'),
        'kicker': ('رمز الدخول', 'Sign-in code'),
        'blocks': (
            Heading(f'رمز الدخول إلى {ws_ar}', Markup('Your sign-in code for {}').format(bold(ws_en))),
            Text('أدخل هذا الرمز لإكمال تسجيل الدخول:', 'Enter this code to finish signing in:'),
            Code(code),
            Note(f'صالح {CODE_MINUTES} دقائق. لا تشاركه مع أحد، ولن يطلبه منك فريق ليوان أبدًا.',
                 f'Valid for {CODE_MINUTES} minutes. Never share it; the LiwanOS team will never ask for it.'),
        ),
    }


MESSAGES = {
    'invite': _invite, 'reset': _reset, 'login_throttled': _login_throttled, 'new_connection': _new_connection,
}


class LiwanAccountMail(models.AbstractModel):
    """Sends the emailed account links through the tenant's outgoing mail server, after the commit."""
    _name = 'liwan.account.mail'
    _description = 'LiwanOS Account Link Mail'
    _liwan_scope = 'global'

    @api.model
    def _liwan_send(self, token_record, raw_token):
        """Queue the email of TOKEN_RECORD for after the commit; a failed send marks the link ``failed``.

        The postcommit hook only starts a daemon thread, so neither a slow SMTP server nor the existence of
        the account changes how long the request that issued the link takes. The raw token only lives in the
        thread's closure and in the message: it is never stored or logged.
        """
        user = token_record.user_id
        token_id = token_record.id
        recipient, name, purpose = user._liwan_account_address(), user.name, token_record.purpose
        outbound = self.env['liwan.outbound.mail']
        base_url = outbound._liwan_base_url()
        workspace = outbound._liwan_workspace(user.company_id)

        def build(env):
            link = self._liwan_link(base_url, purpose, raw_token)
            return self._liwan_message(env, recipient, name, purpose, workspace, base_url, link)

        def mark_sent(env):
            env['liwan.account.token'].browse(token_id).write({'delivery': 'sent', 'sent_at': fields.Datetime.now()})

        # The message and the link are never logged: only the row id and the error class.
        self.env['liwan.outbound.mail']._liwan_send_after_commit(
            f'account link mail row {token_id}', SUPERUSER_ID, build,
            on_sent=mark_sent, on_failed=lambda registry: self._liwan_mark_failed(registry, token_id),
        )

    @api.model
    def _liwan_send_code(self, recipient, code):
        """Queue one sign-in code message for RECIPIENT after the commit, through the shared outbound path.

        Like an account link, the code only lives in the thread's closure and the message: it is never stored,
        logged or returned.
        """
        outbound = self.env['liwan.outbound.mail']
        base_url = outbound._liwan_base_url()
        content = _login_code(code, outbound._liwan_workspace())
        scope = _SIGNIN_DELIVERY.get()
        if not _signin_delivery_valid(self.env, scope, 'email', recipient, code):
            scope = None
        self._liwan_queue(
            'login code mail', lambda env: self._liwan_compose(env, recipient, content, base_url), signin_scope=scope,
        )

    @api.model
    def _liwan_send_notice(self, recipient, name, purpose, **facts):
        """Queue one notice (``purpose`` is a key of MESSAGES) for RECIPIENT after the commit.

        ``facts`` are the values the message shows besides the name; a notice with a page button gets the
        tenant address of that page.
        """
        outbound = self.env['liwan.outbound.mail']
        base_url = outbound._liwan_base_url()
        workspace = outbound._liwan_workspace()
        self._liwan_queue(
            f'{purpose} mail',
            lambda env: self._liwan_message(
                env, recipient, name, purpose, workspace, base_url, self._liwan_page(base_url, purpose), **facts,
            ),
        )

    @api.model
    def _liwan_queue(self, label, build, signin_scope=None):
        self.env['liwan.outbound.mail']._liwan_send_after_commit(label, SUPERUSER_ID, build, signin_scope=signin_scope)

    @api.model
    def _liwan_link(self, base_url, purpose, raw_token):
        if not base_url:
            msg = 'web.base.url is not configured'
            raise OutboundMailNotConfigured(msg)
        return f'{base_url}{LINK_PATHS[purpose]}?token={quote(raw_token, safe="")}'

    @api.model
    def _liwan_page(self, base_url, purpose):
        """The tenant address of the page a notice links to, or ``None`` for a notice without a button."""
        if purpose not in PAGE_PATHS:
            return None
        if not base_url:
            msg = 'web.base.url is not configured'
            raise OutboundMailNotConfigured(msg)
        return f'{base_url}{PAGE_PATHS[purpose]}'

    @api.model
    def _liwan_mark_failed(self, registry, token_id):
        try:
            with registry.cursor() as cr:
                api.Environment(cr, SUPERUSER_ID, {})['liwan.account.token'].browse(token_id).write({
                    'delivery': 'failed',
                })
        except Exception as error:  # noqa: BLE001 - same reason as the send
            _logger.warning('could not mark account link %s as failed: %s', token_id, type(error).__name__)

    @api.model
    def _liwan_message(self, env, recipient, name, purpose, workspace, base_url, link, **facts):
        args = (name, workspace, link) if link else (name, workspace)
        content = MESSAGES[purpose](*args, **facts)
        return self._liwan_compose(env, recipient, content, base_url)

    @api.model
    def _liwan_compose(self, env, recipient, content, base_url):
        if not recipient:
            msg = 'the account has no email address'
            raise OutboundMailNotConfigured(msg)
        outbound = env['liwan.outbound.mail']
        sender = outbound._liwan_sender()
        if not sender:
            msg = 'no sender address is configured (mail.default.from)'
            raise OutboundMailNotConfigured(msg)
        return outbound._liwan_compose(
            sender, recipient, content['subject'], content['kicker'], content['blocks'], base_url,
        )
