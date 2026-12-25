# Part of Odoo. See LICENSE file for full copyright and licensing details.
import functools
import json
import os
import re
from contextlib import closing, contextmanager
from pathlib import Path

from odoo.fields import Command
from odoo.tests import HttpCase, new_test_user
from odoo.tests.common import HOST, Opener

from odoo.addons.liwan_api.models.ai_agent_registry import AI_SERVICE_FEATURE
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

# A test-only boolean feature for shared-service tests that must not depend on
# an application being installed. liwan_platform owns it, so it counts as
# installed wherever the test runs.
PROBE_FEATURE = 'test_probe.enabled'


def register_probe_feature(case, key=PROBE_FEATURE):
    """Add ``key`` to the feature registry for the length of one test."""
    env = case.env
    profile = env.ref('liwan_platform.tenant_profile')
    # Initialise the tenant before the registry grows: the one-shot legacy
    # policy validates the complete feature set and does not know the probe.
    profile._liwan_initialize_legacy_policy(env['liwan.feature.registry']._liwan_installed_module_ids())
    registry = type(env['liwan.feature.registry'])
    definitions = registry._liwan_feature_definitions
    probe = {'key': key, 'type': 'boolean', 'owner': 'liwan_platform', 'module': 'liwan_platform'}
    case.patch(registry, '_liwan_feature_definitions', lambda model: (*definitions(model), probe))


def _linked_features(env, key, enabled):
    """KEY plus what must switch with it: everything it needs when it opens, everything that needs it when it closes."""
    needs = {
        name: {item.get('parent'), *item.get('requires', ())}
        for name, item in env['liwan.feature.registry']._liwan_feature_map().items()
    }
    linked, pending = set(), [key]
    while pending:
        current = pending.pop()
        if current is None or current in linked:
            continue
        linked.add(current)
        pending.extend(needs.get(current, ()) if enabled else [name for name in needs if current in needs[name]])
    return linked


def set_probe_feature(case, key=PROBE_FEATURE, enabled=True, retained=False):
    """Switch a registered feature with its linked ones; ``retained`` keeps its reads open while it is off."""
    profile = case.env.ref('liwan_platform.tenant_profile')
    kept = [item for item in (profile.retained_read_features or []) if item != key]
    profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({
        'features': {**(profile.features or {}), **dict.fromkeys(_linked_features(case.env, key, enabled), enabled)},
        'retained_read_features': [*kept, key] if retained else kept,
    })


FIXTURE_DIR_ENV = 'LIWAN_CONTRACT_FIXTURES'
FIXTURE_MANIFEST = Path(__file__).resolve().parents[3] / 'packages' / 'contracts' / 'fixtures' / 'manifest.json'
DATETIME_PREFIX = re.compile(r'^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}')
ROUTE_PLACEHOLDER = re.compile(r'\\\{\w+\\\}')  # an escaped {name} in a manifest route
_recorded_ranks = {}


