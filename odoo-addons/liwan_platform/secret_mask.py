# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re
from urllib.parse import unquote

# The requester's booking link, the payer's pay link and every other public tokenised route carry a secret in the request
# line, and werkzeug writes the whole line to its log at info level. A container log, a monitoring tool or a copy of them
# is shared between tenants, so these values must never reach it (#543). The filter is a platform duty, installed for every
# database whether or not the application that owns a route is installed.
#
# A name is secret when one of its own segments is, in any casing, camelCase included, and in any namespace: `access_token`
# on `/book/...` and `/pay/...`, the `hub.verify_token` handshake, `accessToken`, `apiKey`, a gateway's `hmac`, and the card
# number or the payer's own details (`source_data[pan]`, `billing-data[pan]`, `order.billing_data.email`, `phone_number`).
# A name is split on the separators a query, a form or a dict dump uses -- `.`, `_`, `-` and a bracket, plain
# (`billing_data[first_name]`) or percent-encoded (`billing_data%5Bfirst_name%5D`) -- and a segment starts at an upper
# letter that follows a lower one or a digit (`accessToken`, `phoneNumber`). Matching is by whole segment, never inside a
# word, so `span`, `japan`, `microphone`, `emailbox`, `phonebook`, `monkey` and `key2` stay readable. `token` also counts at
# the end of a segment, because a route or a server runs it together with its subject (`accesstoken`, `verifytoken`,
# `mytoken`), while `pan`, `key`, `phone` and `email` end ordinary words and need a segment of their own.
#
# Three shapes carry a value and all are masked, keeping the name and the route readable:
# - a query pair, `?name=value` (after `?`, `&` or `;`);
# - a quoted pair, `'name': 'value'` or `"name": "value"`, a repr-shaped line;
# - a path token, `/api/v1/public/inbox/catalog/images/<id>/<token>`.
# A payer namespace (`billing_data` and `source_data`, and their `.`/`-` spellings) masks every quoted value the dict it
# carries holds, because the field names inside it are the gateway's to choose.
# Free text that merely names a field is not caught: the mask reads pairs, not prose.
SEPARATOR = re.compile(r'[\[\]._-]')
CAMEL = re.compile(r'(?<=[a-z0-9])(?=[A-Z])')
# A name segment that is a secret by itself.
SECRET_SEGMENTS = frozenset((
    'token', 'signature', 'hmac', 'secret', 'password', 'key', 'pan', 'email', 'phone', 'cvv', 'expiry',
))
# A secret spelled as adjacent segments: the payer's and the card's own field names, and the namespace that holds them.
SECRET_SEGMENT_RUNS = (
    ('first', 'name'), ('last', 'name'), ('card', 'number'), ('billing', 'data'),
)
# A word a name runs its subject into without camelCase or a separator. Only the technical ones: the rest end ordinary
# words, so they are matched on a whole segment.
SECRET_ENDINGS = ('token',)
# Two secret words a query or a form runs together: `api` + `key` and `card` + `pan`.
RUN_TOGETHER_NAMES = frozenset(('apikey', 'cardpan'))
# A payer namespace and the dict it carries, whose every quoted value is payer data whatever the gateway named it.
PAYER_PAYLOAD = re.compile(r'(["\'])((?:billing|source)[._\-]?data)\1(\s*:\s*)\{', re.IGNORECASE)
QUOTED_VALUE = re.compile(r'(:)(\s*)(["\'])([^"\']*)\3')
QUERY_PAIR = re.compile(r'(?<=[?&;])([^=&\s"\']+)=([^&\s"\']+)')
QUOTED_PAIR = re.compile(r'(["\'])([^"\':=\s]{1,64})\1(\s*:\s*)(["\'])([^"\']*)\4')
# A token that is a path segment: the public catalog image route names the item and then its own token.
SECRET_PATH = re.compile(r'(?i)(/api/v1/public/inbox/catalog/images/\d+/)([^/\s"\']+)')
PATH_MASK = r'\1***'


def _segments(name):
    """The segments of a parameter or field name, lowercased, split at its separators and at a camelCase boundary.

    A percent-encoded bracket is decoded first, so `billing_data%5Bfirst_name%5D` names the same field as
    `billing_data[first_name]` and a proxy that flattens the namespace with `.` or `-` still names it.
    """
    return [segment for segment in SEPARATOR.split(CAMEL.sub('_', unquote(name)).lower()) if segment]


def _is_secret_name(name):
    """Whether ``name`` carries a secret, whatever namespace its value lives in."""
    segments = _segments(name)
    if any(
        segment in SECRET_SEGMENTS or segment in RUN_TOGETHER_NAMES or segment.endswith(SECRET_ENDINGS)
        for segment in segments
    ):
        return True
    return any(
        tuple(segments[start:start + len(run)]) == run
        for run in SECRET_SEGMENT_RUNS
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


def _dict_end(text, start):
    """The index of the ``}`` closing the dict that opens before ``start``, or ``len(text)`` when the line is cut off."""
    index, depth = start, 1
    while index < len(text):
        char = text[index]
        if char in '"\'':
            closing = text.find(char, index + 1)
            index = len(text) if closing < 0 else closing + 1
            continue
        depth += {'{': 1, '}': -1}.get(char, 0)
        if not depth:
            return index
        index += 1
    return len(text)


def _mask_payer_payloads(text):
    """Mask every quoted value inside each dict a payer namespace carries: the gateway chooses the names in it."""
    parts, position = [], 0
    for match in PAYER_PAYLOAD.finditer(text):
        if match.start() < position:
            continue
        end = _dict_end(text, match.end())
        parts.append(text[position:match.end()])
        parts.append(QUOTED_VALUE.sub(r'\1\2\3***\3', text[match.end():end]))
        position = end
    parts.append(text[position:])
    return ''.join(parts)


def mask_access_tokens(text):
    """``text`` with every secret query value, quoted pair value and path token replaced by ``***``, route readable."""
    masked = QUOTED_PAIR.sub(_mask_quoted_pair, QUERY_PAIR.sub(_mask_query_pair, text))
    return SECRET_PATH.sub(PATH_MASK, _mask_payer_payloads(masked))
