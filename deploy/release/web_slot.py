"""Pure operator-only plan renderer. No files, daemon, transport, CLI or activation.

The caller must independently qualify the root-owned normalized v30 Compose
model, receiver-verified delivery, exact tenant and prepared inputs. In particular
the prepared Caddyfile must preserve the common guarded/maintenance policy, serve
only that host, and serve the independently checked immutable asset union only
on its scoped _nuxt/_i18n paths. These inputs are prerequisites, not attestations
this pure function can establish. The plan contains secrets in memory: never log
or return it to a hook. Runtime DNS, XFF and asset probes remain mandatory.
"""
from __future__ import annotations

import copy
import ipaddress
from pathlib import PurePosixPath
import re

from .common import ReleaseError

REFUSED = 'web_slot_refused'
PROJECT = 'liwan-staging-web'
NAMES = {'proxy': 'internal-web-proxy', 'guard': 'internal-web-guard', 'web': 'internal-web-ui',
         'recovery': 'internal-web-recovery'}
BASE_ROLES = {'proxy': 'proxy', 'guard': 'guard', 'web': 'web', 'recovery': 'proxy'}
RFC1918 = tuple(ipaddress.IPv4Network(value) for value in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))
SERVICE_FIELDS = {'image', 'restart', 'mem_limit', 'memswap_limit', 'logging', 'environment',
                  'cap_drop', 'cap_add', 'read_only', 'tmpfs', 'volumes', 'healthcheck', 'expose',
                  'security_opt', 'user', 'init', 'stop_grace_period', 'ulimits', 'pids_limit',
                  'oom_score_adj', 'command', 'entrypoint'}


def _require(condition):
    if not condition:
        raise ReleaseError(REFUSED, 2)


def _path(value):
    _require(type(value) is str and value.startswith('/') and value != '/'
             and not value.startswith('//') and '\x00' not in value
             and str(PurePosixPath(value)) == value and '..' not in PurePosixPath(value).parts)
    return value


def _bind(source, target):
    return {'type': 'bind', 'source': _path(source), 'target': _path(target),
            'read_only': True, 'bind': {'create_host_path': False}}