def _normalize_fixture(body):
    """Renumber positive ids by first appearance and pin the digits of timestamps.

    Separators and suffixes are kept as they are, so a malformed timestamp still fails its schema.
    """
    ids = {}

    def walk(value, key=None):
        if isinstance(value, dict):
            return {k: walk(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [walk(v, key) for v in value]
        if key == 'id' and isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return ids.setdefault(value, len(ids) + 1)
        if isinstance(value, str) and DATETIME_PREFIX.match(value):
            return '2026-01-01' + value[10] + '00:00:00' + value[19:]
        return value

    return walk(body)


@functools.lru_cache(maxsize=1)
def _fixture_routes():
    """The manifest entries as (method, status, compiled route pattern, name)."""
    entries = json.loads(FIXTURE_MANIFEST.read_text())['fixtures']
    return tuple(
        (entry['method'], entry['status'], re.compile('^' + ROUTE_PLACEHOLDER.sub(r'\\d+', re.escape(entry['route'])) + '$'), entry['name'])
        for entry in entries
    )


def _fixture_name(method, path, status):
    """Manifest fixture name for a response, or None when no manifest entry matches it."""
    route = path.split('?')[0]
    for entry_method, entry_status, pattern, name in _fixture_routes():
        if entry_method == method and entry_status == status and pattern.match(route):
            return name
    return None


def fixture_rank(body):
    """Order of the responses recorded for one fixture: ``(size, serialised text)``, the largest wins.

    The text is exactly what the recorder writes. Comparing it after the size makes the order total, so the
    response kept does not depend on which test ran first or on how fixture addons were split across shards.
    Pure and importing nothing but ``json``: ``tools/contract_fixtures.py`` compiles this function alone
    (this module imports odoo) and merges shard directories with the same rule.
    """
    return len(json.dumps(body)), json.dumps(body, indent=2, sort_keys=True, ensure_ascii=False) + '\n'


def record_contract_fixture(method, path, response):
    """Opt-in recorder (``LIWAN_CONTRACT_FIXTURES=<dir>``): keep the richest response per manifest fixture."""
    directory = os.environ.get(FIXTURE_DIR_ENV)
    name = directory and _fixture_name(method, path, response.status_code)
    if not name:
        return
    rank = fixture_rank(_normalize_fixture(response.json()))
    key = (directory, name)
    if rank <= _recorded_ranks.get(key, (0, '')):
        return
    _recorded_ranks[key] = rank
    target = Path(directory) / f'{name}.json'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(rank[1], encoding='utf-8')


class LiwanApiCase(HttpCase):
    """Shared HTTP fixture: the base liwan employee role plus a JSON ``api()`` helper.

    Holds nothing pillar-specific — a pillar addon subclasses this and adds
    its own records (see ``liwan_pmo/tests/common.py``) so the pillars never
    write to this file.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        profile = cls.env.ref('liwan_platform.tenant_profile', raise_if_not_found=False)
        if profile:
            profile._liwan_initialize_legacy_policy(
                cls.env['liwan.feature.registry']._liwan_installed_module_ids(),
            )
        cls.employee = new_test_user(cls.env, login='api_emp', password='api_emp_pass_123',
                                     name='Sara', groups='liwan_core.group_employee')

    def api(self, method, path, json=None, timeout=None):
        headers = {'Content-Type': 'application/json'}
        kwargs = {} if timeout is None else {'timeout': timeout}
        response = self.url_open(path, json=json, headers=headers, method=method, **kwargs)
        record_contract_fixture(method, path, response)
        return response


class CompanyIsolationCase(LiwanApiCase):
    """Company matrix for request-scoped isolation: parent P, branches P1/P2,
    independent C.

    ``iso_user`` holds the built-in employee role in all four companies, so any
    visibility difference comes from the request's pinned company set, never
    from a missing assignment. Branches are linked through ``res.company.parent_id``
    (the same link ``liwan_platform`` creates for tenant branches), which is
    what ``child_of`` walks.
    """

    NOT_FOUND_ID = 999999999

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Company = cls.env['res.company'].sudo()
        cls.company_p = Company.create({'name': 'Isolation P'})
        cls.company_p1 = Company.create({'name': 'Isolation P1', 'parent_id': cls.company_p.id})
        cls.company_p2 = Company.create({'name': 'Isolation P2', 'parent_id': cls.company_p.id})
        cls.company_c = Company.create({'name': 'Isolation C'})
        # company_id pins the current company into the new set: base's
        # _check_user_company requires company_id to stay inside company_ids,
        # and the default (main) company is not part of the isolation matrix.
        cls.iso_user = new_test_user(cls.env, login='iso_emp', password='iso_emp_pass_123',
                                     name='Iso', groups='liwan_core.group_employee',
                                     company_id=cls.company_p.id)
        # Membership first: the assignment constraint requires the company to be
        # in the user's own company_ids.
        cls.iso_user.company_ids = [(6, 0, [
            cls.company_p.id, cls.company_p1.id, cls.company_p2.id, cls.company_c.id])]
        role = cls.env.ref('liwan_core.role_employee')
        Assignment = cls.env['liwan.access.assignment'].sudo()
        for company in (cls.company_p, cls.company_p1, cls.company_p2, cls.company_c):
            Assignment.create({'user_id': cls.iso_user.id, 'role_id': role.id, 'company_id': company.id})

    def env_in(self, company):
        """Authenticate iso_user with `company` as the server-side current company."""
        self.iso_user.company_id = company.id
        self.authenticate('iso_emp', 'iso_emp_pass_123')

    def api_forged(self, method, path, hidden_id, json=None):
        """One plain call plus the three forgery vectors for `hidden_id`.

        Returns the list of responses: plain, cids cookie, cids query and a
        body carrying allowed_company_ids naming the hidden company first.
        """
        current = self.iso_user.company_id.id
        forged = f'{hidden_id}-{current}'
        self.opener.cookies.set('cids', forged, domain=HOST, path='/')
        try:
            responses = [self.api(method, path, json=json)]
            responses.append(self.api(method, f'{path}{"&" if "?" in path else "?"}cids={hidden_id},{current}'))
            body = dict(json or {})
            body['context'] = {'allowed_company_ids': [hidden_id, current]}
            responses.append(self.api(method, path, json=body))
        finally:
            self.opener.cookies.clear(domain=HOST, path='/', name='cids')
        return responses

    def assertVisible(self, path):
        response = self.api('GET', path)
        self.assertEqual(response.status_code, 200, f'{path} must be visible: {response.text[:200]}')
        return response

    def assertHidden(self, path):
        """404 byte-identical to the route's own not-found response."""
        response = self.api('GET', path)
        stem, _, query = path.partition('?')
        missing = re.sub(r'(\d+)(?!.*\d)', str(self.NOT_FOUND_ID), stem)
        reference = self.api('GET', f'{missing}?{query}' if query else missing)
        self.assertEqual(response.status_code, 404, f'{path} must be hidden: {response.text[:200]}')
        self.assertEqual(response.content, reference.content,
                         f'{path} 404 must be byte-identical to not-found')
        return response

    def assertHiddenEveryWay(self, method, path, hidden_id, json=None):
        for response in self.api_forged(method, path, hidden_id, json=json):
            self.assertEqual(response.status_code, 404,
                             f'{path} must stay hidden under forgery: {response.text[:200]}')
        return self.assertHidden(path)


# Route-pattern registries backing the discovery test in
# test_company_isolation.py: every GET /api/v1 record route must be either
# covered by an isolation case or exempted with an explicit reason.
ISOLATION_COVERED_ROUTES: dict[str, str] = {}
ISOLATION_NOT_APPLICABLE: dict[str, str] = {}


def cover_isolation_routes(patterns, source):
    """Record that `source` exercises the company matrix on these route patterns."""
    for pattern in patterns:
        ISOLATION_COVERED_ROUTES.setdefault(pattern, source)


def exempt_isolation_route(pattern, reason):
    """Record that `pattern` has no company scope (with the reason made explicit)."""
    ISOLATION_NOT_APPLICABLE[pattern] = reason


def route_owner_module(rule):
    """The addon module serving `rule`, e.g. 'odoo.addons.liwan_api.controllers.company'."""
    return getattr(getattr(rule.endpoint, '__func__', rule.endpoint), '__module__', '')


def isolation_route_rules(case, addon):
    """GET /api/v1 record, export and file routes served by `addon`'s controllers (public ones included)."""
    prefix = f'odoo.addons.{addon}.'
    return [
        rule for rule in case.env['ir.http'].routing_map().iter_rules()
        if 'GET' in (rule.methods or {'GET'})
        and rule.rule.startswith('/api/v1/')
        and ('<' in rule.rule or rule.rule.rsplit('/', 1)[-1].startswith('export'))
        and route_owner_module(rule).startswith(prefix)
    ]


def assert_isolation_discovery(case, addon, expected):
    """Fail on a GET record route of `addon` that no isolation case covers or exempts.

    `expected` pins the discovered count so a new route cannot slip in unnoticed.
    """
    rules = isolation_route_rules(case, addon)
    uncovered = sorted(
        rule.rule for rule in rules
        if rule.rule not in ISOLATION_COVERED_ROUTES and rule.rule not in ISOLATION_NOT_APPLICABLE
    )
    case.assertEqual(uncovered, [], f'{addon}: GET record routes without an isolation case or exemption')
    case.assertEqual(
        len(rules), expected,
        f'{addon}: the GET record-route inventory moved; update the expected count and say why in the PR',
    )


PASSWORD = 'working_company_pass_123'
NOT_FOUND_ID = 999999999
ROLES = '/api/v1/admin/roles'
SWITCH = '/api/v1/me/company'


class WorkingCompanyCase(LiwanApiCase):
    """A tenant root with two sibling branches A and B.

    ``roamer`` is homed in A, administers both branches and is a member of both. ``archived_member`` administers A and is
    also a member of a branch that is archived.
    ``plain`` is homed in A and is a member of B and C with no role there; ``outside_branch`` has no member. ``b_user`` is homed in B. ``root_admin`` is homed in the root and belongs to
    no branch.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Company = cls.env['res.company']
        cls.root_company = cls.env.company
        cls.branch_a = Company.create({'name': 'Switch branch A', 'parent_id': cls.root_company.id})
        cls.branch_b = Company.create({'name': 'Switch branch B', 'parent_id': cls.root_company.id})
        cls.branch_c = Company.create({'name': 'Switch branch C', 'parent_id': cls.root_company.id})
        cls.archived_branch = Company.create({'name': 'Switch archived branch', 'parent_id': cls.root_company.id})
        cls.outside_branch = Company.create({'name': 'Switch outside branch', 'parent_id': cls.root_company.id})
        cls.admin_role = cls.env.ref('liwan_core.role_system_admin')
        cls.employee_role = cls.env.ref('liwan_core.role_employee')
        cls.roamer = cls._member('wc_roamer', cls.branch_a, [cls.branch_a, cls.branch_b],
                                 {cls.branch_a: cls.admin_role, cls.branch_b: cls.admin_role})
        cls.archived_member = cls._member('wc_archived_member', cls.branch_a, [cls.branch_a, cls.archived_branch],
                                          {cls.branch_a: cls.admin_role})
        cls.archived_branch.active = False
        cls.plain = cls._member('wc_plain', cls.branch_a, [cls.branch_a, cls.branch_b, cls.branch_c],
                                {cls.branch_a: cls.employee_role})
        cls.b_user = cls._member('wc_b_user', cls.branch_b, [cls.branch_b], {cls.branch_b: cls.employee_role})
        cls.root_admin = cls._member('wc_root_admin', cls.root_company, [cls.root_company],
                                     {cls.root_company: cls.admin_role})

    @classmethod
    def _member(cls, login, home, companies, roles, groups='liwan_core.group_employee'):
        user = new_test_user(
            cls.env, login=login, password=PASSWORD, name=login, groups=groups,
            company_id=home.id, company_ids=[Command.set([company.id for company in companies])],
        )
        for company, role in roles.items():
            cls.env['liwan.access.assignment'].create({'user_id': user.id, 'role_id': role.id, 'company_id': company.id})
        return user

    def sign_in(self, login):
        return self.authenticate(login, PASSWORD)

    def me(self):
        response = self.api('GET', '/api/v1/me')
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def switch(self, company):
        return self.api('POST', SWITCH, {'company_id': company.id})

    def create_role(self, name='Switch role', headers=None):
        payload = {'name': {'ar': name, 'en': None}, 'description': '',
                   'permissions': ['access.users.read', 'access.roles.read']}
        return self.url_open(ROLES, json=payload, headers={'Content-Type': 'application/json', **(headers or {})},
                             method='POST')

    def role_company(self, role_id):
        return self.env['liwan.access.role'].browse(role_id).company_id

    def use_session(self, sid):
        self.opener = Opener(self)
        self.opener.cookies.set('session_id', sid, domain=HOST)


MEMBERSHIPS = '/api/v1/admin/memberships'


class MembershipCase(WorkingCompanyCase):
    """``WorkingCompanyCase`` plus the people a membership operation meets.

    ``b_admin`` and ``a_admin`` administer only their own home branch; ``member`` is homed in A with the employee role
    and belongs to no other company; ``root_plain`` is a root employee with no grant; ``support`` is a vendor support
    account and ``pending`` an invitee who never accepted; ``gone`` is an archived account. ``fresh_branch`` is a branch
    below the root that no one belongs to yet.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # The membership routes take an email address as the login, so every fixture login is one.
        for user in (cls.roamer, cls.archived_member, cls.plain, cls.b_user, cls.root_admin):
            user.login = cls.mail(user.login)
        cls.b_admin = cls._member(cls.mail('mb_b_admin'), cls.branch_b, [cls.branch_b], {cls.branch_b: cls.admin_role})
        cls.a_admin = cls._member(cls.mail('mb_a_admin'), cls.branch_a, [cls.branch_a], {cls.branch_a: cls.admin_role})
        cls.member = cls._member(cls.mail('mb_member'), cls.branch_a, [cls.branch_a], {cls.branch_a: cls.employee_role})
        cls.root_plain = cls._member(cls.mail('mb_root_plain'), cls.root_company, [cls.root_company],
                                     {cls.root_company: cls.employee_role})
        cls.support = cls._member(cls.mail('mb_support'), cls.branch_a, [cls.branch_a], {},
                                  groups='liwan_core.group_employee,liwan_core.group_vendor_support')
        cls.pending = cls._member(cls.mail('mb_pending'), cls.branch_a, [cls.branch_a], {cls.branch_a: cls.employee_role})
        cls.env['liwan.access.service']._liwan_tokens()._liwan_issue(cls.pending, 'invite')
        cls.legacy = cls._member(cls.mail('mb_legacy'), cls.branch_a, [cls.branch_a], {},
                                 groups='liwan_core.group_employee,liwan_core.group_access_admin')
        cls.portal = cls._member(cls.mail('mb_portal'), cls.branch_a, [cls.branch_a], {}, groups='base.group_portal')
        cls.gone = cls._member(cls.mail('mb_gone'), cls.branch_a, [cls.branch_a], {cls.branch_a: cls.employee_role})
        cls.gone.active = False
        cls.fresh_branch = cls.env['res.company'].create({'name': 'Membership fresh branch', 'parent_id': cls.root_company.id})
        cls.other_tree = cls.env['res.company'].create({'name': 'Membership other tree'})

    @staticmethod
    def mail(login):
        """The email address of a fixture login: a short name stands for ``<name>@example.test``."""
        return login if '@' in login else f'{login}@example.test'

    def sign_in(self, login):
        return super().sign_in(self.mail(login))

    def grants(self, company, *roles):
        return [{'role_id': role.id, 'scope': {'kind': 'company', 'id': company.id}} for role in roles]

    def add(self, login, target, *roles, company_id=None, **extra):
        """POST a membership of ``login`` in ``target`` with ``roles``; ``company_id`` names the company in the payload."""
        payload = {'login': self.mail(login), 'assignments': self.grants(target, *roles), **extra}
        if company_id is not None:
            payload['company_id'] = company_id.id if hasattr(company_id, 'id') else company_id
        return self.api('POST', MEMBERSHIPS, payload)

    def grant_only_role(self, *keys):
        """A built-in role that holds the given permissions (``access.users.grant`` and what it needs by default)."""
        keys = keys or ('access.users.grant', 'access.users.read', 'access.roles.read')
        permissions = self.env['liwan.access.permission'].search([('key', 'in', list(keys))])
        return self.env['liwan.access.role'].create({
            'key': 'test_grant_only', 'name_ar': 'Grant only', 'type': 'built_in', 'permission_ids': [(6, 0, permissions.ids)],
        })

    def memberships(self, company_id=None):
        return self.api('GET', MEMBERSHIPS + (f'?company_id={company_id.id}' if company_id else ''))

    def assigned(self, user, company):
        return self.env['liwan.access.assignment'].search([
            ('user_id', '=', user.id), ('company_id', '=', company.id),
        ]).role_id

    @contextmanager
    def undone(self):
        """Run a block and take back what it wrote, caches included (a savepoint alone leaves the ormcache stale)."""
        with closing(self.env.cr.savepoint()):
            yield
        self.env.invalidate_all()
        self.env.registry.clear_cache()

    def at_user_limit(self):
        """Set ``users.limit`` to the seats held now (full seats plus pending invitations): the tenant is exactly full."""
        profile = self.env.ref('liwan_platform.tenant_profile')
        held = self.env['liwan.entitlement.service']._liwan_count_held_seats()
        profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({'features': {**profile.features, 'users.limit': held}})
        return held

    def full_seats(self):
        return self.env['liwan.entitlement.service']._liwan_count_users()

    def set_mode(self, mode):
        """Fixture-only conversion of the tenant between the two commercial modes."""
        source = {'saas': 'control_plane', 'non_saas': 'local_policy'}[mode]
        profile = self.env.ref('liwan_platform.tenant_profile')
        self.env.cr.execute(
            'UPDATE liwan_tenant_profile SET commercial_mode=%s, entitlement_source=%s, valid_until=NULL WHERE id=%s',
            [mode, source, profile.id],
        )
        profile.invalidate_recordset()


def ai_engine_installed(env):
    """Whether liwan_ai, which runs the assistant, is installed; an application's AI registrations work without it."""
    return env['ir.module.module']._get('liwan_ai').state == 'installed'


def skip_without_ai_engine(test, what_was_not_checked):
    """Skip ``test`` when liwan_ai is absent, naming what the run therefore left unchecked."""
    if not ai_engine_installed(test.env):
        test.skipTest(f'liwan_ai is not installed: {what_was_not_checked}')


class AiAgentCase(LiwanApiCase):
    """The shared test of an application's AI agent (spec 2026-11-04 §6.6): ``agent_key`` names the agent under test.

    The agent and its tools pass the registry's validation, and a user without a tool's capability cannot run its route.
    When liwan_ai is installed, the tool also stays out of that user's catalog and appears under its agent once the
    capability is held; without liwan_ai that part is skipped. The application's feature is switched on for the test, so
    the check is about capabilities only.
    """
    agent_key = None

    def _agent_tools(self):
        agent = self.env['liwan.ai.agent.registry']._liwan_ai_agent_map().get(self.agent_key)
        self.assertTrue(agent, f'no agent {self.agent_key}')
        tools = [
            tool for tool in self.env['liwan.ai.tool.registry']._liwan_ai_tool_map().values()
            if tool['owner'] == agent['owner']
        ]
        self.assertTrue(tools, f'agent {self.agent_key} declares no tool')
        # The AI service's own feature exists only with liwan_ai; every other key is switched on, so a mistyped one fails loudly.
        if agent['feature_key'] != AI_SERVICE_FEATURE or ai_engine_installed(self.env):
            profile = self.env.ref('liwan_platform.tenant_profile')
            profile.sudo().with_context(**{OPERATOR_CONTEXT: True}).write({
                'features': {**(profile.features or {}), agent['feature_key']: True},
            })
        return tools

    def _catalog(self):
        response = self.api('GET', '/api/v1/ai/tools')
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def _assert_routes_refused(self, tools):
        for tool in tools:
            if tool['kind'] != 'read' or '{' in tool['route']['path']:
                continue
            constants = {key: value for key, value in (tool['input_map'].get('query') or {}).items() if not str(value).startswith('$')}
            query = '&'.join(f'{key}={value}' for key, value in constants.items())
            response = self.api('GET', tool['route']['path'] + (f'?{query}' if query else ''))
            self.assertEqual(response.status_code, 403, f"{tool['name']}: {response.text}")

    def assert_agent_follows_capabilities(self):
        tools = self._agent_tools()
        names = {tool['name'] for tool in tools}
        capabilities = {tool['capability'] for tool in tools}
        ai_installed = ai_engine_installed(self.env)
        if ai_installed:
            self.employee.write({'group_ids': [Command.link(self.env.ref('liwan_ai.group_cap_ai_use').id)]})
        access = type(self.env['liwan.access.service'])
        original = access._liwan_has_capability
        granted = {'value': False}

        def has_capability(model, user, key, record=None, company=None):
            if key in capabilities and user == self.employee:
                return granted['value']
            return original(model, user, key, record=record, company=company)

        self.patch(access, '_liwan_has_capability', has_capability)
        self.authenticate('api_emp', 'api_emp_pass_123')
        self._assert_routes_refused(tools)
        skip_without_ai_engine(self, 'the registry and the routes were checked, the AI catalog was not')
        self.assertFalse({item['name'] for item in self._catalog()['items']} & names)
        granted['value'] = True
        catalog = self._catalog()
        self.assertTrue(names <= {item['name'] for item in catalog['items']})
        self.assertIn(self.agent_key, [item['key'] for item in catalog['agents']])
