# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re

# The requester's booking link, the payer's pay link and every other public tokenised route carry a secret in the request
# line, and werkzeug writes the whole line to its log at info level. A container log, a monitoring tool or a copy of them
# is shared between tenants, so these values must never reach it (#543). The filter is a platform duty, installed for every
# database whether or not the application that owns a route is installed.
#
# A name is secret when one of its own segments is, in any casing and in any namespace: `access_token` on `/book/...` and
# `/pay/...`, the `hub.verify_token` handshake, a gateway's `hmac`, and the card number or the payer's own details
# (`source_data[pan]`, `billing-data[pan]`, `order.billing_data.email`, `phone_number`, ...). A name is split on the
# separators a query, a form or a dict dump uses: `.`, `_`, `-` and a bracket, plain (`billing_data[first_name]`) or
# percent-encoded (`billing_data%5Bfirst_name%5D`). Matching is by whole segment and by a run of segments, never inside a
# word, so `span`, `japan`, `microphone`, `emailbox`, `phonebook`, `monkey` and `key2` stay readable.
#
# Two shapes carry a value and both are masked, keeping the name and the route readable:
# - a query pair, `?name=value` (after `?`, `&` or `;`);
# - a quoted pair, `'name': 'value'` or `"name": "value"`, which is what `pprint` writes for the payload dicts stock logs.
# Free text that merely names a field is not caught: the mask reads pairs, not prose.
SEPARATOR = re.compile(r'%5b|%5d|[\[\]._-]', re.IGNORECASE)
# A name segment that is a secret by itself.
SECRET_SEGMENTS = frozenset((
    'token', 'signature', 'hmac', 'secret', 'password', 'key', 'pan', 'email', 'phone', 'cvv', 'expiry',
))
# A secret spelled as adjacent segments: the payer's and the card's own field names, and the namespace that holds them.
SECRET_SEGMENT_RUNS = (
    ('first', 'name'), ('last', 'name'), ('card', 'number'), ('billing', 'data'),
)
QUERY_PAIR = re.compile(r'(?<=[?&;])([^=&\s"\']+)=([^&\s"\']+)')
QUOTED_PAIR = re.compile(r'(["\'])([^"\':=\s]{1,64})\1(\s*:\s*)(["\'])([^"\']*)\4')
# A token that is a path segment: the public catalog image route names the item and then its own token.
SECRET_PATH = re.compile(r'(?i)(/api/v1/public/inbox/catalog/images/\d+/)([^/\s"\']+)')
PATH_MASK = r'\1***'


def _segments(name):
    """The segments of a parameter or field name, lowercased, with brackets and namespace separators removed."""
    return [segment for segment in SEPARATOR.split(name.lower()) if segment]


def _is_secret_name(name):
    """Whether ``name`` carries a secret, whatever namespace its value lives in."""
    segments = _segments(name)
    if any(segment in SECRET_SEGMENTS for segment in segments):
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


def mask_access_tokens(text):
    """``text`` with every secret query value, quoted pair value and path token replaced by ``***``, route readable."""
    masked = QUOTED_PAIR.sub(_mask_quoted_pair, QUERY_PAIR.sub(_mask_query_pair, text))
    return SECRET_PATH.sub(PATH_MASK, masked)
