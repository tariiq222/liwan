# Part of Odoo. See LICENSE file for full copyright and licensing details.
from datetime import timedelta

from odoo.exceptions import AccessError, ValidationError
from odoo.fields import Command
from odoo.http import root
from odoo.tests import new_test_user, tagged
from odoo.tests.common import HOST, Opener
from odoo.tools import mute_logger

from .common import LiwanApiCase
from odoo.addons.liwan_api.controllers.common import (
    DEFAULT_PAGE_LIMIT,
    ApiError,
    parse_positive_int,
)
from odoo.addons.liwan_api.serializers.access import role_user_count, role_user_counts
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT


def assert_secret_absent(case, payload, secret):
    if isinstance(payload, dict):
        forbidden_keys = {'password', 'new_password', 'password_hash'}
        case.assertTrue(forbidden_keys.isdisjoint({str(key).lower() for key in payload}))
        for value in payload.values():
            assert_secret_absent(case, value, secret)
    elif isinstance(payload, list):
        for value in payload:
            assert_secret_absent(case, value, secret)
    else:
        case.assertNotEqual(payload, secret)


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestAccessAdminUsers(LiwanApiCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin = new_test_user(
            cls.env, login='access_api_admin', password='access_api_admin_pass_123',
            groups='liwan_core.group_access_admin',
        )
        cls.role = cls.env.ref('liwan_core.role_employee')

    def _admin(self):
        self.authenticate('access_api_admin', 'access_api_admin_pass_123')

    def _assignments(self):
        return [{'role_id': self.role.id, 'scope': {
            'kind': 'company', 'id': self.env.company.id,
        }}]

    def _create(self, **overrides):
        return self.api('POST', '/api/v1/admin/users', {
            'name': 'Access Target',
            'login': 'access.target@example.com',
            'assignments': self._assignments(),
            **overrides,
        })

    def _assert_stored_password(self, login, original):
        """HttpCase.authenticate patches _check_credentials and cannot prove the hash."""
        user = self.env['res.users'].search([('login', '=', login)], limit=1)
        self.assertTrue(user, 'dedicated account %s was not created' % login)
        self.env.cr.execute('SELECT password FROM res_users WHERE id = %s', [user.id])
        hashed = self.env.cr.fetchone()[0]
        crypt = user._crypt_context()
        self.assertTrue(crypt.verify(original, hashed))
        self.assertFalse(crypt.verify(original.strip(), hashed))
        self.assertFalse(crypt.verify('wrong_password_000', hashed))

    def _issued_link(self, user_id, purpose):
        """Issue a link the way the service does and keep its raw token, which only the email carries."""
        user = self.env['res.users'].with_context(active_test=False).browse(user_id)
        _token, raw = self.env['liwan.account.token'].sudo()._liwan_issue(user, purpose)
        return raw

    def _accept(self, user_id, password='accepted_password_123'):
        return self.api('POST', '/api/v1/public/account/invitation/accept', {
            'token': self._issued_link(user_id, 'invite'), 'password': password,
        })

    def test_user_list_is_capability_gated_and_server_counted(self):
        self.authenticate('api_emp', 'api_emp_pass_123')
        response = self.api('GET', '/api/v1/admin/users')
        self.assertEqual((response.status_code, response.json()['code']), (403, 'forbidden'))
        self._admin()
        response = self.api('GET', '/api/v1/admin/users?limit=20&offset=0')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(set(response.json()), {'items', 'total'})
        filtered = self.api('GET', '/api/v1/admin/users?color=red')
        self.assertEqual((filtered.status_code, filtered.json()['code']), (400, 'unsupported_filter'))
        self.assertEqual(filtered.json()['field'], 'color')

    def test_system_user_is_hidden_from_list_and_detail(self):
        self._admin()
        root_id = self.env.ref('base.user_root').id
        for query in ('', '?status=stopped', '?limit=200'):
            response = self.api('GET', '/api/v1/admin/users' + query)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertNotIn(root_id, [item['id'] for item in response.json()['items']])
        detail = self.api('GET', f'/api/v1/admin/users/{root_id}')
        self.assertEqual((detail.status_code, detail.json()['code']), (404, 'not_found'))

    def test_zero_limit_lists_the_default_page_of_users(self):
        # #468: limit=0 reached search(limit=0), which Odoo treats as unlimited.
        self._admin()
        before = self.api('GET', '/api/v1/admin/users').json()['total']
        new_test_user(
            self.env, login='access_zero_limit_user', groups='base.group_user',
            company_id=self.env.company.id,
        )
        # Share users are excluded from the admin list, so they must not count.
        new_test_user(
            self.env, login='access_zero_limit_portal', groups='base.group_portal',
            company_id=self.env.company.id,
        )
        for index in range(DEFAULT_PAGE_LIMIT):
            new_test_user(
                self.env, login=f'access_zero_limit_{index:03d}', groups='base.group_user',
                company_id=self.env.company.id,
            )
        body = self.api('GET', '/api/v1/admin/users?limit=0').json()
        self.assertEqual(len(body['items']), DEFAULT_PAGE_LIMIT)
        self.assertEqual(body['total'], before + DEFAULT_PAGE_LIMIT + 1)
        # A missing limit is the same default page, not an unbounded list.
        self.assertEqual(len(self.api('GET', '/api/v1/admin/users').json()['items']), DEFAULT_PAGE_LIMIT)

    def test_a_users_reader_role_opens_users_who_hold_roles(self):
        # #173: access.users.read alone could not read the roles of the users it lists.
        Role = self.env['liwan.access.role']
        Permission = self.env['liwan.access.permission']
        with self.assertRaisesRegex(ValidationError, 'missing_dependency: access.users.read requires access.roles.read'):
            Role.create({'name_ar': 'قراءة المستخدمين فقط', 'type': 'custom', 'company_id': self.env.company.id,
                         'permission_ids': [(6, 0, Permission.search([('key', '=', 'access.users.read')]).ids)]})
        reader_role = Role.create({
            'name_ar': 'قراءة المستخدمين', 'type': 'custom', 'company_id': self.env.company.id,
            'permission_ids': [(6, 0, Permission.search([('key', 'in', ['access.users.read', 'access.roles.read'])]).ids)],
        })
        reader = new_test_user(self.env, login='access_users_reader', password='access_users_reader_123', groups='base.group_user')
        service = self.env['liwan.access.service']
        service._liwan_replace_assignments(reader, [{'role_id': reader_role.id, 'company_id': self.env.company.id}])
        service._liwan_replace_assignments(self.employee, [{'role_id': self.role.id, 'company_id': self.env.company.id}])
        self.authenticate('access_users_reader', 'access_users_reader_123')
        listed = self.api('GET', '/api/v1/admin/users?limit=50')
        self.assertEqual(listed.status_code, 200, listed.text)
        detail = self.api('GET', f'/api/v1/admin/users/{self.employee.id}')
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual([item['role']['id'] for item in detail.json()['assignments']], [self.role.id])
        self.assertEqual(detail.json()['allowed_actions'], ['read'])

    def test_create_reset_disable_reactivate_and_old_session(self):
        self._admin()
        response = self._create(login='  Access.Target@Example.com ')
        self.assertEqual(response.status_code, 201, response.text)
        created = response.json()
        self.assertEqual(created['login'], 'access.target@example.com')
        self.assertEqual(created['name'], 'Access Target')
        self.assertEqual([item['role']['id'] for item in created['assignments']], [self.role.id])
        self.assertEqual(created['invitation']['state'], 'pending')
        self.assertIsNone(created['mobile'])
        grants = self.env['liwan.access.audit'].search([
            ('action', '=', 'user.invited'), ('target_id', '=', created['id']),
        ])
        self.assertEqual(len(grants), 1)

        accepted = self._accept(created['id'], 'target_password_123')
        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.assertEqual(accepted.json(), {'login': 'access.target@example.com', 'read_only': False})
        old_session = self.authenticate('access.target@example.com', 'target_password_123')
        root.session_store.save(old_session)
        self._admin()
        detail = self.api('GET', f"/api/v1/admin/users/{created['id']}").json()
        self.assertIsNone(detail['invitation'])
        # Joining sets a password only; the number is saved and verified once the holder signs in.
        self.assertIsNone(detail['mobile'])
        self.assertIn('send_reset_link', detail['allowed_actions'])
        response = self.api('POST', f"/api/v1/admin/users/{created['id']}/reset-link", {
            'expected_version': detail['version'],
        })
        self.assertEqual(response.status_code, 200, response.text)
        changed = response.json()
        reset = self.api('POST', '/api/v1/public/account/password/reset', {
            'token': self._issued_link(created['id'], 'reset'), 'password': 'target_password_456',
        })
        self.assertEqual(reset.status_code, 200, reset.text)

        self.opener = Opener(self)
        self.opener.cookies.set('session_id', old_session.sid, domain=HOST)
        self.assertEqual(self.api('GET', '/api/v1/me').status_code, 401)

        self._admin()
        changed = self.api('GET', f"/api/v1/admin/users/{created['id']}").json()
        stopped = self.api('POST', f"/api/v1/admin/users/{created['id']}/disable", {
            'expected_version': changed['version'],
        })
        self.assertEqual(stopped.status_code, 200, stopped.text)
        self.assertFalse(stopped.json()['active'])
        failed = self.api('POST', f"/api/v1/admin/users/{created['id']}/reactivate", {
            'expected_version': 'stale-version',
        })
        self.assertEqual((failed.status_code, failed.json()['code']), (409, 'conflict'))
        self.env['res.users'].with_context(active_test=False).browse(created['id']).invalidate_recordset(['active'])
        self.assertFalse(self.env['res.users'].with_context(active_test=False).browse(created['id']).active)
        reactivated = self.api('POST', f"/api/v1/admin/users/{created['id']}/reactivate", {
            'expected_version': stopped.json()['version'],
        })
        self.assertEqual(reactivated.status_code, 200, reactivated.text)
        self.assertTrue(reactivated.json()['active'])
        self.assertEqual(reactivated.json()['id'], created['id'])

        listed = self.api('GET', '/api/v1/admin/users?q=access.target')
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual([item['id'] for item in listed.json()['items']], [created['id']])
        self.assertEqual(listed.json()['total'], 1)

    def test_duplicate_login_is_a_conflict_in_any_state_or_company(self):
        self._admin()
        first = self._create()
        self.assertEqual(first.status_code, 201, first.text)
        again = self._create(login='ACCESS.target@example.com')
        self.assertEqual((again.status_code, again.json()['code']), (409, 'account_exists'))
        self.assertEqual(again.json()['field'], 'login')

        self.assertEqual(self._accept(first.json()['id']).status_code, 200)
        self._admin()
        accepted = self.api('GET', f"/api/v1/admin/users/{first.json()['id']}").json()
        stopped = self.api('POST', f"/api/v1/admin/users/{first.json()['id']}/disable", {
            'expected_version': accepted['version'],
        })
        self.assertEqual(stopped.status_code, 200, stopped.text)
        again = self._create()
        self.assertEqual((again.status_code, again.json()['code']), (409, 'account_exists'))

        other_company = self.env['res.company'].create({'name': 'Other Access Company'})
        new_test_user(
            self.env, login='elsewhere@example.com', company_id=other_company.id,
            company_ids=[other_company.id],
        )
        with mute_logger('odoo.sql_db'):
            elsewhere = self._create(login='elsewhere@example.com')
        self.assertEqual((elsewhere.status_code, elsewhere.json()['code']), (409, 'account_exists'))
        self.assertEqual(elsewhere.json()['field'], 'login')

    def test_create_rejects_invalid_bodies_without_writing(self):
        self._admin()
        audit_count = self.env['liwan.access.audit'].search_count([])
        cases = (
            ({'login': 'not-an-email'}, 'login'),
            ({'login': ''}, 'login'),
            ({'login': 7}, 'login'),
            ({'login': None}, 'login'),
            ({'name': '   '}, 'name'),
            ({'name': 7}, 'name'),
            ({'unknown': 1}, 'unknown'),
        )
        for overrides, field in cases:
            response = self._create(**overrides)
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.json()['code'], 'invalid')
            self.assertEqual(response.json()['field'], field)
        missing = self.api('POST', '/api/v1/admin/users', {
            'name': 'Access Target', 'login': 'access.target@example.com',
        })
        self.assertEqual((missing.status_code, missing.json()['field']), (422, 'assignments'))
        failed = self._create(assignments=[{'role_id': 2147483647, 'scope': {
            'kind': 'company', 'id': self.env.company.id,
        }}])
        self.assertEqual((failed.status_code, failed.json()['code']), (422, 'invalid'))
        self.assertFalse(self.env['res.users'].with_context(active_test=False).search([
            ('login', '=', 'access.target@example.com'),
        ]))
        self.assertEqual(self.env['liwan.access.audit'].search_count([]), audit_count)

    def test_grant_capability_creates_a_contact_only_inside_the_account_create(self):
        Partner = self.env['res.partner'].with_user(self.admin)
        with self.assertRaises(AccessError):
            Partner.create({'name': 'Loose Contact', 'email': 'loose.contact@example.com'})
        self._admin()
        role = self.env.ref('liwan_core.role_employee')
        response = self.api('POST', '/api/v1/admin/users', {
            'name': 'Marked Contact', 'login': 'marked.contact@example.com',
            'assignments': [{'role_id': role.id, 'scope': {'kind': 'company', 'id': self.env.company.id}}],
        })
        self.assertEqual(response.status_code, 201, response.text)
        user = self.env['res.users'].browse(response.json()['id'])
        self.assertEqual(user.partner_id.email, 'marked.contact@example.com')
        with self.assertRaises(AccessError):
            Partner.create({'name': 'Loose Contact', 'email': 'loose.contact@example.com'})

    def test_vendor_mutation_is_rejected(self):
        self._admin()
        vendor = new_test_user(self.env, login='access_api_vendor', groups='liwan_core.group_vendor_support')
        detail = self.api('GET', f'/api/v1/admin/users/{vendor.id}')
        self.assertEqual(detail.status_code, 200)
        self.assertTrue(detail.json()['protected'])
        self.assertNotIn('disable', detail.json()['allowed_actions'])

    def test_parse_positive_int_rejects_invalid_shapes_and_keeps_digit_strings(self):
        for value in (
            True, False, 1.0, 1.5, 0, -3, None, [], {}, set(),
            '1.5', '1e2', ' 1', '1 ', '+1', '0x10', '0', '-3', '', '١٢٣',
        ):
            with self.assertRaises(ApiError) as ctx:
                parse_positive_int(value, 'role_id')
            self.assertEqual(ctx.exception.status, 422)
            self.assertEqual(ctx.exception.code, 'invalid')
            self.assertEqual(ctx.exception.field, 'role_id')
        self.assertEqual(parse_positive_int(3, 'role_id'), 3)
        self.assertEqual(parse_positive_int('42', 'role_id'), 42)
        self.assertEqual(parse_positive_int('007', 'role_id'), 7)

    def test_the_account_holder_password_keeps_its_original_whitespace(self):
        self._admin()
        created = self._create(login='padded.accept@example.com')
        self.assertEqual(created.status_code, 201, created.text)
        weak = self._accept(created.json()['id'], password='  12345678901  ')
        self.assertEqual((weak.status_code, weak.json()['code']), (422, 'weak_password'))
        padded = '  padded_accept_pass_123  '
        accepted = self._accept(created.json()['id'], password=padded)
        self.assertEqual(accepted.status_code, 200, accepted.text)
        self._assert_stored_password('padded.accept@example.com', padded)
        self.authenticate('padded.accept@example.com', padded)
        self.assertEqual(self.api('GET', '/api/v1/me').status_code, 200)

        self._admin()
        reset = self.api('POST', '/api/v1/public/account/password/reset', {
            'token': self._issued_link(created.json()['id'], 'reset'), 'password': '  padded_reset_pass_456  ',
        })
        self.assertEqual(reset.status_code, 200, reset.text)
        self._assert_stored_password('padded.accept@example.com', '  padded_reset_pass_456  ')


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestAccessAdminRoles(LiwanApiCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin = new_test_user(
            cls.env, login='roles_api_admin', password='roles_api_admin_pass_123',
            groups='liwan_core.group_access_admin',
        )

    def setUp(self):
        super().setUp()
        self.authenticate('roles_api_admin', 'roles_api_admin_pass_123')

    def test_catalog_is_exact_and_protects_access_changes(self):
        response = self.api('GET', '/api/v1/admin/permissions')
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        installed = {
            module.name for module in self.env['ir.module.module'].search([
                ('name', 'in', ['liwan_hr', 'liwan_document_service', 'liwan_pmo', 'liwan_meetings']),
                ('state', '=', 'installed'),
            ])
        }
        installed_all = {
            module.name for module in self.env['ir.module.module'].search([('state', '=', 'installed')])
        }
        # 13 core capabilities (VAT registration and the subscription among them); HR's two document permissions moved to Documents,
        # leaving 25 for HR (departments, employees, leave, recruitment, shifts,
        # onboarding, offboarding, assets, warnings and insurance), 5 for expenses and custody and 6 for payroll (its four keys, the audit
        # reader of owner decision D-7 and the finance mapping).
        total = (
            13 + 36 * ('liwan_hr' in installed) + 5 * ('liwan_document_service' in installed)
            + 9 * ('liwan_pmo' in installed) + 4 * ('liwan_meetings' in installed)
        )
        # An application added later adds capabilities; today's are exact.
        owners = self.env['liwan.access.service']._liwan_capability_map()
        release = {'liwan_core', 'liwan_hr', 'liwan_document_service', 'liwan_pmo', 'liwan_meetings'}
        items = [item for item in body['items'] if owners[item['key']]['owner'] in release]
        extra = len(body['items']) - len(items)
        self.assertEqual((len(items), body['total'] - extra), (total, total))
        self.assertTrue(all(
            owners[item['key']]['owner'] in installed_all for item in body['items'] if item not in items
        ))
        self.assertEqual(
            {item['key'] for item in body['items'] if item['key'].startswith('meetings.')},
            {'meetings.read', 'meetings.create', 'meetings.manage', 'meetings.settings.manage'} if 'liwan_meetings' in installed else set(),
        )
        self.assertEqual(
            {item['key'] for item in body['items'] if item['key'].startswith('documents.')},
            {
                'documents.items.read', 'documents.items.manage', 'documents.items.archive',
                'documents.access.manage', 'documents.library.manage',
            } if 'liwan_document_service' in installed else set(),
        )
        permission = next(item for item in body['items'] if item['key'] == 'access.users.assign_roles')
        self.assertFalse(permission['custom_role_allowed'])
        self.assertEqual(permission['scopes'], [{'kind': 'company', 'assignable': True}])

    def test_zero_limit_lists_the_default_page_of_roles(self):
        before = self.api('GET', '/api/v1/admin/roles').json()['total']
        self.env['liwan.access.role'].create([
            {'name_ar': f'دور حد الصفر {index:03d}', 'company_id': self.env.company.id}
            for index in range(DEFAULT_PAGE_LIMIT + 1)
        ])
        body = self.api('GET', '/api/v1/admin/roles?limit=0').json()
        self.assertEqual(len(body['items']), DEFAULT_PAGE_LIMIT)
        self.assertEqual(body['total'], before + DEFAULT_PAGE_LIMIT + 1)
        # A missing limit is the same default page, not an unbounded list.
        self.assertEqual(len(self.api('GET', '/api/v1/admin/roles').json()['items']), DEFAULT_PAGE_LIMIT)

    def test_custom_role_lifecycle_version_and_protection(self):
        response = self.api('POST', '/api/v1/admin/roles', {
            'name': {'ar': 'قارئ المستخدمين', 'en': 'User reader'},
            'description': 'Read-only access administration',
            'permissions': ['access.users.read', 'access.roles.read'],
        })
        self.assertEqual(response.status_code, 201, response.text)
        role = response.json()
        stale = self.api('PATCH', f"/api/v1/admin/roles/{role['id']}", {
            'description': 'Changed', 'expected_version': 'stale-version',
        })
        self.assertEqual((stale.status_code, stale.json()['code']), (409, 'conflict'))
        disabled = self.api('POST', f"/api/v1/admin/roles/{role['id']}/disable", {
            'expected_version': role['version'],
        })
        self.assertEqual(disabled.status_code, 200, disabled.text)
        self.assertFalse(disabled.json()['active'])

        forbidden = self.api('POST', '/api/v1/admin/roles', {
            'name': {'ar': 'دور ممنوع', 'en': None}, 'description': 'must fail',
            'permissions': ['access.users.read', 'access.roles.read', 'access.users.assign_roles'],
        })
        self.assertEqual((forbidden.status_code, forbidden.json()['code']), (
            422, 'custom_role_permission_forbidden',
        ))
        built_in = self.env.ref('liwan_core.role_system_admin')
        protected = self.api('PATCH', f'/api/v1/admin/roles/{built_in.id}', {
            'description': 'No',
            'expected_version': self.env['liwan.access.service']._liwan_role_version(built_in),
        })
        self.assertEqual((protected.status_code, protected.json()['code']), (403, 'protected_role'))

    def test_invalid_permission_shapes_do_not_write(self):
        before = self.env['liwan.access.role'].with_context(active_test=False).search_count([])
        for permissions in (
            [{'key': 'access.users.read'}], [None], [1], 'access.users.read',
            {'access.users.read': True},
            ['access.users.read', {'key': 'access.roles.read'}],
        ):
            response = self.api('POST', '/api/v1/admin/roles', {
                'name': {'ar': 'دور شكل خاطئ', 'en': None},
                'description': 'must not write',
                'permissions': permissions,
            })
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.json()['code'], 'invalid')
            self.assertEqual(response.json()['field'], 'permissions')
        self.assertEqual(
            self.env['liwan.access.role'].with_context(active_test=False).search_count([]),
            before,
        )

    def test_role_user_count_is_batched_and_current_company_only(self):
        company_b = self.env['res.company'].create({'name': 'Role count company B'})
        role = self.env.ref('liwan_core.role_employee')
        listed = self.api('GET', '/api/v1/admin/roles?limit=200')
        self.assertEqual(listed.status_code, 200, listed.text)
        before = next(item['user_count'] for item in listed.json()['items'] if item['id'] == role.id)

        user_a = new_test_user(
            self.env, login='role_count_user_a', groups='base.group_user',
            company_id=self.env.company.id,
        )
        user_b = new_test_user(
            self.env, login='role_count_user_b', groups='base.group_user',
            company_id=company_b.id,
        )
        user_b.write({'company_ids': [(6, 0, [company_b.id])]})
        self.env['liwan.access.assignment'].create({
            'user_id': user_a.id, 'role_id': role.id, 'company_id': self.env.company.id,
        })
        self.env['liwan.access.assignment'].create({
            'user_id': user_b.id, 'role_id': role.id, 'company_id': company_b.id,
        })

        other = self.env.ref('liwan_core.role_system_admin')
        counts = role_user_counts(role | other)
        self.assertEqual(counts[role.id], before + 1)
        self.assertEqual(counts[role.id], role_user_count(role))
        self.assertEqual(counts[other.id], role_user_count(other))

        listed = self.api('GET', '/api/v1/admin/roles?limit=200')
        self.assertEqual(listed.status_code, 200, listed.text)
        after = next(item['user_count'] for item in listed.json()['items'] if item['id'] == role.id)
        self.assertEqual(after, before + 1)
        detail = self.api('GET', f'/api/v1/admin/roles/{role.id}')
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()['user_count'], after)


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestAccessListsFollowThePlan(LiwanApiCase):
    """The role and permission lists of a tenant whose plan opens the core applications and customer messages."""

    ROLES = '/api/v1/admin/roles?limit=200'
    CORE_AND_INBOX = ('tasks', 'chat', 'meetings', 'ai', 'payments', 'integrations', 'inbox')
    CLOSED_ROLES = frozenset({
        'hr_manager', 'payroll_manager', 'expense_officer', 'finance_manager', 'healthcare_manager', 'purchase_manager',
        'crm_manager', 'pmo_manager',
    })
    CLOSED_DOMAINS = frozenset({'hr', 'finance', 'healthcare', 'purchase', 'crm', 'pmo'})

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin = new_test_user(
            cls.env, login='plan_lists_admin', password='plan_lists_admin_pass_123',
            groups='liwan_core.group_access_admin',
        )
        cls.tenant_profile = cls.env.ref('liwan_platform.tenant_profile')
        cls.registered = set(cls.env['liwan.feature.registry']._liwan_boolean_keys())

    def setUp(self):
        super().setUp()
        for key in ('inbox.enabled', 'hr.enabled'):
            if key not in self.registered:
                self.skipTest(f'needs the application of {key} installed')
        self.custom = self.env['liwan.access.role'].create({
            'name_ar': 'دور خاص بالموارد البشرية', 'company_id': self.env.company.id,
            'permission_ids': [(6, 0, self.env['liwan.access.permission'].search([('key', '=', 'hr.employees.read')]).ids)],
        })
        self.authenticate('plan_lists_admin', 'plan_lists_admin_pass_123')

    def _write_policy(self, **values):
        self.tenant_profile.with_context(**{OPERATOR_CONTEXT: True}).write(values)

    def _open(self, *domains, modules=()):
        """A plan that always opened the applications of DOMAINS and the MODULES keys, and nothing else."""
        service = self.env['liwan.entitlement.service']
        limits = {key: self.tenant_profile.features[key] for key in ('users.limit', 'storage.limit_mb', 'branches.extra_limit')}
        opened = {key: True for key in (*(f'{domain}.enabled' for domain in domains), *modules) if key in self.registered}
        self._write_policy(
            features=service._liwan_close_unlisted_features({**limits, **opened}), retained_read_features=list(opened),
        )

    def _switch_off(self, domain):
        """The plan drops the application of DOMAIN with its modules, as a package change does: what was on stays readable."""
        dropped = {key: False for key in self.registered if key.startswith(f'{domain}.')}
        self._write_policy(features={**self.tenant_profile.features, **dropped})

    def _roles(self):
        response = self.api('GET', self.ROLES)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body['total'], len(body['items']))
        return {item['key'] for item in body['items']}

    def _permissions(self):
        response = self.api('GET', '/api/v1/admin/permissions')
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body['total'], len(body['items']))
        return body['items']

    def _permission_domains(self):
        return {item['domain'] for item in self._permissions()}

    def test_the_lists_hold_what_the_plan_opens(self):
        everything = self._roles()
        self._open(*self.CORE_AND_INBOX)
        listed = self._roles()
        expected = {
            'system_admin', 'employee', 'inbox_agent', 'inbox_supervisor', 'inbox_manager', self.custom.key,
            *(everything & {'documents_manager', 'operations_manager', 'operations_reviewer'}),
        }
        self.assertLessEqual(expected, listed)
        self.assertFalse(listed & self.CLOSED_ROLES)
        self.assertFalse([key for key in listed if key.startswith(('hr_', 'finance_', 'healthcare_', 'purchase_', 'crm_', 'pmo_'))])
        domains = self._permission_domains()
        self.assertLessEqual({'access', 'settings', 'inbox'}, domains)
        self.assertFalse(domains & self.CLOSED_DOMAINS)

    def test_opening_an_application_lists_its_roles_and_permissions(self):
        self._open(*self.CORE_AND_INBOX)
        self.assertNotIn('hr_manager', self._roles())
        self._open(*self.CORE_AND_INBOX, 'hr')
        self.assertIn('hr_manager', self._roles())
        self.assertIn('hr', self._permission_domains())

    def test_an_application_kept_for_reading_keeps_its_permissions_and_not_its_roles(self):
        self._open(*self.CORE_AND_INBOX, 'hr', modules=('hr.payroll',))
        self._switch_off('hr')
        self.assertIs(self.tenant_profile.features['hr.enabled'], False)
        self.assertLessEqual({'hr.enabled', 'hr.payroll'}, set(self.tenant_profile.retained_read_features))
        keys = {item['key'] for item in self._permissions()}
        self.assertLessEqual({'hr.employees.read', 'hr.payroll.read'}, keys)
        self.assertNotIn('hr_manager', self._roles())
        # Once its reads are closed too, nothing of it can be granted or taken away.
        self._write_policy(retained_read_features=[
            key for key in self.tenant_profile.retained_read_features if not key.startswith('hr.')
        ])
        self.assertNotIn('hr', self._permission_domains())

    def test_a_permission_follows_its_module(self):
        self._open(*self.CORE_AND_INBOX, 'hr')
        keys = {item['key'] for item in self._permissions()}
        self.assertIn('hr.employees.read', keys)
        self.assertFalse([key for key in keys if key.startswith('hr.payroll.')])
        self._open(*self.CORE_AND_INBOX, 'hr', modules=('hr.payroll',))
        self.assertIn('hr.payroll.read', {item['key'] for item in self._permissions()})

    def test_a_permission_named_otherwise_follows_the_module_its_addon_declares(self):
        for permission, *modules in (
            ('hr.custody.manage', 'hr.expenses'),
            ('inbox.templates.manage', 'inbox.whatsapp'),
            ('inbox.orders.manage', 'inbox.catalog'),
            ('crm.leads.import', 'crm.import'),
            ('crm.leads.export', 'crm.export'),
            ('helpdesk.tickets.merge', 'helpdesk.merge'),
            ('telephony.recordings.listen', 'telephony.recording'),
            ('telephony.supervise', 'telephony.queues'),
            # It requires telephony.supervise, so it follows the module of that one too.
            ('telephony.calls.monitor', 'telephony.monitoring', 'telephony.queues'),
        ):
            if not self.registered.issuperset(modules):
                continue
            domain = permission.split('.')[0]
            with self.subTest(permission=permission):
                for closed in modules:
                    self._open(*self.CORE_AND_INBOX, domain, modules=[module for module in modules if module != closed])
                    keys = {item['key'] for item in self._permissions()}
                    self.assertTrue([key for key in keys if key.startswith(f'{domain}.')])
                    self.assertNotIn(permission, keys, f'{closed} is closed')
                self._open(*self.CORE_AND_INBOX, domain, modules=modules)
                self.assertIn(permission, {item['key'] for item in self._permissions()})

    def test_every_listed_permission_can_be_granted_from_the_list(self):
        """Live monitoring requires supervision, which follows another module: a plan may open one and not the other."""
        monitoring, queues = 'telephony.monitoring', 'telephony.queues'
        if not self.registered.issuperset((monitoring, queues)):
            self.skipTest('needs the telephony application installed')
        held = ['telephony.calls.monitor', 'telephony.supervise', 'telephony.use']
        for modules, listed in (((monitoring,), held[2:]), ((queues,), held[1:]), ((monitoring, queues), held)):
            with self.subTest(modules=modules):
                self._open(*self.CORE_AND_INBOX, 'telephony', modules=modules)
                permissions = {item['key']: item['dependencies'] for item in self._permissions()}
                self.assertEqual([key for key in held if key in permissions], listed)
                self.assertFalse({key: needed for key, needed in permissions.items() if not permissions.keys() >= set(needed)})
                # A closed permission of a built-in role does not close the role.
                self.assertIn('telephony_manager', self._roles())
        created = self.api('POST', '/api/v1/admin/roles', {
            'name': {'ar': 'مستمع المكالمات', 'en': None}, 'description': '', 'permissions': held,
        })
        self.assertEqual((created.status_code, created.json().get('closed_permissions')), (201, []), created.text)
        self._open(*self.CORE_AND_INBOX, 'telephony', modules=(monitoring,))
        path = f"/api/v1/admin/roles/{created.json()['id']}"
        role = self.api('GET', path).json()
        self.assertEqual([item['key'] for item in role['closed_permissions']], held[:2])
        saved = self.api('PATCH', path, {'permissions': held[2:], 'expected_version': role['version']})
        self.assertEqual((saved.status_code, saved.json()['closed_permissions']), (200, []), saved.text)

    def test_a_declared_module_is_a_registered_feature_of_the_same_addon(self):
        features = self.env['liwan.feature.registry']._liwan_feature_map()
        declared = [item for item in self.env['liwan.access.service']._liwan_capability_definitions() if item.get('feature')]
        self.assertTrue(declared)
        for item in declared:
            with self.subTest(permission=item['key']):
                feature = features[item['feature']]
                self.assertEqual((feature['type'], feature['owner']), ('boolean', item['owner']))

    def test_a_role_names_the_closed_permissions_it_holds_with_what_they_require(self):
        permissions = self.env['liwan.access.permission'].search([('key', 'in', ('hr.employees.read', 'hr.payroll.read'))])
        self.custom.write({'permission_ids': [Command.set(permissions.ids)]})
        path = f'/api/v1/admin/roles/{self.custom.id}'
        self._open(*self.CORE_AND_INBOX, 'hr', modules=('hr.payroll',))
        self.assertEqual(self.api('GET', path).json()['closed_permissions'], [])
        self._open(*self.CORE_AND_INBOX, 'hr')
        role = self.api('GET', path).json()
        self.assertEqual(role['permissions'], ['hr.employees.read', 'hr.payroll.read'])
        self.assertEqual([(item['key'], item['dependencies']) for item in role['closed_permissions']], [
            ('hr.payroll.read', ['hr.employees.read']),
        ])
        payroll = permissions.filtered(lambda item: item.key == 'hr.payroll.read')
        self.assertEqual(role['closed_permissions'][0]['label'], {'ar': payroll.name_ar, 'en': payroll.name_en or None})
        refused = self.api('PATCH', path, {'permissions': ['hr.payroll.read'], 'expected_version': role['version']})
        self.assertEqual((refused.status_code, refused.json()['code']), (422, 'missing_dependency'), refused.text)
        saved = self.api('PATCH', path, {'permissions': [], 'expected_version': role['version']})
        self.assertEqual((saved.status_code, saved.json()['closed_permissions']), (200, []), saved.text)

    def test_a_role_is_offered_with_the_application_that_owns_it(self):
        """What each plan offers against the gate of the owning addon; the exceptions are named."""
        features = self.env['liwan.feature.registry']._liwan_feature_map()
        gates = {item['owner']: key for key, item in features.items() if key.endswith('.enabled')}
        self.assertEqual(len(gates), len([key for key in features if key.endswith('.enabled')]), 'one gate for each owning addon')
        roles = self.env['liwan.access.role'].with_context(active_test=False).search([('type', '=', 'built_in')])
        owned = {role.key: gates.get(xmlid.split('.')[0]) for role in roles for xmlid in role.get_external_id().values()}
        core = self.CORE_AND_INBOX[:-1]
        hr_modules = [key for key in self.registered if key.startswith('hr.') and key != 'hr.enabled']
        without_payroll = [key for key in hr_modules if key != 'hr.payroll']
        only_payroll = {'payroll_manager'} & set(owned)
        for opened, modules, hidden_in_open in (
            (('inbox',), (), set()),
            (('finance',), (), set()),
            (('hr',), hr_modules, set()),
            (('hr',), without_payroll, only_payroll),
            (('hr', 'finance'), hr_modules, set()),
            (('crm', 'sales'), (), set()),
        ):
            with self.subTest(opened=opened, payroll='hr.payroll' in modules):
                self._open(*core, *opened, modules=modules)
                granted = {f'{domain}.enabled' for domain in (*core, *opened)}
                listed = self._roles() & set(owned)
                self.assertEqual({key for key, gate in owned.items() if gate in granted and key not in listed}, hidden_in_open)
                self.assertFalse({key for key in listed if owned[key] and owned[key] not in granted})
                # The payroll role of the HR and finance bridge has no application of its own: it needs both.
                if 'payroll_finance_manager' in owned:
                    self.assertEqual('payroll_finance_manager' in listed, {'hr', 'finance'} <= set(opened))

    def test_the_branch_pickers_offer_the_same_roles_and_a_role_held_in_one_branch_opens_no_other(self):
        north, south = self.env['res.company'].create([
            {'name': f'Plan lists {name}', 'parent_id': self.env.company.id} for name in ('north', 'south')
        ])
        for user in (self.admin, self.employee):
            user.write({'company_ids': [Command.link(north.id), Command.link(south.id)]})
        self._open(*self.CORE_AND_INBOX)
        hr_manager = self.env['liwan.access.role'].search([('key', '=', 'hr_manager')])
        self.env['liwan.access.assignment'].create({
            'user_id': self.employee.id, 'company_id': north.id, 'role_id': hr_manager.id,
        })
        self.env['liwan.access.branch.rule'].create({
            'company_id': self.env.company.id, 'branch_id': north.id, 'inherit': True, 'role_ids': [Command.set(hr_manager.ids)],
        })
        for path in ('/api/v1/admin/access/branches', f'/api/v1/admin/users/{self.employee.id}/branches'):
            with self.subTest(path=path):
                response = self.api('GET', path)
                self.assertEqual(response.status_code, 200, response.text)
                body = response.json()
                offered = {role['key']: role['offered'] for role in body['roles']}
                self.assertIs(offered['inbox_manager'], True)
                self.assertEqual({key for key in self.CLOSED_ROLES & set(offered) if offered[key]}, set())
                # One list serves both branches, so only the flag keeps the role out of the branch that does not hold it.
                self.assertIs(offered['hr_manager'], False)
                self.assertEqual(
                    {branch['id']: branch['role_ids'] for branch in body['branches']}, {north.id: hr_manager.ids, south.id: []},
                )

    def test_a_held_role_of_a_closed_application_stays_on_the_page_of_its_user(self):
        role = self.env['liwan.access.role'].search([('key', '=', 'hr_manager')])
        self.env['liwan.access.assignment'].create({
            'user_id': self.employee.id, 'role_id': role.id, 'company_id': self.env.company.id,
        })
        self._open(*self.CORE_AND_INBOX)
        self.assertNotIn('hr_manager', self._roles())
        user = self.api('GET', f'/api/v1/admin/users/{self.employee.id}')
        self.assertEqual(user.status_code, 200, user.text)
        self.assertIn('hr_manager', {item['role']['key'] for item in user.json()['assignments']})
        detail = self.api('GET', f'/api/v1/admin/roles/{role.id}')
        self.assertEqual((detail.status_code, detail.json()['key']), (200, 'hr_manager'), detail.text)

    def test_saving_a_user_may_keep_or_remove_a_held_role_of_a_closed_application(self):
        employee, hr_manager = (
            self.env['liwan.access.role'].search([('key', '=', key)]) for key in ('employee', 'hr_manager')
        )
        self.env['liwan.access.assignment'].create([
            {'user_id': self.employee.id, 'role_id': role.id, 'company_id': self.env.company.id} for role in employee | hr_manager
        ])
        self._open(*self.CORE_AND_INBOX)
        inbox_agent = self.env['liwan.access.role'].search([('key', '=', 'inbox_agent')])
        path = f'/api/v1/admin/users/{self.employee.id}'
        for roles in (employee | hr_manager | inbox_agent, employee | inbox_agent):
            with self.subTest(roles=roles.mapped('key')):
                saved = self.api('PATCH', f'{path}/access', {
                    'expected_version': self.api('GET', path).json()['version'],
                    'assignments': [{'role_id': role.id, 'scope': {'kind': 'company', 'id': self.env.company.id}} for role in roles],
                })
                self.assertEqual(saved.status_code, 200, saved.text)
                self.assertEqual({item['role']['key'] for item in saved.json()['assignments']}, set(roles.mapped('key')))

    def test_an_independent_installation_follows_its_local_policy(self):
        # Fixture-only conversion; production ORM conversion is deliberately forbidden.
        self.env.cr.execute(
            "UPDATE liwan_tenant_profile SET commercial_mode='non_saas', entitlement_source='local_policy', "
            'valid_until=NULL, commercial_valid_until=NULL WHERE id=%s', [self.tenant_profile.id],
        )
        self.tenant_profile.invalidate_recordset()
        # An addon may register its feature closed, so the operator opens every one: no gate stays shut in this mode.
        self._write_policy(features={**self.tenant_profile.features, **dict.fromkeys(self.registered, True)})
        every_role = self.env['liwan.access.role'].with_context(active_test=False).search([
            '|', ('company_id', '=', False), ('company_id', '=', self.env.company.id),
        ])
        every_domain = set(self.env['liwan.access.permission'].search([]).mapped('domain'))
        self.assertEqual(self._roles(), set(every_role.mapped('key')))
        self.assertEqual(self._permission_domains(), every_domain)
        self._switch_off('hr')
        listed = self._roles()
        self.assertNotIn('hr_manager', listed)
        self.assertLessEqual({'employee', 'system_admin', 'inbox_manager', self.custom.key}, listed)
        self.assertEqual(self._permission_domains(), every_domain)


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestSubscriptionPermissionByCommercialMode(LiwanApiCase):
    """The subscription permission is sold in SaaS only: elsewhere no role or user screen is told about it."""

    KEY = 'settings.subscription.manage'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin = new_test_user(
            cls.env, login='commercial_mode_admin', password='commercial_mode_admin_pass_123',
            groups='liwan_core.group_employee',
        )
        cls.env['liwan.access.service']._liwan_replace_assignments(
            cls.admin, [{'role_id': cls.env.ref('liwan_core.role_system_admin').id, 'company_id': cls.env.company.id}],
        )
        cls.tenant_profile = cls.env.ref('liwan_platform.tenant_profile')

    def setUp(self):
        super().setUp()
        self.authenticate('commercial_mode_admin', 'commercial_mode_admin_pass_123')

    def _set_mode(self, mode):
        # Fixture-only conversion; production ORM conversion is deliberately forbidden.
        source = 'control_plane' if mode == 'saas' else 'local_policy'
        self.env.cr.execute(
            'UPDATE liwan_tenant_profile SET commercial_mode=%s, entitlement_source=%s, valid_until=NULL, '
            'commercial_valid_until=NULL WHERE id=%s', [mode, source, self.tenant_profile.id],
        )
        self.tenant_profile.invalidate_recordset()

    def _get(self, path):
        response = self.api('GET', path)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_role_and_user_screens_name_the_key_in_saas_only(self):
        role = f"/api/v1/admin/roles/{self.env.ref('liwan_core.role_system_admin').id}"
        for mode, shown in (('saas', True), ('non_saas', False)):
            with self.subTest(mode=mode):
                self._set_mode(mode)
                detail = self._get(role)
                self.assertEqual(self.KEY in detail['permissions'], shown)
                self.assertIn('settings.branding.manage', detail['permissions'])
                self.assertNotIn(self.KEY, [item['key'] for item in detail['closed_permissions']])
                capabilities = self._get(f'/api/v1/admin/users/{self.admin.id}')['capabilities']
                sources = {item['key']: item['sources'] for item in capabilities}
                self.assertEqual(self.KEY in sources, shown)
                self.assertTrue(sources['settings.branding.manage'])
                # /me states what the account holds; the commercial pages are closed by the web build, not by this list.
                self.assertIn(self.KEY, self._get('/api/v1/me')['capabilities'])

    def test_create_and_update_accept_the_key_in_saas_only(self):
        for mode, allowed in (('saas', True), ('non_saas', False)):
            with self.subTest(mode=mode):
                self._set_mode(mode)
                body = {'name': {'ar': f'اشتراك {mode}', 'en': None}, 'description': '', 'permissions': [self.KEY]}
                created = self.api('POST', '/api/v1/admin/roles', body)
                plain = self.api('POST', '/api/v1/admin/roles', {
                    **body, 'name': {'ar': f'ألوان {mode}', 'en': None}, 'permissions': ['settings.branding.manage'],
                })
                self.assertEqual(plain.status_code, 201, plain.text)
                updated = self.api('PATCH', f"/api/v1/admin/roles/{plain.json()['id']}", {
                    'permissions': [self.KEY], 'expected_version': plain.json()['version'],
                })
                for response, status in ((created, 201), (updated, 200)):
                    if allowed:
                        self.assertEqual((response.status_code, response.json()['permissions']), (status, [self.KEY]), response.text)
                    else:
                        self.assertEqual(
                            (response.status_code, response.json()['code'], response.json()['field']),
                            (422, 'invalid', 'permissions'), response.text,
                        )
                stored = self.env['liwan.access.role'].browse(plain.json()['id'])
                stored.invalidate_recordset()
                self.assertEqual(stored.permission_ids.mapped('key'), [self.KEY if allowed else 'settings.branding.manage'])

    def test_a_clone_of_the_system_administrator_takes_the_key_in_saas_only(self):
        source = self.env.ref('liwan_core.role_system_admin')
        for mode, copied in (('saas', True), ('non_saas', False)):
            with self.subTest(mode=mode):
                self._set_mode(mode)
                cloned = self.api('POST', f'/api/v1/admin/roles/{source.id}/clone', {'name': {'ar': f'نسخة {mode}', 'en': None}})
                self.assertEqual(cloned.status_code, 201, cloned.text)
                stored = self.env['liwan.access.role'].browse(cloned.json()['id'])
                self.assertEqual(self.KEY in stored.permission_ids.mapped('key'), copied)
                self.assertIn('settings.branding.manage', stored.permission_ids.mapped('key'))


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestAccessAdminAudit(LiwanApiCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin = new_test_user(
            cls.env, login='audit_api_admin', password='audit_api_admin_pass_123',
            groups='liwan_core.group_access_admin',
        )
        cls.event = cls.env['liwan.access.audit']._liwan_log(
            action='user.password_reset', target=cls.employee,
            after={'sessions_revoked': True}, reason='fixture',
        )

    def test_audit_read_is_gated_filtered_and_sanitized(self):
        self.authenticate('api_emp', 'api_emp_pass_123')
        denied = self.api('GET', '/api/v1/admin/access-log')
        self.assertEqual((denied.status_code, denied.json()['code']), (403, 'forbidden'))
        self.authenticate('audit_api_admin', 'audit_api_admin_pass_123')
        response = self.api('GET', '/api/v1/admin/access-log?action=user.password_reset&limit=10&offset=0')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(set(response.json()), {'items', 'total'})
        detail = self.api('GET', f'/api/v1/admin/access-log/{self.event.id}')
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()['after'], {'sessions_revoked': True})
        self.assertNotIn('session_id', str(detail.json()).lower())
        unknown = self.api('GET', '/api/v1/admin/access-log?unknown=1')
        self.assertEqual((unknown.status_code, unknown.json()['code']), (400, 'unsupported_filter'))
        self.assertEqual(self.api('DELETE', f'/api/v1/admin/access-log/{self.event.id}').status_code, 405)

    def test_zero_limit_lists_the_default_page_of_events(self):
        for index in range(DEFAULT_PAGE_LIMIT + 1):
            self.env['liwan.access.audit']._liwan_log(
                action='user.password_reset', target=self.employee, reason=f'zero limit {index:03d}',
            )
        self.authenticate('audit_api_admin', 'audit_api_admin_pass_123')
        body = self.api('GET', '/api/v1/admin/access-log?limit=0').json()
        self.assertEqual(len(body['items']), DEFAULT_PAGE_LIMIT)
        self.assertGreater(body['total'], DEFAULT_PAGE_LIMIT)
        # A missing limit is the same default page, not an unbounded list.
        self.assertEqual(len(self.api('GET', '/api/v1/admin/access-log').json()['items']), DEFAULT_PAGE_LIMIT)

    def test_audit_date_filters(self):
        # #174: a bad date answered 500; a day names the whole day; an ISO datetime with Z is accepted.
        self.authenticate('audit_api_admin', 'audit_api_admin_pass_123')
        for query in ('from=garbage', 'to=2026-99-99', 'from=2026-10-28T25:00:00'):
            with self.subTest(query=query):
                response = self.api('GET', f'/api/v1/admin/access-log?{query}')
                self.assertEqual((response.status_code, response.json()['code']), (422, 'invalid'), response.text)
                self.assertEqual(response.json()['field'], query.split('=')[0])
        self.admin.tz = 'UTC'
        day = self.event.create_date.date().isoformat()

        def ids(query):
            return [item['id'] for item in self.api('GET', f'/api/v1/admin/access-log?{query}').json()['items']]
        self.assertIn(self.event.id, ids(f'from={day}&to={day}'))
        self.assertIn(self.event.id, ids(f'from={self.event.create_date.isoformat()}Z'))
        self.assertNotIn(self.event.id, ids(f'to={self.event.create_date.date() - timedelta(days=1)}'))
