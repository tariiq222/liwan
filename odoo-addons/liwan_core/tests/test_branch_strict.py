# Part of Odoo. See LICENSE file for full copyright and licensing details.
from unittest import mock

from odoo.exceptions import AccessError, ValidationError
from odoo.fields import Command
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools.sql import table_columns

from odoo.addons.liwan_core.models.access_branch import BRANCH_POLICY_MARKER
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule
from odoo.addons.liwan_core.models.protected_write import marked

SCOPE = 'probe'
SENSITIVE_SCOPE = 'sensitive_probe'
SENSITIVE_KEY = 'strict_probe.items.read'
KEY = 'access.roles.read'


@tagged('post_install', '-at_install', 'liwan', 'liwan_access')
class TestBranchStrict(TransactionCase):
    """The core mechanism; each application registers its own scope definitions."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.parent = cls.env.company
        cls.branch = cls.env['res.company'].create({'name': 'Strict branch', 'parent_id': cls.parent.id})
        cls.admin_role = cls.env.ref('liwan_core.role_system_admin')
        cls.user = new_test_user(
            cls.env, login='strict_parent_user', groups='base.group_user', company_id=cls.parent.id,
            company_ids=[Command.set((cls.parent | cls.branch).ids)])
        cls.env['liwan.access.assignment'].create({
            'user_id': cls.user.id, 'company_id': cls.parent.id, 'role_id': cls.admin_role.id})
        cls.service = cls.env['liwan.access.service'].with_user(cls.user).with_context(
            allowed_company_ids=[cls.parent.id, cls.branch.id])

    def setUp(self):
        super().setUp()
        definitions = type(self.service)._liwan_branch_strict_definitions
        patcher = mock.patch.object(
            type(self.service), '_liwan_branch_strict_definitions',
            lambda model: {**definitions(model), SCOPE: ('access.roles.', ()), SENSITIVE_SCOPE: ('strict_probe.', ())})
        patcher.start()
        self.addCleanup(patcher.stop)
        policy = self.service._liwan_branch_policy()
        self.service._liwan_update_branch_policy(policy['version'], 'inherited', [
            {'id': self.branch.id, 'inherit': True, 'role_ids': [self.admin_role.id]}])

    def setup_sensitive_inheritance(self):
        group = self.env['res.groups'].create({'name': 'Strict sensitive probe'})
        self.env['ir.model.data'].create({'module': 'liwan_core', 'name': f'strict_probe_{group.id}',
                                          'model': 'res.groups', 'res_id': group.id})
        permission = self.env['liwan.access.permission'].create({
            'key': SENSITIVE_KEY, 'name_ar': 'Probe', 'name_en': 'Probe', 'domain': 'strict_probe',
            'group_xmlid': f'liwan_core.strict_probe_{group.id}', 'custom_role_allowed': True,
            'resource': 'items', 'action': 'read', 'description_ar': 'Probe',
        })
        role = self.env['liwan.access.role'].create({
            'key': 'strict_probe_reader', 'type': 'built_in', 'name_ar': 'Probe',
            'permission_ids': [Command.set(permission.ids)],
        })
        self.env['liwan.access.assignment'].create({
            'user_id': self.user.id, 'company_id': self.parent.id, 'role_id': role.id,
        })
        second = new_test_user(self.env, login='strict_probe_second_admin', groups='base.group_user',
                               company_id=self.parent.id, company_ids=[Command.set((self.parent | self.branch).ids)])
        self.env['liwan.access.assignment'].create({
            'user_id': second.id, 'company_id': self.parent.id, 'role_id': self.admin_role.id,
        })
        setup = self.service.with_user(second)
        setup._liwan_set_branch_strict(SENSITIVE_SCOPE, True)
        policy = setup._liwan_branch_policy()
        setup._liwan_update_branch_policy(policy['version'], 'inherited', [
            {'id': self.branch.id, 'inherit': True, 'role_ids': [self.admin_role.id, role.id]},
        ])
        return role

    def test_removing_strict_scope_refuses_restored_self_grant_without_writes(self):
        self.setup_sensitive_inheritance()
        strict = self.env['liwan.access.branch.strict'].search([('scope', '=', SENSITIVE_SCOPE)])
        self.assertEqual([(row.id, row.company_id.id, row.scope, row.enabled) for row in strict],
                         [(strict.id, self.parent.id, SENSITIVE_SCOPE, True)])
        before = (self.service._liwan_branch_policy_version(),
                  [(row.id, row.company_id.id, row.scope, row.enabled) for row in strict],
                  self.env['liwan.access.audit'].search_count([]))
        self.assertFalse(self.service._liwan_has_capability(self.user, SENSITIVE_KEY, company=self.branch))
        with self.assertRaises(LiwanAccessRule) as caught:
            self.service._liwan_set_branch_strict(SENSITIVE_SCOPE, False)
        self.assertEqual(caught.exception.code, 'self_grant_restricted')
        self.assertEqual(caught.exception.details['branch'], {'id': self.branch.id, 'name': self.branch.name})
        remaining = self.env['liwan.access.branch.strict'].search([('scope', '=', SENSITIVE_SCOPE)])
        self.assertEqual(before, (self.service._liwan_branch_policy_version(),
                                  [(row.id, row.company_id.id, row.scope, row.enabled) for row in remaining],
                                  self.env['liwan.access.audit'].search_count([])))

    def test_adding_strict_scope_is_allowed(self):
        self.assertEqual(self.service._liwan_set_branch_strict(SENSITIVE_SCOPE, True),
                         {'scope': SENSITIVE_SCOPE, 'enabled': True})

    def test_removing_strict_scope_is_allowed_by_root_policy(self):
        self.setup_sensitive_inheritance()
        setup = self.env['liwan.access.service']
        setup._liwan_set_self_grant_policy(setup._liwan_access_policy_version(), 'allowed')
        self.assertEqual(self.service._liwan_set_branch_strict(SENSITIVE_SCOPE, False),
                         {'scope': SENSITIVE_SCOPE, 'enabled': False})

    def test_removing_strict_scope_is_allowed_when_key_already_effective(self):
        role = self.setup_sensitive_inheritance()
        self.env['liwan.access.assignment'].create({
            'user_id': self.user.id, 'company_id': self.branch.id, 'role_id': role.id,
        })
        self.assertTrue(self.service._liwan_has_capability(self.user, SENSITIVE_KEY, company=self.branch))
        self.assertEqual(self.service._liwan_set_branch_strict(SENSITIVE_SCOPE, False),
                         {'scope': SENSITIVE_SCOPE, 'enabled': False})

    def declare_default(self, *scopes):
        """Make SCOPES strict by default, beside whatever the installed applications declare."""
        defaults = type(self.service)._liwan_branch_strict_default_scopes
        patcher = mock.patch.object(
            type(self.service), '_liwan_branch_strict_default_scopes', lambda model: defaults(model) | set(scopes))
        patcher.start()
        self.addCleanup(patcher.stop)

    def strict_rows(self, scope):
        rows = self.env['liwan.access.branch.strict'].search([('scope', '=', scope)])
        return [(row.company_id.id, row.enabled) for row in rows]

    def policy_events(self):
        return self.env['liwan.access.audit'].search([('action', '=', 'branch.policy_changed')])

    def test_a_default_strict_scope_without_a_row_narrows_the_inherited_keys(self):
        self.assertTrue(self.sees_branch())
        self.declare_default(SCOPE)
        self.env['liwan.access.service']._liwan_clear_branch_cache()
        self.assertEqual(self.strict_rows(SCOPE), [])
        self.assertFalse(self.sees_branch())
        self.assertIn(SCOPE, self.service._liwan_branch_policy()['strict_scopes'])
        self.assertEqual(self.service._liwan_branch_strict_state(SCOPE), {'scope': SCOPE, 'enabled': True})
        self.assertTrue(self.service._liwan_has_capability(self.user, KEY), 'the parent keeps its own grant')
        self.assertTrue(self.service._liwan_has_capability(self.user, 'settings.company.read', company=self.branch),
                        'other scopes keep inheriting')

    def test_an_explicit_choice_overrides_the_default_and_keeps_one_row(self):
        self.declare_default(SCOPE)
        self.env['liwan.access.service']._liwan_clear_branch_cache()
        strict = self.service._liwan_branch_policy()['strict_scopes']
        opened = [scope for scope in strict if scope != SCOPE]
        for enabled, before, after in ((False, strict, opened), (True, opened, strict), (False, strict, opened)):
            with self.subTest(enabled=enabled, before=before):
                version = self.service._liwan_branch_policy_version()
                events = self.policy_events()
                self.assertEqual(self.service._liwan_set_branch_strict(SCOPE, enabled), {'scope': SCOPE, 'enabled': enabled})
                self.assertEqual(self.sees_branch(), not enabled)
                self.assertEqual(self.service._liwan_branch_policy()['strict_scopes'], after)
                self.assertEqual(self.strict_rows(SCOPE), [(self.parent.id, enabled)])
                self.assertNotEqual(self.service._liwan_branch_policy_version(), version)
                event = self.policy_events() - events
                self.assertEqual((event.actor_id, event.before, event.after),
                                 (self.user, {'strict_scopes': before}, {'strict_scopes': after}))

    def test_choosing_the_state_already_in_effect_changes_nothing(self):
        self.declare_default(SENSITIVE_SCOPE)
        for scope, enabled in ((SENSITIVE_SCOPE, True), (SCOPE, False)):
            with self.subTest(scope):
                before = (self.service._liwan_branch_policy_version(), self.policy_events())
                self.assertEqual(self.service._liwan_set_branch_strict(scope, enabled), {'scope': scope, 'enabled': enabled})
                self.assertEqual((self.service._liwan_branch_policy_version(), self.policy_events()), before)
                self.assertEqual(self.strict_rows(scope), [])

    def test_opening_a_default_strict_scope_refuses_a_self_grant_without_writes(self):
        self.declare_default(SENSITIVE_SCOPE)
        self.setup_sensitive_inheritance()
        self.assertEqual(self.strict_rows(SENSITIVE_SCOPE), [])
        before = (self.service._liwan_branch_policy_version(), self.policy_events())
        with self.assertRaises(LiwanAccessRule) as caught:
            self.service._liwan_set_branch_strict(SENSITIVE_SCOPE, False)
        self.assertEqual(caught.exception.code, 'self_grant_restricted')
        self.assertEqual(caught.exception.details, {
            'roles': ['strict_probe_reader'], 'permissions': [SENSITIVE_KEY],
            'branch': {'id': self.branch.id, 'name': self.branch.name},
        })
        self.assertEqual((self.service._liwan_branch_policy_version(), self.policy_events()), before)
        self.assertEqual(self.strict_rows(SENSITIVE_SCOPE), [])
        self.assertFalse(self.service._liwan_has_capability(self.user, SENSITIVE_KEY, company=self.branch))

    def test_the_choice_of_one_company_is_not_the_choice_of_another(self):
        self.declare_default(SCOPE)
        self.service._liwan_set_branch_strict(SCOPE, False)
        other = self.env['res.company'].create({'name': 'Strict other company'})
        self.assertNotIn(SCOPE, self.env['liwan.access.service']._liwan_branch_strict_enabled())
        self.assertIn(SCOPE, self.env['liwan.access.service'].with_company(other)._liwan_branch_strict_enabled())

    def test_a_branch_with_its_own_branch_follows_its_own_choice_and_not_its_parents(self):
        self.declare_default(SCOPE)
        self.service._liwan_set_branch_strict(SCOPE, False)
        leaf = self.env['res.company'].create({'name': 'Strict sub-branch', 'parent_id': self.branch.id})
        self.user.write({'company_ids': [Command.link(leaf.id)]})
        self.env['liwan.access.assignment'].create({
            'user_id': self.user.id, 'company_id': self.branch.id, 'role_id': self.admin_role.id})
        middle = self.service.with_context(allowed_company_ids=[self.branch.id, leaf.id])
        middle._liwan_update_branch_policy(middle._liwan_branch_policy_version(), 'inherited', [
            {'id': leaf.id, 'inherit': True, 'role_ids': [self.admin_role.id]}])
        self.assertEqual(self.service._liwan_branch_strict_state(SCOPE), {'scope': SCOPE, 'enabled': False})
        self.assertEqual(middle._liwan_branch_strict_state(SCOPE), {'scope': SCOPE, 'enabled': True})
        inherited = middle._liwan_inherited_capability_keys(self.user, leaf)
        self.assertIn('settings.company.read', inherited, 'the rule reaches the sub-branch')
        self.assertEqual({key for key in inherited if key.startswith('access.roles.')}, set())
        self.assertFalse(middle._liwan_has_capability(self.user, KEY, company=leaf))
        middle._liwan_set_branch_strict(SCOPE, False)
        self.assertTrue(middle._liwan_has_capability(self.user, KEY, company=leaf))

    def test_the_company_scope_of_lists_and_exports_follows_the_default(self):
        listing = self.service.with_context(liwan_capability_scope=(((KEY,), 'all'),))

        def scopes():
            return (sorted(self.service._liwan_capability_company_ids((KEY,))), sorted(listing._liwan_scoped_company_ids()))

        both = sorted([self.parent.id, self.branch.id])
        self.assertEqual(scopes(), (both, both))
        self.declare_default(SCOPE)
        self.env['liwan.access.service']._liwan_clear_branch_cache()
        self.assertEqual(self.strict_rows(SCOPE), [])
        self.assertEqual(scopes(), (self.parent.ids, self.parent.ids))
        self.service._liwan_set_branch_strict(SCOPE, False)
        self.assertEqual(scopes(), (both, both))

    def inheriting_branch_to_join(self):
        """A branch the user is no member of, whose rule inherits the sensitive role they hold in the parent."""
        role = self.setup_sensitive_inheritance()
        joined = self.env['res.company'].create({'name': 'Strict joined branch', 'parent_id': self.parent.id})
        second = self.env['res.users'].search([('login', '=', 'strict_probe_second_admin')])
        second.write({'company_ids': [Command.link(joined.id)]})
        setup = self.service.with_user(second).with_context(allowed_company_ids=[self.parent.id, joined.id])
        setup._liwan_update_branch_policy(setup._liwan_branch_policy_version(), 'inherited', [
            {'id': joined.id, 'inherit': True, 'role_ids': [role.id]}])
        return joined, setup

    def test_joining_a_branch_under_the_default_gains_nothing_so_it_is_allowed(self):
        self.declare_default(SENSITIVE_SCOPE)
        joined, _setup = self.inheriting_branch_to_join()
        self.assertEqual(self.strict_rows(SENSITIVE_SCOPE), [])
        self.service._liwan_add_membership(self.user.login, [], joined.id)
        self.env.invalidate_all()
        self.assertIn(joined, self.user.company_ids)
        self.assertNotIn(SENSITIVE_KEY, self.service._liwan_capability_keys(self.user, company=joined))

    def test_joining_a_branch_is_refused_once_the_default_is_opened(self):
        self.declare_default(SENSITIVE_SCOPE)
        joined, setup = self.inheriting_branch_to_join()
        setup._liwan_set_branch_strict(SENSITIVE_SCOPE, False)
        with self.assertRaises(LiwanAccessRule) as caught:
            self.service._liwan_add_membership(self.user.login, [], joined.id)
        self.assertEqual(caught.exception.code, 'self_grant_restricted')
        self.assertEqual(caught.exception.details, {
            'roles': ['strict_probe_reader'], 'permissions': [SENSITIVE_KEY], 'branch': {'id': joined.id, 'name': joined.name}})
        self.env.invalidate_all()
        self.assertNotIn(joined, self.user.company_ids)

    def test_the_policy_version_is_written_before_the_row_and_once(self):
        """Two first choices at the same time must meet on the version, which Odoo replays, and not on the unique row."""
        rows_at_bump = []
        bump = type(self.service)._liwan_bump_policy

        def record(model, companies):
            rows_at_bump.append(self.strict_rows(SCOPE))
            return bump(model, companies)

        with mock.patch.object(type(self.service), '_liwan_bump_policy', record):
            for enabled in (True, False, False):
                self.service._liwan_set_branch_strict(SCOPE, enabled)
        self.assertEqual(rows_at_bump, [[], [(self.parent.id, True)]])
        self.assertEqual(self.strict_rows(SCOPE), [(self.parent.id, False)])

    def test_a_default_that_no_application_defines_fails_loudly(self):
        self.declare_default('missing')
        self.env['liwan.access.service']._liwan_clear_branch_cache()
        for call in (
            self.sees_branch,
            self.service._liwan_branch_policy,
            lambda: self.service._liwan_branch_strict_state(SCOPE),
            lambda: self.service._liwan_set_branch_strict(SCOPE, True),
        ):
            with self.assertRaisesRegex(ValidationError, 'strict_default_scope_invalid'):
                call()

    def test_raw_row_mutations_are_refused_outside_the_protected_operation(self):
        Strict = self.env['liwan.access.branch.strict']
        row = Strict.create({'company_id': self.parent.id, 'scope': SCOPE})
        ordinary = new_test_user(self.env, login='strict_ordinary_user', groups='base.group_user', company_id=self.parent.id,
                                 company_ids=[Command.set(self.parent.ids)])
        for label, call in (
            ('create', lambda: Strict.with_user(ordinary).create({'company_id': self.parent.id, 'scope': SENSITIVE_SCOPE})),
            ('write', lambda: row.with_user(ordinary).write({'enabled': False})),
            ('unlink', lambda: row.with_user(ordinary).unlink()),
        ):
            with self.subTest(label), self.assertRaisesRegex(AccessError, 'use_protected_liwan_access_operation'):
                call()
        self.assertEqual(self.strict_rows(SCOPE), [(self.parent.id, True)])
        self.assertEqual(self.strict_rows(SENSITIVE_SCOPE), [])

    def test_the_protected_operation_writes_the_working_company_only_and_deletes_nothing(self):
        """What the access right and the record rule leave once the marker is set."""
        Strict = self.env['liwan.access.branch.strict']
        own, foreign = Strict.create([
            {'company_id': company.id, 'scope': SCOPE} for company in (self.parent, self.branch)])
        actor = Strict.with_user(self.user).with_context(allowed_company_ids=self.parent.ids)
        both = actor.with_context(allowed_company_ids=[self.parent.id, self.branch.id])
        mark = {BRANCH_POLICY_MARKER: {self.parent.id}}
        with marked(self.env, mark):
            own.with_env(actor.env).write({'enabled': False})
        for label, call in (
            ('foreign write', lambda: foreign.with_env(actor.env).write({'enabled': False})),
            ('foreign write, both companies allowed', lambda: foreign.with_env(both.env).write({'enabled': False})),
            ('unlink', lambda: own.with_env(actor.env).unlink()),
        ):
            # Marked for each call: the savepoint a refusal rolls back clears the marker.
            with self.subTest(label), self.assertRaises(AccessError) as caught, marked(self.env, mark):
                call()
            self.assertNotIn('use_protected_liwan_access_operation', str(caught.exception), 'the marker let it through')
        self.assertEqual((own.enabled, foreign.enabled), (False, True))

    def test_a_row_from_before_the_enabled_column_reads_as_on(self):
        """Odoo's own column setup, on a table as the previous version left it: a row there meant «on»."""
        Strict = self.env['liwan.access.branch.strict']
        Strict.flush_model()
        self.env.cr.execute('ALTER TABLE liwan_access_branch_strict ALTER COLUMN enabled DROP NOT NULL')
        self.env.cr.execute('INSERT INTO liwan_access_branch_strict (company_id, scope) VALUES (%s, %s)', [self.parent.id, SCOPE])
        Strict._init_column('enabled')
        self.env.cr.execute('ALTER TABLE liwan_access_branch_strict ALTER COLUMN enabled SET NOT NULL')
        self.assertEqual(table_columns(self.env.cr, 'liwan_access_branch_strict')['enabled']['is_nullable'], 'NO')
        self.assertEqual(self.strict_rows(SCOPE), [(self.parent.id, True)])
        self.env['liwan.access.service']._liwan_clear_branch_cache()
        self.assertFalse(self.sees_branch())

    def sees_branch(self):
        return self.service._liwan_has_capability(self.user, KEY, company=self.branch)

    def test_off_by_default_so_inheritance_is_unchanged(self):
        self.assertTrue(self.sees_branch())
        self.assertNotIn(SCOPE, self.service._liwan_branch_policy()['strict_scopes'])

    def test_on_keeps_the_scope_out_of_inheritance_and_off_restores_it(self):
        state = self.service._liwan_set_branch_strict(SCOPE, True)
        self.assertEqual(state, {'scope': SCOPE, 'enabled': True})
        self.assertFalse(self.sees_branch())
        self.assertIn(SCOPE, self.service._liwan_branch_policy()['strict_scopes'])
        self.assertTrue(self.service._liwan_has_capability(self.user, KEY), 'the parent keeps its own grant')
        self.assertTrue(self.service._liwan_has_capability(self.user, 'settings.company.read', company=self.branch),
                        'other scopes keep inheriting')
        self.service._liwan_set_branch_strict(SCOPE, False)
        self.assertTrue(self.sees_branch())

    def test_explicit_delegation_still_opens_the_branch(self):
        self.service._liwan_set_branch_strict(SCOPE, True)
        self.assertFalse(self.sees_branch())
        assignment = self.env['liwan.access.assignment'].create({
            'user_id': self.user.id, 'company_id': self.branch.id, 'role_id': self.admin_role.id})
        self.assertTrue(self.sees_branch())
        assignment.unlink()
        self.assertFalse(self.sees_branch())

    def test_the_switch_is_a_protected_operation_that_bumps_the_policy_version_and_audits(self):
        before = self.service._liwan_branch_policy_version()
        self.service._liwan_set_branch_strict(SCOPE, True)
        self.assertNotEqual(before, self.service._liwan_branch_policy_version())
        self.service._liwan_set_branch_strict(SCOPE, True)
        self.assertEqual(self.strict_rows(SCOPE), [(self.parent.id, True)])
        with self.assertRaises(AccessError):
            self.env['liwan.access.branch.strict'].with_user(self.user).create({
                'company_id': self.parent.id, 'scope': SCOPE})
        self.assertTrue(self.env['liwan.access.audit'].search([('action', '=', 'branch.policy_changed')]))

    def test_unknown_scope_and_non_boolean_values_are_rejected(self):
        with self.assertRaisesRegex(ValidationError, 'invalid'):
            self.service._liwan_set_branch_strict('missing', True)
        with self.assertRaisesRegex(ValidationError, 'invalid'):
            self.service._liwan_set_branch_strict(SCOPE, 'yes')
