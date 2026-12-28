# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Strict, non-coercing machine wire and monotonic founding transitions (no ORM or I/O)."""
import re
from datetime import datetime

INVALID_REQUEST = 'invalid founding execution request'
SAFE_INTEGER = 9007199254740991
UUID = re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}')
DIGEST = re.compile(r'[a-f0-9]{64}')
# Shared physical resource formats: tools/shared_saas_lifecycle/effect_schema.py RESOURCE and HOST.
RESOURCE = re.compile(r'[a-z][a-z0-9_]{0,62}')
HOST = re.compile(r'(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*')
UTC = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z')
BINDING_FIELDS = (
    'subscription_id', 'source_revision', 'job_id', 'request_id', 'control_tenant_id', 'attempt_id', 'fence',
    'payload_digest', 'founding_digest', 'database', 'filestore', 'host',
)
STATES = ('issued', 'consumed', 'publishing', 'delivered', 'confirmed', 'closing', 'closed')
ACTIONS = ('issue', 'consume', 'publish', 'deliver', 'confirm', 'status', 'abort', 'close')


def _object(value, keys):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ValueError(INVALID_REQUEST)


def _integer(value):
    if type(value) is not int or not 1 <= value <= SAFE_INTEGER:
        raise ValueError(INVALID_REQUEST)


def _pattern(value, pattern):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(INVALID_REQUEST)


def parse_request(payload, subscription_id):
    """Return a validated exact snake-case request; errors never repeat submitted values."""
    if not isinstance(payload, dict) or payload.get('action') not in ACTIONS:
        raise ValueError(INVALID_REQUEST)
    action = payload['action']
    keys = ['action', 'binding']
    if action != 'issue':
        keys.append('grant')
    if action == 'deliver':
        keys.append('workspace_url')
    if action == 'close':
        keys.append('closure')
    _object(payload, keys)
    binding = payload['binding']
    _object(binding, BINDING_FIELDS)
    for key in ('subscription_id', 'source_revision', 'fence'):
        _integer(binding[key])
    if binding['subscription_id'] != subscription_id:
        raise ValueError(INVALID_REQUEST)
    for key in ('job_id', 'request_id', 'control_tenant_id', 'attempt_id'):
        _pattern(binding[key], UUID)
    for key in ('payload_digest', 'founding_digest'):
        _pattern(binding[key], DIGEST)
    for key in ('database', 'filestore'):
        _pattern(binding[key], RESOURCE)
    _pattern(binding['host'], HOST)
    if action != 'issue':
        grant = payload['grant']
        _object(grant, ('execution_id', 'generation', 'deadline_at'))
        _pattern(grant['execution_id'], UUID)
        _integer(grant['generation'])
        if grant['deadline_at'] is not None:
            _pattern(grant['deadline_at'], UTC)
            datetime.strptime(grant['deadline_at'], '%Y-%m-%dT%H:%M:%SZ')
    if action == 'deliver' and payload['workspace_url'] != f'https://{binding["host"]}':
        raise ValueError(INVALID_REQUEST)
    if action == 'close':
        closure = payload['closure']
        _object(closure, ('host_closed', 'route_disabled', 'receipt_id'))
        if closure['host_closed'] is not True or closure['route_disabled'] is not True:
            raise ValueError(INVALID_REQUEST)
        _pattern(closure['receipt_id'], UUID)
    return payload


def transition(state, action, *, expired=False, terminal=False):
    """``(next state, reason)``. Elapsed time never means stopped; closure works after a cutoff."""
    if state not in STATES or action not in ACTIONS:
        return None, 'refused'
    if action == 'issue':
        return state, None
    if action == 'status':
        if state in ('confirmed', 'closing', 'closed'):
            return state, None
        if terminal:
            return None, 'terminal'
        return (None, 'expired') if expired else (state, None)
    if action == 'confirm' and state == 'confirmed':
        return state, None
    if action == 'abort':
        return (None, 'terminal') if state == 'confirmed' else ('closed' if state == 'closed' else 'closing', None)
    if action == 'close':
        return (state if state == 'closed' else 'closed', None) if state in ('closing', 'closed') else (None, 'conflict')
    if state in ('closing', 'closed', 'confirmed') or terminal:
        return None, 'terminal'
    if expired:
        return None, 'expired'
    expected, target = {'consume': ('issued', 'consumed'), 'publish': ('consumed', 'publishing'), 'deliver': ('publishing', 'delivered'), 'confirm': ('delivered', 'confirmed')}[action]
    return (target, None) if state in (expected, target) else (None, 'conflict')
