# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re
from urllib.parse import unquote

# The requester's booking link, the payer's pay link and every other public tokenised route carry a secret in the request
# line, and werkzeug writes the whole line to its log at info level. A container log, a monitoring tool or a copy of them
# is shared between tenants, so these values must never reach it (#543). The filter is a platform duty, installed for every
# database whether or not the application that owns a route is installed.
#
# A name carries a secret when one of its own segments does, whatever namespace, separator or casing it uses. A name is
# split on the separators a query, a form or a dict dump writes -- `.`, `_`, `-` and a bracket -- and at a camelCase
# boundary, after `unquote()` has decoded a percent-encoded bracket. Only `token`, `signature`, `hmac`, `secret`,
# `password`, `cvv` and `expiry` are matched at the end of a segment with any prefix (`clientsecret`, `webhookhmac`,
# `otpsecret`, `xsignature`, `accesstoken`): no ordinary word ends with one. `pan`, `email` and `phone` are English words,
# so they are matched as a whole segment, with a trailing digit run allowed (`pan2`, `phone_number`), which keeps `span`,
# `japan`, `microphone`, `panorama`, `emailbox`, `phonebook` and `monkey` readable, and `key2` with them because `key`
# itself must be the whole segment.
#
# Three shapes carry a value and all are masked, keeping the name and the route readable:
# - a query pair, `?name=value` (after `?`, `&` or `;`);
# - a quoted pair, `'name': 'value'` or `"name": "value"`, a repr-shaped line, either quote on either side;
# - a path token, `/api/v1/public/inbox/catalog/images/<id>/<token>`.
# A payer namespace (`billing_data` and `source_data`, and their `.`/`-` spellings) masks every value of the dict or the
# list it carries -- a quoted string, a bare number, and the value that holds an apostrophe -- because the field names
# inside it are the gateway's to choose.
# Free text that merely names a field is not caught: the mask reads pairs, not prose.
SEPARATOR = re.compile(r'[._\-\[\]]')
CAMEL = re.compile(r'(?<=[a-z0-9])(?=[A-Z])')
TRAILING_DIGITS = re.compile(r'\d+$')
# A suffix that no ordinary word ends with, so any prefix may carry it.
SECRET_SUFFIXES = ('token', 'signature', 'hmac', 'secret', 'password', 'cvv', 'expiry')
# An English word that names payer data only as a whole segment, so `span`, `japan` and `microphone` stay readable.
SECRET_WORDS = frozenset(('pan', 'email', 'phone'))
# A secret spelled as adjacent segments: the payer's and the card's own field names, and the namespace that holds them.
SECRET_SEGMENT_RUNS = (
    ('first', 'name'), ('last', 'name'), ('card', 'number'), ('billing', 'data'),
)
# A secret word a name runs together with its subject, in the lowercase form a route or a form may use.
SECRET_COMPOUND_STARTS = ('apikey', 'cardpan')
# A payer namespace and the value it carries: a dict of fields, or a list of them.
PAYER_NAMESPACE_VALUE = re.compile(r'(["\'])([^"\':=\s]{1,64})\1(\s*:\s*)([{\[])')
QNAME = r'[^"\':=\s]{1,64}'
QUOTED_PAIR = re.compile(rf'(["\'])({QNAME})\1(\s*:\s*)(["\'])(.*?)\4')
QUERY_PAIR = re.compile(r'(?<=[?&;])([^=&\s"\']+)=([^&\s"\']+)')
# A token that is a path segment: the public catalog image route names the item and then its own token.
SECRET_PATH = re.compile(r'(?i)(/api/v1/public/inbox/catalog/images/\d+/)([^/\s"\']+)')
# Buy invitations carry the bearer secret in one landing-page segment. Keep exact
# route boundaries and query/fragment separators, including malformed short tokens.
BUY_SECRET_PATH = re.compile(r'''(?i)((?<![\w/])(?:https?://[^/\s"']+)?/pay/buy/)([^/?#\s"']+)''')
PATH_MASK = r'\1***'


def _segments(name):
    """The segments of a parameter, field or namespace name: decoded, split at its separators and at a camelCase run."""
    decoded = CAMEL.sub('_', unquote(name))
    return [segment for segment in SEPARATOR.split(decoded.lower()) if segment]


