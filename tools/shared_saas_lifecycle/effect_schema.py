"""Per-effect request schemas for the effect gate.

The gate forwards the worker's request to a process that is root-equivalent, so the request is validated here, before any
effect module sees it: allowed keys only (nested objects too), exact types, bounded sizes, and a strict full-match pattern for
every identifier. A string reaches the effect only through one of these kinds of check:

- `pattern`: a full-match regular expression, and never a `/`, a backslash, a NUL, or a `.`/`..` path component, so no
  identifier can steer a path, a container name or a docker argument;
- `free_text`: a name, a login, a password, an issuer or a founding profile field (the explicit free-text fields): bounded
  length and no control character; these only ever travel as JSON data into a script or a SQL literal;
- `logo_base64`: the founding logo, canonical base64 of a bounded size;
- `compiler_version`: a bounded ASCII label with at most one slash, carried only as JSON data.

The shapes mirror what the control plane sends (`apps/control-plane/src/shared/odoo-adapter.ts`, `admin-password-runner.ts`,
`tenant-status-runner.ts`, `tenant-deletion-effects-runner.ts`, `packages/commercial-contracts/src/shared/provisioning.ts`). The effects
keep their own, narrower checks; this layer cannot be bypassed because the gate is the only way to start an effect.
"""
from __future__ import annotations

import base64
from datetime import datetime
import ipaddress
import re

MAX_SAFE_INTEGER = 2 ** 53 - 1
MAX_LIST = 1024


class SchemaError(ValueError):
    """Carries no value: a refused request never echoes its content."""


def _path_safe(value):
    return not any(c in value for c in '/\\\x00') and value not in ('.', '..')


def pattern(expression, limit=256):
    compiled = re.compile(expression, re.ASCII)  # \d must not match non-ASCII digits

    def check(value):
        if not isinstance(value, str) or len(value) > limit or not compiled.fullmatch(value) or not _path_safe(value):
            raise SchemaError
        return value
    return check


def free_text(low, high):
    def check(value):
        if (not isinstance(value, str) or not low <= len(value) <= high
                or any(ord(c) < 32 or ord(c) == 127 for c in value)):
            raise SchemaError
        return value
    return check


def secret_text(low, high):
    """A password: any character but NUL, so the policy of the effect decides the rest."""
    def check(value):
        if not isinstance(value, str) or not low <= len(value) <= high or '\x00' in value:
            raise SchemaError
        return value
    return check


def integer(low=0, high=MAX_SAFE_INTEGER):
    def check(value):
        if type(value) is not int or not low <= value <= high:
            raise SchemaError
        return value
    return check


def boolean(value):
    if type(value) is not bool:
        raise SchemaError
    return value


def literal(*allowed):
    def check(value):
        if not any(value == item and type(value) is type(item) for item in allowed):
            raise SchemaError
        return value
    return check


def nullable(inner):
    def check(value):
        return value if value is None else inner(value)
    return check


def either(*alternatives):
    def check(value):
        for alternative in alternatives:
            try:
                return alternative(value)
            except SchemaError:
                continue
        raise SchemaError
    return check


def list_of(inner, high=MAX_LIST, low=0, unique=False):
    def check(value):
        if not isinstance(value, list) or not low <= len(value) <= high:
            raise SchemaError
        for item in value:
            inner(item)
        if unique and len({repr(item) for item in value}) != len(value):
            raise SchemaError
        return value
    return check


def mapping_of(key_check, value_check, high=MAX_LIST):
    def check(value):
        if not isinstance(value, dict) or len(value) > high:
            raise SchemaError
        for key, item in value.items():
            key_check(key)
            value_check(item)
        return value
    return check


def shape(required, optional=None):
    """An object whose keys are exactly `required` plus any of `optional`, each checked by its validator."""
    optional = optional or {}

    def check(value):
        if not isinstance(value, dict) or not set(required) <= set(value) or set(value) - set(required) - set(optional):
            raise SchemaError
        for key, item in value.items():
            (required[key] if key in required else optional[key])(item)
        return value
    return check


# compiler_version is a data-only name/version label (e.g. commercial-compiler/5) serialized to JSON,
# never a path, container name, or docker argument.
_COMPILER_VERSION_PATTERN = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9][A-Za-z0-9._-]*)?', re.ASCII)


def _compiler_version_label(value):
    if not isinstance(value, str) or len(value) > 64 or not _COMPILER_VERSION_PATTERN.fullmatch(value):
        raise SchemaError
    return value