def render_plan(baseline, *, verified_delivery, tenant_host, prepared):
    """Return a detached normalized Compose plan after operator qualification.

    ``prepared`` is independently root-qualified; it binds host, unused private
    subnet/exact gateway, a policy-equivalent Caddyfile and immutable-only union.
    ``verified_delivery`` comes from the held staging admission, never caller JSON.
    No returned value grants approval or replaces the activation driver's checks.
    """
    _require(type(prepared) is dict and set(prepared) ==
             {'host', 'subnet', 'gateway', 'caddyFile', 'retainedAssets'})
    # Same DNS-label bounds and reserved labels as staging admission, with the
    # operator slot's stricter unambiguous slug spelling.
    _require(type(tenant_host) is str and re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.stg\.liwanos\.com', tenant_host)
             and prepared['host'] == tenant_host and '--' not in tenant_host
             and tenant_host.split('.')[0] not in {'app', 'admin', 'restore', 'demo'}
             and not tenant_host.startswith(('demo-', 'r-')))
    _require(type(prepared['subnet']) is str and type(prepared['gateway']) is str)
    try:
        subnet = ipaddress.IPv4Network(prepared['subnet'], strict=True)
        gateway = ipaddress.IPv4Interface(prepared['gateway'])
    except (ValueError, TypeError, KeyError):
        raise ReleaseError(REFUSED, 2) from None
    _require(any(subnet.subnet_of(block) for block in RFC1918)
             and str(subnet) == prepared['subnet'] and subnet.prefixlen == 24
             and gateway.network.prefixlen == 32 and gateway.ip in subnet
             and gateway.ip not in (subnet.network_address, subnet.broadcast_address)
             and str(gateway) == prepared['gateway'])
    _require(type(verified_delivery) is dict and type(verified_delivery.get('images')) is dict)
    image = verified_delivery['images'].get('linux/amd64')
    _require(type(image) is str and re.fullmatch(r'ghcr\.io/tariiq222/liwan-web@sha256:[a-f0-9]{64}', image))
    _require(type(baseline) is dict and type(baseline.get('services')) is dict
             and type(baseline.get('networks')) is dict)
    services = {}
    for role in ('proxy', 'guard', 'web'):
        name = NAMES[role]
        original = baseline['services'].get(role)
        _require(type(original) is dict and original.get('read_only') is True
                 and original.get('cap_drop') == ['ALL'] and original.get('mem_limit')
                 and type(original.get('environment')) is dict
                 and type(original.get('image')) is str
                 and re.search(r'@sha256:[a-f0-9]{64}$', original['image']))
        _require(not any(original.get(field) for field in ('privileged', 'network_mode', 'pid', 'ipc',
                     'devices', 'volumes_from', 'links', 'external_links', 'container_name', 'secrets', 'configs')))
        service = {key: copy.deepcopy(value) for key, value in original.items() if key in SERVICE_FIELDS}
        mounts = []
        for mount in service.get('volumes', []):
            _require(type(mount) is dict and type(mount.get('target')) is str)
            target = mount['target']
            if target == '/data' and role == 'proxy':
                continue
            if target in ('/etc/liwan-restore', '/etc/liwan-demo') or target.startswith('/etc/caddy/commercial/'):
                continue
            if role == 'proxy' and target == '/etc/caddy/Caddyfile':
                continue
            _require(mount.get('type') == 'bind' and mount.get('read_only') is True)
            mounts.append(_bind(mount['source'], target))
        service['volumes'] = mounts
        service['networks'] = {}
        services[name] = service
    proxy, guard, web = (services[NAMES[role]] for role in ('proxy', 'guard', 'web'))
    proxy['ports'] = [{'target': 80, 'published': '18181', 'host_ip': '127.0.0.1', 'protocol': 'tcp'}]
    proxy['volumes'] += [_bind(prepared['caddyFile'], '/etc/caddy/Caddyfile'),
                         _bind(prepared['retainedAssets'], '/srv/liwan-retained-assets')]
    proxy['tmpfs'] = list(proxy.get('tmpfs', [])) + ['/data:uid=10002,gid=10002']
    proxy['environment'] = {key: value for key, value in proxy['environment'].items()
                            if key in ('GOMEMLIMIT',)}
    proxy['environment'].update(DOMAIN='http://' + tenant_host, LIWAN_AUTO_HTTPS='off',
                                LIWAN_SITE_SCHEME='http://', LIWAN_TRUSTED_PROXIES=str(gateway))
    for service in (guard, web):
        service['environment'] = {key: value for key, value in service['environment'].items()
            if not key.startswith(('LIWAN_RESTORE_', 'LIWAN_DEMO_', 'NUXT_DEMO_', 'LIWAN_PROSPECT_',
                                   'LIWAN_GUARD_RESTORE_'))}
    web['image'] = image
    web['platform'] = 'linux/amd64'
    web['environment']['NUXT_ODOO_URL'] = 'http://internal-web-guard:8080'
    guard['environment']['LIWAN_GUARD_WEB_URL'] = 'http://internal-web-ui:3000'
    proxy['networks'] = {'ingress': {}}
    guard['networks'] = {'ingress': {'aliases': ['guard']}, 'ui': {'aliases': ['guard']}}
    web['networks'] = {'ui': {'aliases': ['web']}}
    edge = baseline['networks'].get('edge')
    trust = baseline['services']['proxy']['environment'].get('LIWAN_TRUSTED_PROXIES')
    _require(type(edge) is dict and type(trust) is str
             and 'edge' in baseline['services']['proxy'].get('networks', {})
             and 'edge' in baseline['services']['guard'].get('networks', {}))
    try:
        edge_config = edge['ipam']['config']
        _require(type(edge_config) is list and len(edge_config) == 1)
        edge_subnet = ipaddress.IPv4Network(edge_config[0]['subnet'], strict=True)
        edge_gateway = ipaddress.IPv4Interface(trust)
    except (ValueError, TypeError, KeyError):
        raise ReleaseError(REFUSED, 2) from None
    _require(str(edge_subnet) == edge_config[0]['subnet']
             and any(edge_subnet.subnet_of(block) for block in RFC1918)
             and edge_gateway.network.prefixlen == 32 and str(edge_gateway) == trust
             and edge_gateway.ip in edge_subnet
             and edge_gateway.ip not in (edge_subnet.network_address, edge_subnet.broadcast_address)
             and edge_config[0].get('gateway', str(edge_gateway.ip)) == str(edge_gateway.ip)
             and not subnet.overlaps(edge_subnet))
    recovery = copy.deepcopy(proxy)
    recovery['environment']['LIWAN_TRUSTED_PROXIES'] = trust
    recovery['ports'][0]['published'] = '18182'
    recovery['networks'] = {'edge': {}}
    services[NAMES['recovery']] = recovery
    networks = {'ingress': {'internal': True, 'ipam': {'config': [{'subnet': str(subnet), 'gateway': str(gateway.ip)}]}},
                'ui': {'internal': True}}
    external = [('guard', 'guard_odoo'), ('proxy', 'edge')]
    for name in ('commercial_control', 'web_egress'):
        if name in baseline['services']['web'].get('networks', {}):
            external.append(('web', name))
    if web['environment'].get('NUXT_AI_SERVICE_URL'):
        _require('guard_web' in baseline['services']['web'].get('networks', {}))
        external.append(('web', 'guard_web'))
    seen = set()
    for role, key in external:
        model = baseline['networks'].get(key)
        _require(key in baseline['services'][role].get('networks', {})
                 and type(model) is dict and type(model.get('name')) is str
                 and re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}', model['name'])
                 and model['name'] not in seen and not model['name'].startswith(PROJECT))
        seen.add(model['name'])
        networks[key] = {'external': True, 'name': model['name']}
        if key != 'edge':
            services[NAMES[role]]['networks'][key] = {}
    return {'name': PROJECT, 'services': services, 'networks': networks}
