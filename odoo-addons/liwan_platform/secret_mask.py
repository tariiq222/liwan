# Part of Odoo. See LICENSE file for full copyright and licensing details.
import re

# The requester's booking link, the payer's pay link and every other public tokenised route carry a secret in the request
# line, and werkzeug writes the whole line to its log at info level. A container log, a monitoring tool or a copy of them
# is shared between tenants, so these values must never reach it (#543). The filter is a platform duty, installed for every
# database whether or not the application that owns a route is installed.
#
# A query parameter is a secret when its name carries one, whatever namespace or gateway it belongs to: `access_token` on
# `/book/...` and `/pay/...`, the `hub.verify_token` handshake, a gateway's `hmac`, and the card number or the payer's own
# details a gateway sends back (`source_data.pan`, `billing_data[email]`, `billing_data[phone]`, ...). Matching is by
# suffix and by namespace, never by substring, so `company`, `panorama`, `emailbox` and `phonebook` stay readable.
#
# A parameter name is spelled with its own characters, a `.`/`_` namespace separator, and a bracket or its percent-encoded
# form (`billing_data[email]` and `billing_data%5Bemail%5D` are one token), so the namespace is matched on the whole name.
# The gateway's own namespace is indexed in the form it sends, and a proxy that flattens it with a separator instead
# (`billing_data[email]`, `billing.data[email]`, `billing_data.email`) still names the same payer field.
QUERY_NAME_CHARS = r'[a-z0-9_.%\-\[\]]'
SECRET_QUERY = re.compile(
    rf'(?i)(?<=[?&;])({QUERY_NAME_CHARS}*(?:token|signature|hmac|secret|password|pan|email|phone)'
    rf'|api_?key|key'
    rf'|billing[._]?data(?:%5b|\[|[._]){QUERY_NAME_CHARS}*)=([^&\s"\']+)',
)
# A token that is a path segment: the public catalog image route names the item and then its own token.
SECRET_PATH = re.compile(r'(?i)(/api/v1/public/inbox/catalog/images/\d+/)([^/\s"\']+)')
QUERY_MASK = r'\1=***'
PATH_MASK = r'\1***'


def mask_access_tokens(text):
    """``text`` with every secret query value and path token replaced by ``***``, so the route stays readable."""
    return SECRET_PATH.sub(PATH_MASK, SECRET_QUERY.sub(QUERY_MASK, text))
