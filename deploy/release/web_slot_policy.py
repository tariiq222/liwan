"""Pure operator preparation of the reviewed release-30 internal-host policy.

No parser, template snapshot, filesystem access or hook command. The operator
must set DOMAIN to one qualified ``http://host`` through web_slot.render_plan,
qualify the immutable-only, regular-file retained tree and mount it read-only.
The generated non-secret Caddyfile needs 0644 for proxy uid 10002 inside the
0700 operator directory. Adapt and isolated guard/asset probes are mandatory;
this transformation alone establishes no runtime approval.
"""
from __future__ import annotations

import hashlib
import json

from .common import ReleaseError

SOURCE_SHA256 = '5aed5e6b41b8b89f8b97577e9021b26a44c0fb08ef474e579319321f37c8ad2b'
REFUSED = 'web_slot_policy_refused'

# Same content-name classes as deploy/shared/assets.py, restricted further to
# canonical raw URLs, lowercase extensions and no dot/encoded/empty components.
# A hash-only chunk (Abc_1234.js) is valid; a preceding descriptive stem is not
# required. Stable latest.json, fonts, compressed companions and HTML are absent.
_COMPONENT = r'[A-Za-z0-9_-]+(?:[.][A-Za-z0-9_-]+)*'
_HASH = r'(?:[A-Za-z0-9_-]{8}|[a-f0-9]{10,64})'
IMMUTABLE_PATH = (
    r'^/(?:'
    r'(?:_nuxt|_i18n)/(?:' + _COMPONENT + r'/){0,15}(?:' + _COMPONENT + r'[.])?'
    + _HASH + r'[.](?:js|mjs|css)'
    r'|_nuxt/builds/meta/[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}[.]json'
    r'|_i18n/(?:' + _COMPONENT + r'/){0,15}(?:' + _COMPONENT + r'[.])?'
    + _HASH + r'[.]json'
    r'|_i18n/(?:' + _COMPONENT + r'/){0,14}' + _HASH + r'/(?:'
    + _COMPONENT + r'/){0,14}' + _COMPONENT + r'[.]json'
    r')$'
)

_END = b'\n# Restore hosts,'
_TELEPHONY = b'\t\timport /etc/caddy/telephony/*.caddy\n'
_UPSTREAM_END = b'\t\t\theader_up -X-Liwan-Tenant-Revision\n'


def render_caddyfile(original: bytes) -> bytes:
    """Return the exact-only policy; refuse a changed/unrecognized source.

    Guard refusal/maintenance is 403/503; only an admitted upstream 404 can
    reach the fixed retained store. A 404 carrying Set-Cookie is copied intact.
    Other statuses and missing/noncanonical assets retain the upstream answer.
    Caddy has no no-follow file-server switch: source qualification must exclude
    symlinks, mutable files and concurrent writers before the read-only mount.
    """
    if type(original) is not bytes or hashlib.sha256(original).hexdigest() != SOURCE_SHA256:
        raise ReleaseError(REFUSED, 2)
    if original.count(_END) != 1:
        raise ReleaseError(REFUSED, 2)
    # The source hash binds these three local edits to the complete reviewed
    # policy, preserving every byte of the guard/IP/rate/log/maintenance rules.
    result = original.split(_END, 1)[0].rstrip(b'\n') + b'\n'
    if any(result.count(boundary) != 1 for boundary in (_TELEPHONY, _UPSTREAM_END)):
        raise ReleaseError(REFUSED, 2)
    result = result.replace(_TELEPHONY, b'')
    fallback = '''\t\t\t# Guard authorization and all outer denials have already run.
\t\t\t@retainedMissing status 404
\t\t\thandle_response @retainedMissing {
\t\t\t\t@retainedEligible {
\t\t\t\t\tmethod GET HEAD
\t\t\t\t\texpression `{http.request.orig_uri}.matches(PATH) && {http.reverse_proxy.header.Set-Cookie} == null`
\t\t\t\t\tfile {
\t\t\t\t\t\troot /srv/liwan-retained-assets
\t\t\t\t\t\ttry_files {http.request.orig_uri}
\t\t\t\t\t}
\t\t\t\t}
\t\t\t\thandle @retainedEligible {
\t\t\t\t\troot * /srv/liwan-retained-assets
\t\t\t\t\theader Cache-Control "public, max-age=31536000, immutable"
\t\t\t\t\theader X-Content-Type-Options nosniff
\t\t\t\t\tfile_server
\t\t\t\t}
\t\t\t\thandle {
\t\t\t\t\tcopy_response
\t\t\t\t}
\t\t\t}
'''.replace('PATH', json.dumps(IMMUTABLE_PATH)).encode('ascii')
    return result.replace(_UPSTREAM_END, _UPSTREAM_END + fallback)