# ---- shared identifiers -------------------------------------------------------------------------------------------

UUID_PATTERN = r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}'
UUID = pattern(UUID_PATTERN, 36)
DIGEST = pattern(r'[a-f0-9]{64}', 64)
RESOURCE = pattern(r'[a-z][a-z0-9_]{0,62}', 63)  # a database or filestore name
SCRATCH_DATABASE = pattern(r'liwan_scratch_[a-f0-9]{32}', 46)
DEMO_DATABASE = pattern(r'liwan_demo_[a-f0-9]{12}', 23)
DEMO_HOST = pattern(r'demo-[a-f0-9]{12}(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?){2,}', 253)
_DEMO_EXPIRES_AT_PATTERN = pattern(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z', 32)


def DEMO_EXPIRES_AT(value):
    _DEMO_EXPIRES_AT_PATTERN(value)
    try:
        datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        raise SchemaError from None
    return value


def email(high):
    def check(value):
        free_text(3, high)(value)
        if value != value.strip() or any(c.isspace() for c in value) or value.count('@') != 1:
            raise SchemaError
        local, domain = value.split('@', 1)
        if not local or not domain or '.' not in domain or domain.startswith('.') or domain.endswith('.') or '..' in domain:
            raise SchemaError
        return value
    return check


def _display_name(value):
    free_text(1, 120)(value)
    if not value.strip():
        raise SchemaError
    return value
TENANT_ID = pattern(r'[a-z][a-z0-9_-]{0,62}', 63)
LABEL = pattern(r'[a-zA-Z0-9._-]{1,100}', 100)
MODULE = pattern(r'[a-z][a-z0-9_]{0,127}', 128)
FEATURE_KEY = pattern(r'[a-z][a-z0-9_.-]{0,127}', 128)
# The routed host: DNS labels of letters, digits and inner hyphens.
HOST = pattern(r'(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*', 253)
DATE = pattern(r'\d{4}-\d{2}-\d{2}', 10)
DATETIME = pattern(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,9})?)?(?:Z|[+-]\d{2}:\d{2})', 40)
COMPILER_VERSION = either(integer(0, MAX_SAFE_INTEGER), _compiler_version_label)
BUSINESS_KEY = pattern(r'\["shared-v1","[a-z][a-z0-9_-]{0,62}","(?:provision|backup|restore)","(?:initial|' + UUID_PATTERN + r')"\]', 200)
FEATURE_VALUE = either(boolean, literal(None), integer())

BINDING = shape({'tenantId': TENANT_ID, 'database': RESOURCE, 'filestore': RESOURCE, 'registryRevision': integer(1)})
TENANT = shape({'database': RESOURCE, 'host': HOST})
FEATURES = mapping_of(FEATURE_KEY, FEATURE_VALUE, 256)
MODULES = list_of(MODULE, 1024, 1, unique=True)
CATALOG = shape({'version': LABEL, 'tier': LABEL, 'sourceSha256': DIGEST})
POLICY = shape({'schema_version': literal(1), 'channel': literal('control_plane'), 'modules': MODULES, 'features': mapping_of(FEATURE_KEY, FEATURE_VALUE, 1024)})
ATTEMPT = {'attemptId': UUID, 'fence': integer()}
FIXED = {'businessKey': BUSINESS_KEY, 'payloadDigest': DIGEST}


def _job(operation, extra=None, optional=None):
    return shape({'schemaVersion': literal(1), 'requestId': UUID, 'binding': BINDING, 'operation': literal(operation), **(extra or {})}, optional)


# ---- one schema per effect ----------------------------------------------------------------------------------------

ADMIN = shape({'name': free_text(1, 256), 'login': free_text(1, 256)})

