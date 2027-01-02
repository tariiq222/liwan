# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Hosting policy of disposable demos, independent of a visitor's roles or UI choices.

The tenant profile selects this policy; request values and context flags cannot select or bypass it.
The policy only removes authority. Business capabilities still require their ordinary role and record access.
"""
DEMO_VISITOR_XMLID = 'liwan_platform.demo_visitor'
MAX_REQUEST_BYTES = 256 * 1024
READ_METHODS = frozenset({'GET', 'HEAD', 'OPTIONS'})
SENSITIVE_PARTS = frozenset({
    'access', 'admin', 'backup', 'backups', 'bulk', 'credentials', 'endpoints', 'export', 'exports',
    'import', 'imports', 'import-mappings', 'intakes', 'invitation', 'invitations', 'key-scopes', 'keys',
    'oauth', 'pairing', 'portal', 'public', 'secrets', 'share', 'share-link', 'share-links', 'sif',
    'site-components', 'sites', 'wps',
})
OUTWARD_DOMAINS = frozenset({'inbox', 'integrations', 'payments', 'telephony'})


def capability_allowed(key):
    """The subset of existing capabilities a demo may hold; it grants no new capability."""
    parts = key.split('.')
    if parts[0] in {'access', 'settings', 'mail'} or set(parts) & SENSITIVE_PARTS:
        return False
    if parts[-1] in {'config', 'export', 'import', 'send'}:
        return False
    if 'settings' in parts and parts[-1] != 'read':
        return False
    if 'zatca' in parts and parts[-1] != 'read':
        return False
    return not (parts[0] in OUTWARD_DOMAINS and parts[-1] not in {'read', 'read_all', 'use'})


def request_allowed(path, method, *, restricted=True, feature_closed=False, reading=False):
    """Close sensitive routes including routes that rely on ownership instead of a capability."""
    parts = path.strip('/').split('/')
    if parts[:2] != ['api', 'v1']:
        return not path.startswith('/api/commercial/')
    parts = parts[2:]
    if not parts:
        return True
    if parts[0] in {'admin', 'public', 'integration'}:
        return False
    if parts[0] == 'me':
        return (method in READ_METHODS and parts == ['me']) or (method, tuple(parts)) in {
            ('POST', ('me', 'company')), ('PATCH', ('me', 'appearance')),
        }
    if parts[0] == 'auth':
        return parts[-1] in {'device', 'verify', 'channels', 'logout'}
    # An explicitly closed declared feature is already an absolute refusal; preserve its owning gate's response.
    if feature_closed:
        return True
    names = {name for part in parts for name in (part.split('.')[0], *part.split('.')[0].split('-'))}
    protected_names = names & SENSITIVE_PARTS
    if not restricted:
        # Existing OAuth service refuses the demo before a provider call and preserves its documented error.
        protected_names -= {'oauth'}
    if protected_names:
        if restricted or method not in READ_METHODS:
            return False
    if method not in READ_METHODS and not reading:
        if (restricted and 'settings' in parts) or parts[-1] in {'attachments', 'avatar', 'logo'}:
            return False
        if parts[0] == 'hr' and parts[-1] == 'documents':
            return False
        if restricted and not feature_closed:
            if names & {'send', 'sending', 'test-send'} or parts[0] in OUTWARD_DOMAINS or 'zatca' in parts:
                return False
    return True


def route_feature_gate(endpoint):
    """Tenant-only routes explicitly carry None instead of a list of feature keys."""
    return (
        getattr(endpoint, '_liwan_feature_operation', None),
        tuple(getattr(endpoint, '_liwan_feature_keys', None) or ()),
        getattr(endpoint, '_liwan_feature_match', 'all'),
    )


PUBLIC_CALLBACK_ROUTES = frozenset({
    '/api/v1/public/integrations/hooks/<string:provider>/<int:connection_id>/<string:kind>',
    '/api/v1/public/payments/hooks/<string:code>/<string:kind>',
})


def machine_callback(auth, route):
    """Only existing registered machine authorizers/callbacks, whose handlers still validate the proof."""
    return auth in {'inbox_hook', 'integration_key', 'bearer'} or (auth == 'public' and route in PUBLIC_CALLBACK_ROUTES)
