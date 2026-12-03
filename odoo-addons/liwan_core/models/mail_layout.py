# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The one layout of every platform email: bilingual, email-safe HTML plus the plain-text part.

A message is a kicker (the small tag above the title) and a list of blocks. Every block carries its Arabic
text (RTL, right) with the English translation directly under it, smaller and lighter (LTR). A plain ``str``
is always escaped; only ``markupsafe.Markup`` passes through, and ``bold`` is the one way to emphasise a
value, so an interpolated name or address can never inject markup.

The markup is tables and inline styles only: no script, no SVG. The two images are hosted PNGs the web app
serves on every LiwanOS host; their addresses come from the tenant's own base URL, never from user input.
"""
import ipaddress
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from markupsafe import Markup, escape

INK = '#14102a'
MARK_PATH = '/email/mark.png'
TILE_PATH = '/email/sadu-tile.png'
FOOTER_AR = 'هذه رسالة آلية من نظام ليوان، ولا يتم الرد على هذا البريد.'
FOOTER_EN = 'This is an automated message from LiwanOS. Replies to this address are not read.'
COPYRIGHT_AR = '© نظام ليوان'
COPYRIGHT_EN = 'LiwanOS'
CODE_COPY_AR = 'نسخ الرمز'
CODE_COPY_EN = 'Copy code'
CODE_HINT_AR = 'المس الرمز مرة واحدة لتحديده كاملًا ثم انسخه'
CODE_HINT_EN = 'Tap the code once to select it all, then copy'
SELECT_ALL = '-webkit-user-select:all;user-select:all'
ORIGIN_PATTERN = re.compile(r'https?://(?P<host>\[[0-9a-f:]+\]|[0-9a-z.-]+)(?::(?P<port>[0-9]{1,5}))?', re.IGNORECASE)
DNS_PATTERN = re.compile(r'(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*', re.IGNORECASE)
PLATFORM_DOMAINS = ('liwanos.com', 'liwan.sa')
GENERIC_LABELS = frozenset({'app', 'www', 'admin', 'portal', 'staging'})
STRIP = (
    f'repeating-linear-gradient(90deg,{INK} 0 10px,#2d2650 10px 14px,{INK} 14px 24px,#4a4278 24px 28px)'
)


def bold(value):
    """VALUE in bold, escaped: the only emphasis a line may carry."""
    return Markup('<b>{}</b>').format(value)


def plain(value):
    """The text of VALUE for the plain-text part: markup removed, entities decoded."""
    return Markup(value).striptags() if isinstance(value, Markup) else str(value)


def valid_origin(url):
    """URL without a trailing slash when it is exactly an http(s) origin (scheme, host, maybe a port), else ``''``.

    The host is a DNS name or an IP literal; userinfo, a path, a query, a fragment, quotes, backslashes and
    whitespace all refuse it, so the address is safe to put in an attribute and to prefix a path with.
    """
    match = ORIGIN_PATTERN.fullmatch((url or '').strip().rstrip('/'))
    if not match:
        return ''
    host, port = match.group('host'), match.group('port')
    if port and int(port) > 65535:
        return ''
    if host.startswith('['):
        return match.string if _is_ip(host[1:-1], 6) else ''
    if not DNS_PATTERN.fullmatch(host) and not _is_ip(host, 4):
        return ''
    return match.string


def _is_ip(text, version):
    try:
        return ipaddress.ip_address(text).version == version
    except ValueError:
        return False


def tenant_label(base_url):
    """The tenant's subdomain (``webvue`` for ``https://webvue.liwanos.com``), or ``''``.

    Only a tenant host under a platform domain names a workspace: a generic label, a custom domain, an IP
    address or ``localhost`` gives ``''``, and the caller falls back to the company name.
    """
    host = urlsplit(valid_origin(base_url)).hostname or ''
    label = host.split('.')[0]
    on_platform = any(host.endswith(f'.{domain}') for domain in PLATFORM_DOMAINS)
    return label if on_platform and label not in GENERIC_LABELS else ''


def _checked_url(url):
    if urlsplit(url or '').scheme not in ('http', 'https'):
        msg = 'an email link must be an absolute http(s) address'
        raise ValueError(msg)
    return url


def _ar(content, size, weight, color, padding='0 40px'):
    return (
        f'<tr><td dir="rtl" style="padding:{padding};text-align:right;font-size:{size}px;font-weight:{weight};'
        f'line-height:1.75;color:{color}">{escape(content)}</td></tr>'
    )


def _en(content, size, color, padding):
    return (
        f'<tr><td dir="ltr" style="padding:{padding};text-align:left;font-size:{size}px;line-height:1.6;'
        f'color:{color}">{escape(content)}</td></tr>'
    )


@dataclass(frozen=True)
class Heading:
    ar: str
    en: str

    def html(self):
        return _ar(self.ar, 24, 700, INK) + _en(self.en, 21, '#8b88a0', '2px 40px 16px')

    def text(self):
        return f'{plain(self.ar)}\n{plain(self.en)}'


@dataclass(frozen=True)
class Text:
    ar: str
    en: str

    def html(self):
        return _ar(self.ar, 15, 400, '#2a2547') + _en(self.en, 12, '#8b88a0', '2px 40px 10px')

    def text(self):
        return f'{plain(self.ar)}\n{plain(self.en)}'


@dataclass(frozen=True)
class Note:
    ar: str
    en: str

    def html(self):
        return _ar(self.ar, 13, 400, '#6b6880') + _en(self.en, 12, '#8b88a0', '2px 40px 0')

    def text(self):
        return f'{plain(self.ar)}\n{plain(self.en)}'


@dataclass(frozen=True)
class Button:
    """One call to action: both labels on one button, and the address once (as text, in the plain part)."""
    ar: str
    en: str
    url: str

    def html(self):
        return (
            '<tr><td align="center" style="padding:14px 40px 6px">'
            f'<a href="{escape(_checked_url(self.url))}" style="display:inline-block;background:{INK};color:#ffffff;'
            'text-decoration:none;border-radius:12px;padding:14px 34px;text-align:center">'
            f'<span style="display:block;font-size:16px;font-weight:700">{escape(self.ar)}</span>'
            f'<span style="display:block;font-size:12px;color:#c9c5dd;margin-top:2px">{escape(self.en)}</span>'
            '</a></td></tr>'
        )

    def text(self):
        return f'{plain(self.ar)} · {plain(self.en)}\n{_checked_url(self.url)}'


@dataclass(frozen=True)
class Code:
    """A one-time code in a big box that selects whole on one touch, with the copy chip and its hint."""
    value: str

    def html(self):
        return (
            '<tr><td style="padding:10px 40px 14px">'
            '<div style="direction:ltr;text-align:center;font-size:38px;font-weight:700;letter-spacing:12px;'
            'background:#faf9fc;border:1px dashed #cfcbe0;border-radius:14px;padding:22px 0;'
            f'color:{INK};font-family:Menlo,Consolas,monospace;{SELECT_ALL}">{escape(self.value)}</div>'
            '<div style="text-align:center;margin-top:12px"><span style="display:inline-block;'
            'border:1px solid #cfcbe0;border-radius:10px;padding:8px 18px;font-size:13px;font-weight:600;'
            f'color:{INK};{SELECT_ALL}">&#x2398; {CODE_COPY_AR} · <span dir="ltr">{CODE_COPY_EN}</span></span></div>'
            '<div dir="rtl" style="text-align:center;font-size:12px;color:#8b88a0;margin-top:6px">'
            f'{CODE_HINT_AR} · <span dir="ltr">{CODE_HINT_EN}</span></div></td></tr>'
        )

    def text(self):
        return f'{plain(self.value)}\n{CODE_HINT_AR}\n{CODE_HINT_EN}'


def _kicker(ar, en):
    return (
        '<tr><td style="padding:36px 40px 6px" dir="rtl"><span style="display:inline-block;background:#f2f1f6;'
        f'color:{INK};font-size:12px;font-weight:600;border-radius:8px;padding:5px 12px">'
        f'{escape(ar)} · <span dir="ltr">{escape(en)}</span></span></td></tr>'
    )


def _header(base_url):
    mark = (
        f'<img src="{escape(base_url + MARK_PATH)}" width="34" height="34" alt="" '
        'style="vertical-align:middle;border:0;display:inline-block">'
        if base_url else ''
    )
    return (
        f'<tr><td bgcolor="{INK}" style="background:{INK};padding:28px 40px 24px" dir="rtl">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>'
        f'<td style="color:#ffffff;font-size:20px;font-weight:700;white-space:nowrap">{mark}'
        '<span style="vertical-align:middle;margin-right:10px">نظام ليوان</span></td>'
        '<td align="left" style="color:#8f8aad;font-size:12px;letter-spacing:1px;direction:ltr">LiwanOS</td>'
        '</tr></table></td></tr>'
        f'<tr><td bgcolor="{INK}" style="height:8px;line-height:8px;font-size:0;background:{INK};'
        f'background-image:{STRIP}">&nbsp;</td></tr>'
    )


def _footer():
    return (
        '<tr><td style="padding:26px 40px 0"><div style="border-top:1px solid #e8e6f0"></div></td></tr>'
        '<tr><td style="padding:18px 40px 30px;text-align:center;font-size:12px;line-height:1.8;color:#9a97ad">'
        f'<span style="font-size:13px;color:#6b6880">{FOOTER_AR}</span><br>'
        f'<span dir="ltr" style="color:#9a97ad">{FOOTER_EN}</span><br>'
        f'<span style="display:inline-block;margin-top:10px;color:#9a97ad">{COPYRIGHT_AR} · '
        f'<span dir="ltr">{COPYRIGHT_EN}</span></span></td></tr>'
    )


def render(kicker, blocks, base_url=''):
    """``(html, text)`` of one message: ``kicker`` is the (Arabic, English) tag, ``blocks`` the body in order.

    ``base_url`` is the tenant's public address; without one the images are left out and the ink background
    stays, so the message still reads.
    """
    base_url = valid_origin(base_url)
    tile = escape(base_url + TILE_PATH)
    backdrop = (
        f' background="{tile}" style="background:{INK} url({tile}) repeat;background-size:230px;padding:48px 12px"'
        if base_url else f' style="background:{INK};padding:48px 12px"'
    )
    html = (
        '<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="color-scheme" content="light"></head>'
        f'<body style="margin:0;background:{INK};font-family:\'IBM Plex Sans Arabic\',Tahoma,Arial,sans-serif">'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" bgcolor="{INK}"{backdrop}>'
        '<tr><td align="center"><table role="presentation" width="600" cellpadding="0" cellspacing="0" '
        'bgcolor="#ffffff" style="max-width:600px;width:100%;background:#ffffff;border-radius:18px;overflow:hidden;'
        f'border:1px solid #e8e6f0">{_header(base_url)}{_kicker(*kicker)}'
        f'{"".join(block.html() for block in blocks)}{_footer()}</table></td></tr></table></body></html>'
    )
    text = '\n\n'.join((
        f'{plain(kicker[0])} · {plain(kicker[1])}',
        *(block.text() for block in blocks),
        f'{FOOTER_AR}\n{FOOTER_EN}\n{COPYRIGHT_AR} · {COPYRIGHT_EN}',
    )) + '\n'
    return html, text
