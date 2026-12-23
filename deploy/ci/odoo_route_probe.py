# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Call the parameterless GET /api/v1 routes of some modules on a scratch database; run inside `odoo-bin shell`.

    LIWAN_PROBE_ANSWER=liwan_hr [LIWAN_PROBE_ALSO_ANSWER=liwan_pmo] [LIWAN_PROBE_OFF=liwan_documents] \
      [LIWAN_PROBE_CALM=liwan_pmo] \
      odoo-bin shell -d <scratch db> ... < deploy/ci/odoo_route_probe.py

Every boolean feature of the installed modules is switched on (reads and writes), then every feature owned
by LIWAN_PROBE_OFF is switched off with no retained read. The tenant's own section switches of an installed
application (SECTION_SETTINGS) are switched on too, so a route behind one answers instead of refusing with 403
``module_disabled``. A probe user holding every assignable role of the
company calls, through the real HTTP dispatch (ir.http guard, feature and capability gates):

- the routes of LIWAN_PROBE_ANSWER and LIWAN_PROBE_ALSO_ANSWER modules, which must answer 2xx (or 400/422 for a
  missing query input);
- the routes of LIWAN_PROBE_OFF, which must own at least one boolean feature and must refuse with 403 ``feature_not_included`` (nothing leaks);
- the routes of LIWAN_PROBE_CALM modules, which may refuse but must not fail with a 5xx.

A route with ``auth='integration_key'`` is for a key, never for a session: in each of the three lists above it must
answer the probe user 404, and it never counts as a route that answered 2xx.

With LIWAN_PROBE_ACCOUNTS=1 (the foundation-alone run) the probe user also creates an account with the
foundation contract (name, login, password, assignments: no HR employee), disables and reactivates it; each
step must answer 2xx.