# What a new workspace is founded with besides its administrator: the team account and the company profile. Only `supportAccount.login`
# reaches a login, and no key names a group, a role or a company. A profile value Odoo refuses is skipped there; what does not fit here
# refuses the request before anything is reserved.
MAX_FOUNDING_LOGO_BYTES = 512 * 1024
MAX_FOUNDING_LOGO_ENCODED = 4 * ((MAX_FOUNDING_LOGO_BYTES + 2) // 3)
# The one request line that may exceed the gate's 64 KiB: it carries the founding logo. It holds every request this schema accepts.
ODOO_EFFECT_MAX_REQUEST = 1024 * 1024


def logo_base64(value):
    """Canonical base64 only, so one logo has one spelling and one digest."""
    if not isinstance(value, str) or not 0 < len(value) <= MAX_FOUNDING_LOGO_ENCODED:
        raise SchemaError
    try:
        raw = base64.b64decode(value, validate=True)
    except ValueError:
        raise SchemaError from None
    if len(raw) > MAX_FOUNDING_LOGO_BYTES or base64.b64encode(raw).decode() != value:
        raise SchemaError
    return value


def _team_login(value):
    email(100)(value)
    if value != value.lower():
        raise SchemaError
    return value


_FOUNDING_PROFILE = {
    **{name: free_text(1, 255) for name in ('legalName', 'taxNumber', 'commercialRegistration', 'street', 'street2', 'city', 'zip',
                                            'phone', 'website')},
    'email': email(255)}
# Every name an effect may report as skipped; `vatRegistered` follows `taxNumber` and is never in the request.
FOUNDING_SKIPPABLE = (*_FOUNDING_PROFILE, 'logo', 'vatRegistered')
_FOUNDING = shape(
    {'supportAccount': shape({'name': _display_name, 'login': _team_login})},
    {'profile': shape({}, _FOUNDING_PROFILE),
     'logo': shape({'contentType': literal('image/png', 'image/jpeg'), 'dataBase64': logo_base64})})


def founding_deadline(value):
    pattern(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z', 20)(value)
    try:
        datetime.strptime(value, '%Y-%m-%dT%H:%M:%SZ')
    except ValueError:
        raise SchemaError from None
    return value


FOUNDING_EXECUTION = shape({
    'binding': shape({'subscription_id': integer(1), 'source_revision': integer(1), 'job_id': UUID,
                      'request_id': UUID, 'control_tenant_id': UUID, 'attempt_id': UUID, 'fence': integer(1),
                      'payload_digest': DIGEST, 'founding_digest': DIGEST, 'database': RESOURCE, 'filestore': RESOURCE, 'host': HOST}),
    'grant': shape({'execution_id': UUID, 'generation': integer(1), 'deadline_at': nullable(founding_deadline)})})


def require_founding_execution(request):
    """Validate the source grant and its exact physical target, without accepting caller-derived authority."""
    proof = request.get('foundingExecution')
    FOUNDING_EXECUTION(proof)
    binding, job = proof['binding'], request['job']
    expected = {'request_id': job['requestId'], 'control_tenant_id': request['controlTenantId'],
                'attempt_id': request['attemptId'], 'fence': request['fence'], 'payload_digest': request['payloadDigest'],
                'founding_digest': job['foundingSha256'], 'database': job['binding']['database'],
                'filestore': job['binding']['filestore'], 'host': request['host']}
    if any(type(binding[key]) is not type(value) or binding[key] != value for key, value in expected.items()):
        raise SchemaError
    return proof


_PROVISION_JOB = _job('provision', {'catalog': CATALOG, 'policy': POLICY}, {'foundingSha256': DIGEST})
_PROVISION = shape(
    {'action': literal('observe', 'apply'), 'businessKey': BUSINESS_KEY, 'payloadDigest': DIGEST, 'admin': ADMIN,
     'companyName': free_text(1, 512), 'host': HOST, 'controlTenantId': UUID,
     'job': _PROVISION_JOB},
    {**ATTEMPT, 'founding': _FOUNDING, 'foundingExecution': FOUNDING_EXECUTION})
_CLOSE_FOUNDING = shape({'action': literal('close_founding'), **FIXED, **ATTEMPT, 'controlTenantId': UUID,
                         'host': HOST, 'job': _PROVISION_JOB, 'foundingExecution': FOUNDING_EXECUTION})


def odoo_effect(request):
    """`founding` and the job's digest of it travel together, and the team account never takes the administrator's login."""
    if isinstance(request, dict) and request.get('action') == 'close_founding':
        _CLOSE_FOUNDING(request)
        require_founding_execution(request)
        return request
    _PROVISION(request)
    cleaned_observation = request['action'] == 'observe' and 'foundingSha256' in request['job'] and 'founding' not in request
    if ('founding' in request) != ('foundingSha256' in request['job']) and not cleaned_observation:
        raise SchemaError
    if 'founding' in request:
        team_login = request['founding']['supportAccount']['login']
        if team_login.casefold() == request['admin']['login'].strip().casefold():
            raise SchemaError
    source_apply = request['action'] == 'apply' and 'foundingSha256' in request['job']
    if source_apply or cleaned_observation:
        require_founding_execution(request)
    elif 'foundingExecution' in request:
        raise SchemaError
    return request


_PROVISION_CLEANUP = shape({'action': literal('clean_up'), **FIXED, **ATTEMPT, 'controlTenantId': UUID, 'host': HOST, 'job': _PROVISION_JOB},
                           {'foundingExecution': FOUNDING_EXECUTION, 'dryRun': boolean})


def provision_cleanup_effect(request):
    """The identity of one failed provision, as its job row holds it; it names nothing to remove but the job's own scratch workspace.

    A founded job carries its execution proof, whose attempt and fence are the request's own, exactly as `close_founding` does."""
    _PROVISION_CLEANUP(request)
    binding = request['job']['binding']
    if SCRATCH_DATABASE(binding['database']) != binding['filestore']:
        raise SchemaError
    if 'foundingSha256' in request['job']:
        require_founding_execution(request)
    elif 'foundingExecution' in request:
        raise SchemaError
    return request


_ACTOR = shape({'issuer': free_text(1, 256), 'actorUid': integer(1)})
_BACKUP_AUTHORITY = shape({'controlTenantId': UUID, 'actor': _ACTOR, 'backupId': UUID}, {'manifestSha256': DIGEST})
_RESTORE_AUTHORITY = shape(
    {'controlTenantId': UUID, 'actor': _ACTOR, 'backupId': UUID, 'approvalId': UUID, 'targetDatabase': SCRATCH_DATABASE,
     'manifestSha256': DIGEST, 'databaseSha256': DIGEST, 'filestoreSha256': DIGEST})
_BACKUP_JOB = _job('backup')
_RESTORE_JOB = _job('restore', {'approvalId': UUID, 'backup': shape(
    {'schemaVersion': literal(1), 'backupId': UUID, 'binding': BINDING, 'databaseSha256': DIGEST, 'filestoreSha256': DIGEST,
     'consistency': literal('verified')})})
_COMMERCIAL = shape({'revisionId': UUID, 'digest': DIGEST})


def odoo_backup(request):
    """The job decides the operation, and the operation decides the authority and the other keys.

    ``reconcile`` is the recovery action, not an operation: it sweeps the plaintext a killed
    attempt left behind (a backup leaves Odoo running), and it carries the same job and authority
    so the effect can name the tenant and the intent it is repairing.
    """
    operation = request.get('job', {}).get('operation') if isinstance(request.get('job'), dict) else None
    if operation == 'backup':
        job, authority, optional = _BACKUP_JOB, _BACKUP_AUTHORITY, {}
    elif operation == 'restore':
        job, authority, optional = _RESTORE_JOB, _RESTORE_AUTHORITY, {'commercial': _COMMERCIAL}
    else:
        raise SchemaError
    return shape({'action': literal('observe', 'apply', 'reconcile'), 'job': job, 'authority': authority, **FIXED},
                 {**optional, **ATTEMPT})(request)


_BRANCHES = shape(
    {'apply': list_of(shape({'branch_id': UUID, 'name': free_text(1, 120)}), 256), 'archive': list_of(UUID, 256)},
    {'restore': list_of(UUID, 256)})
_ENTITLEMENT = shape({'modules': MODULES, 'features': FEATURES, 'digest': DIGEST, 'compiler_version': COMPILER_VERSION})
_RESTORE_BINDING = shape({'requestId': UUID, 'approvalId': UUID, 'backupId': UUID, 'digest': DIGEST, 'manifestSha256': DIGEST})
_SUBSCRIPTION_OPTIONAL = {
    'restore': _RESTORE_BINDING, 'admin_login': free_text(1, 254),
    'commercial_valid_until': nullable(DATE), 'commercial_valid_until_revision': integer(),
    'trial_ends_at': nullable(DATETIME), 'post_trial_features': FEATURES, 'post_trial_modules': list_of(MODULE, 1024, unique=True),
    'post_trial_digest': DIGEST, 'excess_settle': literal(True), 'accept_application_excess': literal(True),
    'recoverable_predecessors': list_of(shape({'revision_id': UUID, 'digest': DIGEST}), 256, 1, unique=True),
    'ai_push': literal(True), 'ai_expected_post_trial_digest': DIGEST,
}
_RECONFIGURE_KEYS = ('order_id', 'operation_id', 'previous_revision_id', 'target_revision_id', 'entitlement', 'branches')
_SUBSCRIPTION = shape(
    {'action': literal('observe', 'reconfigure'), 'tenant': TENANT, **ATTEMPT},
    {**_SUBSCRIPTION_OPTIONAL, 'order_id': UUID, 'operation_id': UUID, 'previous_revision_id': nullable(UUID),
     'target_revision_id': UUID, 'entitlement': _ENTITLEMENT, 'branches': _BRANCHES, 'quiet': literal(True)})


def subscription_effect(request):
    """`reconfigure` carries its whole target; `quiet` (refuse while an effect container runs) belongs to `observe` alone."""
    _SUBSCRIPTION(request)
    if 'quiet' in request and request['action'] != 'observe':
        raise SchemaError
    if request['action'] == 'reconfigure' and not set(_RECONFIGURE_KEYS) <= set(request):
        raise SchemaError
    return request


ADMIN_PASSWORD_EFFECT = shape(
    {'action': literal('set_admin_password'), 'tenant': TENANT,
     'login': free_text(1, 256), 'password': secret_text(1, 256)})

TENANT_STATUS_EFFECT = shape(
    {'action': literal('set_tenant_status'), 'tenant': TENANT,
     'status': literal('active', 'suspended'), 'reason': nullable(literal('non_payment', 'vendor'))})

DROP_STAGES = ('verify', 'stamp_marker', 'drop_database', 'remove_filestore', 'remove_restore_copies', 'purge_local_backups', 'remove_side_files')
TENANT_DROP_EFFECT = shape(
    {'action': literal(*DROP_STAGES), 'planDigest': DIGEST, 'plan': shape(
        {'schemaVersion': literal(1), 'requestId': UUID, 'controlTenantId': UUID, 'tenantId': TENANT_ID, 'database': RESOURCE,
         'filestore': RESOURCE, 'host': HOST, 'customerName': free_text(1, 200), 'controlPlaneDatabase': RESOURCE,
         'restoreCopies': list_of(SCRATCH_DATABASE, unique=True), 'backupIds': list_of(UUID, unique=True)})},
    {'dryRun': boolean})

# Resource names are never in the request: the effect derives them from `tenantId`. `requestId` is the id of one run (a fresh uuid per run).
STORAGE_OPERATIONS = ('ensure', 'verify', 'rotate', 'drop')
TENANT_STORAGE_EFFECT = shape(
    {'schemaVersion': literal(1), 'operation': literal(*STORAGE_OPERATIONS), 'tenantId': TENANT_ID,
     'database': RESOURCE, 'requestId': UUID})

# The company's telephony cell assignment: target cell id/host, isolated SIP domain, and an optional dedicated IPv4
# staticIp (for IP-auth SIP trunks or Option C mode-b exceptions; never loopback or unspecified). `ensure` records it;
# every other operation reads the record already in the effect's state directory. `purge` asks the telephony cell's agent to
# empty the company's state there and always names the company's database (`database`); `dryRun` sends nothing.
CELL_ID = pattern(r'[a-z][a-z0-9-]{0,31}', 32)


def _ipv4_static(value):
    if not isinstance(value, str) or len(value) > 15 or not _path_safe(value):
        raise SchemaError
    try:
        address = ipaddress.IPv4Address(value)
    except ValueError:
        raise SchemaError from None
    if str(address) != value or address.is_loopback or address.is_unspecified:
        raise SchemaError
    return value


TELEPHONY_ALLOCATION = shape({'cellId': CELL_ID, 'cellHost': HOST, 'domain': HOST}, {'staticIp': nullable(_ipv4_static)})
TELEPHONY_OPERATIONS = ('ensure', 'verify', 'suspend', 'resume', 'drop', 'purge')
_TELEPHONY = shape({'schemaVersion': literal(1), 'operation': literal(*TELEPHONY_OPERATIONS),
                    'tenantId': TENANT_ID, 'requestId': UUID}, {'allocation': TELEPHONY_ALLOCATION, 'database': RESOURCE, 'dryRun': boolean})
_TELEPHONY_EXTRA_KEYS = {'ensure': 'allocation', 'purge': 'database'}


def tenant_telephony_effect(request):
    """`ensure` carries its allocation, `purge` its database, every other operation neither; only `purge` has a dry run."""
    _TELEPHONY(request)
    required = _TELEPHONY_EXTRA_KEYS.get(request['operation'])
    if set(request) & {'allocation', 'database'} != ({required} if required else set()) or ('dryRun' in request and request['operation'] != 'purge'):
        raise SchemaError
    return request


# The off-site backup purge of one retired tenant: the registry id whose `<id>/` prefix is emptied, the deletion request it belongs to (the
# gate compares it with the armed entry) and the wait between its two passes. The bucket and the prune key are the gate's own environment, never part of the request.
TENANT_OFFSITE_PURGE_EFFECT = shape(
    {'action': literal('purge'), 'tenantId': TENANT_ID, 'requestId': UUID, 'settleSeconds': integer(0, 3600)}, {'dryRun': boolean})

# The gate's own record that one tenant's deletion may run (`deletion_ledger.py`). `arm` and `status` carry the whole binding the gate
# later compares a destructive request with; `disarm` names the tenant and the request whose entry goes.
_ARM_REQUEST = {'schemaVersion': literal(1), 'tenantId': TENANT_ID, 'requestId': UUID}
_ARM_BINDING = shape({**_ARM_REQUEST, 'operation': literal('arm', 'status'), 'controlTenantId': UUID, 'database': RESOURCE,
                      'offsitePrefix': TENANT_ID})
_DISARM = shape({**_ARM_REQUEST, 'operation': literal('disarm')})


def tenant_deletion_arm_effect(request):
    """`arm` and `status` carry the binding, `disarm` only the tenant and the request."""
    (_DISARM if request.get('operation') == 'disarm' else _ARM_BINDING)(request)
    return request


# One workspace's scheduled capture, run now. The request names the workspace and nothing else: the database, the store and every path
# come from the published registry and the host's own backup settings.
TENANT_BACKUP_EFFECT = shape({'schemaVersion': literal(1), 'tenantId': TENANT_ID, 'requestId': UUID})

# Disposable 24h demo lifecycle, strictly regex-locked to `liwan_demo_<12hex>` and matching `demo-<12hex>.<domain>`.
_DEMO_CLONE = shape(
    {'action': literal('clone'), 'database': DEMO_DATABASE, 'host': DEMO_HOST, 'expires_at': DEMO_EXPIRES_AT},
    {'login': email(254), 'admin_name': _display_name, 'company_name': _display_name},
)
_DEMO_ROTATE = shape({'action': literal('rotate_credentials'), 'database': DEMO_DATABASE})
_DEMO_EXTEND = shape({'action': literal('extend'), 'database': DEMO_DATABASE, 'expires_at': DEMO_EXPIRES_AT})
_DEMO_DROP = shape({'action': literal('drop'), 'database': DEMO_DATABASE})


def demo_effect(request):
    """`clone` binds matching 12-hex database/host and expiry; `rotate_credentials`/`drop` name only the demo database; `extend` adds expiry."""
    action = request.get('action') if isinstance(request, dict) else None
    validator = {'clone': _DEMO_CLONE, 'rotate_credentials': _DEMO_ROTATE, 'extend': _DEMO_EXTEND, 'drop': _DEMO_DROP}.get(action)
    if validator is None:
        raise SchemaError
    validator(request)
    if action == 'clone':
        hex12 = request['database'].removeprefix('liwan_demo_')
        if not request['host'].startswith(f'demo-{hex12}.'):
            raise SchemaError
    return request


SCHEMAS = {
    'odoo_effect': odoo_effect, 'odoo_backup': odoo_backup, 'subscription_effect': subscription_effect,
    'admin_password_effect': ADMIN_PASSWORD_EFFECT, 'tenant_status_effect': TENANT_STATUS_EFFECT,
    'tenant_drop_effect': TENANT_DROP_EFFECT, 'tenant_storage_effect': TENANT_STORAGE_EFFECT,
    'tenant_telephony_effect': tenant_telephony_effect, 'tenant_offsite_purge_effect': TENANT_OFFSITE_PURGE_EFFECT,
    'tenant_deletion_arm_effect': tenant_deletion_arm_effect, 'demo_effect': demo_effect,
    'tenant_backup_effect': TENANT_BACKUP_EFFECT, 'provision_cleanup_effect': provision_cleanup_effect,
}


def validate(effect, request):
    """Returns the request when it fits the effect's schema; raises `SchemaError` otherwise."""
    try:
        SCHEMAS[effect](request)
    except (SchemaError, RecursionError, TypeError, KeyError):
        raise SchemaError from None
    return request