def _is_secret_name(name):
    """Whether ``name`` carries a secret, whatever namespace and separator its owner spells it with."""
    segments = _segments(name)
    for segment in segments:
        stem = TRAILING_DIGITS.sub('', segment)
        if (
            segment == 'key'
            or stem.endswith(SECRET_SUFFIXES)
            or stem in SECRET_WORDS
            or segment.startswith(SECRET_COMPOUND_STARTS)
        ):
            return True
    return any(tuple(segments[start:start + len(run)]) == run for run in SECRET_SEGMENT_RUNS for start in range(len(segments)))


def _is_payer_namespace(name):
    """Whether ``name`` is the namespace a gateway puts the payer's fields in."""
    segments = _segments(name)
    return any(
        tuple(segments[start:start + 2]) in (('billing', 'data'), ('source', 'data'))
        for start in range(len(segments))
    )


def _mask_query_pair(match):
    name = match.group(1)
    return f'{name}=***' if _is_secret_name(name) else match.group(0)


def _mask_quoted_pair(match):
    opening, name, separator, quote = match.group(1, 2, 3, 4)
    if not _is_secret_name(name):
        return match.group(0)
    return f'{opening}{name}{opening}{separator}{quote}***{quote}'


def _quoted_end(text, start):
    """The index after the quote closing the string that opens at ``start``, or ``len(text)`` when the line is cut off."""
    quote, index = text[start], start + 1
    while index < len(text):
        char = text[index]
        if char == '\\':
            index += 2
            continue
        if char == quote:
            return index + 1
        index += 1
    return len(text)


def _block_end(text, start):
    """The index of the ``}`` or ``]`` closing the dict or list that opens at ``start``, or ``len(text)`` when cut off."""
    opener = text[start]
    closer = '}' if opener == '{' else ']'
    index, depth = start + 1, 1
    while index < len(text):
        char = text[index]
        if char in '"\'':
            index = _quoted_end(text, index)
            continue
        if char == opener:
            depth += 1
        elif char == closer:
            depth -= 1
            if not depth:
                return index
        index += 1
    return len(text)


def _mask_region(region):
    """The region with every value replaced by ``***``, keeping its own braces, brackets, commas and colons.

    A quoted string a colon follows is a field name and stays readable; every other quoted string, and every bare token
    or number, is a value and loses it, at any depth.
    """
    parts, index = [], 0
    while index < len(region):
        char = region[index]
        if char in '"\'':
            end = _quoted_end(region, index)
            if region[end:].lstrip()[:1] == ':':
                parts.append(region[index:end])
            else:
                parts.append(f'{char}***{char}')
            index = end
        elif char in '{}[]:,' or char.isspace():
            parts.append(char)
            index += 1
        else:
            while index < len(region) and region[index] not in '{}[]:,\'"' and not region[index].isspace():
                index += 1
            parts.append('***')
    return ''.join(parts)


def _mask_payer_payloads(text):
    """Mask every value the dict or list of a payer namespace carries, at any depth, keeping its printed shape."""
    parts, position = [], 0
    for match in PAYER_NAMESPACE_VALUE.finditer(text):
        if match.start() < position or not _is_payer_namespace(match.group(2)):
            continue
        start = match.end() - 1
        end = _block_end(text, start)
        parts.append(text[position:start + 1])
        parts.append(_mask_region(text[start + 1:end]))
        parts.append(text[end:end + 1] if end < len(text) else '')
        position = min(end + 1, len(text))
    parts.append(text[position:])
    return ''.join(parts)


def mask_access_tokens(text):
    """``text`` masked: every secret query value, quoted pair value, path token and payer-namespace payload value.

    The route, the parameter and field names stay readable, and each masked value is ``***``.
    """
    masked = QUERY_PAIR.sub(_mask_query_pair, text)
    masked = QUOTED_PAIR.sub(_mask_quoted_pair, _mask_payer_payloads(masked))
    return BUY_SECRET_PATH.sub(PATH_MASK, SECRET_PATH.sub(PATH_MASK, masked))