A LIWAN_PROBE_ANSWER module without a single parameterless GET route, or with none answering 2xx, fails the
probe, since it would prove nothing; LIWAN_PROBE_ALSO_ANSWER is for a bridge, which may serve no route of its own. The last
line is ``ROUTE_PROBE_OK`` only when every call met its expectation; the calling stage requires it.
"""
import os
import sys

from werkzeug.test import Client

from odoo import http
from odoo.service import security

from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

PROBE_LOGIN = 'liwan_ci_route_probe'
ACCOUNT_LOGIN = 'liwan-ci-account@example.invalid'
PROBE_MOBILE = '+966500000001'  # a signed-in account without a mobile number is refused on most routes
NEEDS_INPUT = (400, 422)
# Settings models whose ``module_*`` booleans are a tenant's own section switches (403 ``module_disabled`` while off).
SECTION_SETTINGS = ('liwan.finance.settings',)


def modules_from(name):
    return [module for module in os.environ.get(name, '').split(',') if module]


def endpoint_module(endpoint):
    """The addon whose controller code serves the route, following decorator wrappers."""
    current, seen = endpoint, set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        module = getattr(current, '__module__', '') or ''
        if module.startswith('odoo.addons.'):
            return module.split('.')[2]
        current = getattr(current, '__wrapped__', None) or getattr(current, '__func__', None)
    return None


def probed_routes(env, modules):
    """Sorted (module, path, auth) of the parameterless GET /api/v1 routes the modules serve."""
    routes = set()
    for rule in env['ir.http'].routing_map().iter_rules():
        if rule.arguments or not rule.rule.startswith('/api/v1/'):
            continue
        routing = getattr(rule.endpoint, 'routing', None) or {}
        methods = routing.get('methods')
        if methods and 'GET' not in methods:
            continue
        module = endpoint_module(rule.endpoint)
        if module in modules:
            routes.add((module, rule.rule, routing.get('auth')))
    return sorted(routes)


def set_features(env, off_module):
    """All installed boolean features on, the ones off_module owns off and not retained."""
    profile = env.ref('liwan_platform.tenant_profile')
    registry = env['liwan.feature.registry']
    installed = registry._liwan_installed_module_ids()
    profile._liwan_initialize_legacy_policy(installed)
    features = dict(profile.features or {})
    switched_off = []
    for key, definition in registry._liwan_feature_map().items():
        if definition['type'] != 'boolean' or definition['module'] not in installed:
            continue
        features[key] = definition['module'] != off_module
        if not features[key]:
            switched_off.append(key)
    retained = sorted(key for key, value in features.items() if value is True)
    profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({
        'features': features, 'retained_read_features': retained,
    })
    return sorted(switched_off)


def open_sections(env):
    """The section switches of the working company on; the switches written, per settings model."""
    opened = {}
    for name in SECTION_SETTINGS:
        if name not in env:
            continue
        settings = env[name].sudo()._liwan_ensure(env.company)
        switches = sorted(field for field in settings._fields if field.startswith('module_'))
        settings.write(dict.fromkeys(switches, True))
        opened[name] = switches
    return opened


def probe_user(env):
    """A company user holding every active assignable role of the company."""
    company = env.company
    user = env['res.users'].with_context(active_test=False).search([('login', '=', PROBE_LOGIN)])
    if not user:
        user = env['res.users'].with_context(no_reset_password=True).create({
            'name': 'CI route probe', 'login': PROBE_LOGIN,
            'company_id': company.id, 'company_ids': [(6, 0, company.ids)],
            'group_ids': [(4, env.ref('liwan_core.group_employee').id)],
        })
    if not user.liwan_mobile_verified_at:
        # The API refuses an account without a verified mobile; the fixture stamps it as the account screen would.
        user.write({'liwan_mobile': PROBE_MOBILE, 'liwan_mobile_verified_at': env.cr.now()})
    roles = env['liwan.access.role'].search([
        ('active', '=', True), ('assignable', '=', True), ('company_id', 'in', (False, company.id)),
    ])
    held = env['liwan.access.assignment'].search([('user_id', '=', user.id)]).role_id
    env['liwan.access.assignment'].create([
        {'user_id': user.id, 'role_id': role.id, 'company_id': company.id} for role in roles - held
    ])
    return user, roles


def session_cookie(env, user):
    store = http.root.session_store
    session = store.new()
    session.update(http.get_default_session(), db=env.cr.dbname)
    session.uid = user.id
    session.login = user.login
    session.session_token = security.compute_session_token(session, env(user=user.id))
    session.context = dict(env['res.users'].with_user(user).context_get())
    store.save(session)
    return f'session_id={session.sid}'


def verdict(expectation, auth, status, body):
    refused = 'feature_not_included' in body
    if status >= 500:
        return f'server error {status}'
    if auth == 'integration_key':
        return None if status == 404 else f'answered a session {status} instead of 404 on a key-only route'
    # 400/422 is a route that needs a query input the probe does not invent; its own validation answered.
    if expectation == 'answer' and not (200 <= status < 300 or status in NEEDS_INPUT):
        return f'did not answer ({status}{", feature_not_included" if refused else ""})'
    if expectation == 'closed' and not (status == 403 and refused):
        return f'not closed by its switched-off feature ({status})'
    return None


def account_lifecycle(env, client, cookie):
    """Invite, disable and reactivate an account through /api/v1/admin/users; the failures, if any."""
    role = env['liwan.access.role'].search([('key', '=', 'employee')], limit=1)
    create = {
        'name': 'CI account', 'login': ACCOUNT_LOGIN,
        'assignments': [{'role_id': role.id, 'scope': {'kind': 'company', 'id': env.company.id}}],
    }
    steps = [('create', '/api/v1/admin/users', lambda account: create),
             ('disable', '/api/v1/admin/users/{id}/disable', lambda account: {'expected_version': account['version']}),
             ('reactivate', '/api/v1/admin/users/{id}/reactivate',
              lambda account: {'expected_version': account['version']})]
    account = {}
    for action, route, payload in steps:
        path = route.format(id=account.get('id'))
        response = client.post(path, json=payload(account), headers={'Cookie': cookie})
        print(f'account {response.status_code} POST {path}')
        if not 200 <= response.status_code < 300:
            body = response.get_data(as_text=True)
            return [f'account {action} without HR: POST {path} {response.status_code}: {body[:300]}']
        account = response.get_json()
    return []


def run(env):
    off = os.environ.get('LIWAN_PROBE_OFF', '')
    switched_off = set_features(env, off)
    opened = open_sections(env)
    user, roles = probe_user(env)
    env.cr.commit()
    print(f'probe user holds {len(roles)} roles; features switched off for {off or "nothing"}: {switched_off or "none"}')
    print(f'section switches on: {opened or "none"}')
    cookie = session_cookie(env, user)
    client = Client(http.root, use_cookies=False)
    me = client.get('/api/v1/me', headers={'Cookie': cookie})
    if me.status_code != 200:
        print('ROUTE_PROBE_FAILED', f'the probe session is not accepted: GET /api/v1/me {me.status_code}', sep='\n')
        sys.exit(1)
    required = modules_from('LIWAN_PROBE_ANSWER')
    plan = [
        ('answer', required + modules_from('LIWAN_PROBE_ALSO_ANSWER')),
        ('closed', [off] if switched_off else []),
        ('calm', modules_from('LIWAN_PROBE_CALM')),
    ]
    failures = [f'{off}: owns no boolean feature, so switching it off proves nothing'] if off and not switched_off else []
    answered = set()
    for expectation, modules in plan:
        routes = probed_routes(env, set(modules))
        served = {owner for owner, _path, _auth in routes}
        failures += [f'{module}: no parameterless GET /api/v1 route to probe' for module in required
                     if expectation == 'answer' and module not in served]
        for module, path, auth in routes:
            response = client.get(path, headers={'Cookie': cookie, 'Accept': 'application/json'})
            body = response.get_data(as_text=True)
            problem = verdict(expectation, auth, response.status_code, body)
            print(f'{expectation:6} {response.status_code} {module} GET {path}' + (f'  <- {problem}' if problem else ''))
            if problem:
                failures.append(f'{module} GET {path}: {problem}: {body[:300]}')
            elif expectation == 'answer' and 200 <= response.status_code < 300:
                answered.add(module)
    failures += [f'{module}: no route answered 2xx (only input errors)' for module in required if module not in answered]
    if os.environ.get('LIWAN_PROBE_ACCOUNTS') == '1':
        failures += account_lifecycle(env, client, cookie)
    if failures:
        print('ROUTE_PROBE_FAILED', *failures, sep='\n')
        sys.exit(1)
    print('ROUTE_PROBE_OK')


run(env)  # noqa: F821 - `env` is provided by odoo-bin shell
