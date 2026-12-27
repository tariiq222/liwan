# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .order_common import ORDERS, LiwanPurchaseOrderCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_platform.models.entitlement_service import OPERATOR_CONTEXT

SETTINGS = '/api/v1/purchase/settings'
DEFAULT_PROCESS = '/api/v1/purchase/settings/approval/default-process'
KIND_DOMAIN = [('execution_kind', '=', 'purchase_order'), ('state', '=', 'published')]


@tagged('post_install', '-at_install', 'liwan')
class TestPurchaseApprovalBranches(LiwanPurchaseOrderCase):
    """The approval policy binds the root company and every branch, and each of them needs its own process.

    ``manager`` manages the settings in both companies, ``root_manager`` in the root alone though a member of the branch.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.join_branch(cls.manager, ['purchase.orders.read', 'purchase.settings.manage'], cls.branch)
        cls.manager_role = cls.env.ref('liwan_purchase.role_purchase_manager')
        cls.root_manager = cls._member('purchase_root_manager', cls.company, 'liwan_purchase.role_purchase_manager')
        cls.root_manager.write({'company_ids': [Command.link(cls.branch.id)]})

    def set_branch_mode(self, mode):
        self.company.liwan_branch_access_mode = mode
        rules = self.env['liwan.access.branch.rule'].search([('company_id', '=', self.company.id)])
        rules.unlink()
        if mode == 'inherited':
            rules.create({
                'company_id': self.company.id, 'branch_id': self.branch.id, 'inherit': True,
                'role_ids': [Command.set(self.manager_role.ids)],
            })

    def work_in(self, user, company):
        response = self.api_as(user, 'POST', '/api/v1/me/company', {'company_id': company.id})
        self.assertEqual(response.status_code, 200, response.text)

    def switch_on(self, user=None, mode='always'):
        """The answer to switching the policy to ``mode`` at the stored revision, in the session's company without ``user``."""
        body = {'revision': self.settings().revision, 'order_approval': mode}
        return self.api_as(user, 'PATCH', SETTINGS, body) if user else self.api('PATCH', SETTINGS, body)

    def assert_missing(self, response, *companies):
        self.assert_refused(response, 422, 'approval_process_missing', 'order_approval')
        self.assertEqual(
            response.json()['details'], {'companies': [{'id': company.id, 'name': company.name} for company in companies]},
        )

    def blocked(self, user):
        return self.api_as(user, 'GET', SETTINGS).json()['approval']['blocked_companies']

    def blocker(self, company, reason):
        return {'id': company.id, 'name': company.name, 'reason': reason}

    def published(self, company):
        return self.env['liwan.operation.process'].search([*KIND_DOMAIN, ('company_id', '=', company.id)])

    def test_the_branch_without_a_process_is_named_in_every_branch_mode(self):
        self.seed_approval_process()
        for mode, user in (
            ('isolated', self.manager), ('delegated', self.manager), ('inherited', self.manager), ('inherited', self.root_manager),
        ):
            with self.subTest(mode=mode, user=user.login):
                self.set_branch_mode(mode)
                revision = self.settings().revision
                self.assert_missing(self.switch_on(user), self.branch)
                self.assertEqual((self.settings().order_approval, self.settings().revision), ('off', revision))
                self.assertEqual(self.blocked(user), [self.blocker(self.branch, 'no_process')])
                process = self.seed_approval_process(company=self.branch)
                self.assertEqual(self.blocked(user), [])
                switched = self.switch_on(user)
                self.assertEqual(switched.status_code, 200, switched.text)
                self.assertEqual((switched.json()['order_approval'], switched.json()['approval']['blocked_companies']), ('always', []))
                self.set_approval('off')
                process.write({'state': 'archived'})

    def bind_branch(self, company, **values):
        return self.env['liwan.tenant.branch'].create({
            'branch_uid': f'purchase-{company.id}', 'company_id': company.id, 'operation_id': 'fixture', **values,
        })

    def set_read_only(self, binding, read_only):
        self.env['liwan.entitlement.service']._liwan_apply_flags(binding, {'read_only': read_only})

    def test_a_read_only_branch_needs_neither_the_right_nor_a_process(self):
        self.seed_approval_process()
        self.set_read_only(self.bind_branch(self.branch), True)
        outsider = self._member('purchase_root_only', self.company, 'liwan_purchase.role_purchase_manager')
        for user in (self.manager, self.root_manager, outsider):
            with self.subTest(user=user.login):
                self.assertEqual(self.blocked(user), [])
                switched = self.switch_on(user)
                self.assertEqual(switched.status_code, 200, switched.text)
                self.assertTrue(switched.json()['approval']['ready'])
                self.set_approval('off')
        self.work_in(self.manager, self.branch)
        approval = self.api('GET', SETTINGS).json()['approval']
        self.assertEqual((approval['process'], approval['ready'], approval['blocked_companies']), (None, False, []))

    def test_the_approvers_of_a_company_are_read_once_and_never_for_the_presets(self):
        self.seed_approval_process()
        self.seed_approval_process(company=self.branch)
        read = []
        service = type(self.env['liwan.access.service'])
        approvers = service._liwan_users_with_capability
        self.patch(service, '_liwan_users_with_capability', lambda access, company, *args, **options: (
            read.append(company.id) or approvers(access, company, *args, **options)
        ))
        self.assertTrue(self.api_as(self.manager, 'GET', SETTINGS).json()['approval']['ready'])
        self.assertEqual(sorted(read), sorted((self.company | self.branch).ids))
        read.clear()
        self.assertEqual(self.api_as(self.manager, 'GET', f'{SETTINGS}/presets').status_code, 200)
        self.assertEqual(read, [])

    def test_every_company_without_a_process_is_named(self):
        self.assert_missing(self.switch_on(self.manager), self.company, self.branch)
        self.assertEqual(
            self.blocked(self.manager), [self.blocker(self.company, 'no_process'), self.blocker(self.branch, 'no_process')],
        )
        self.seed_approval_process()
        second = self.env['res.company'].create({'name': 'Second purchase branch', 'parent_id': self.company.id})
        self.join_branch(self.manager, ['purchase.orders.read', 'purchase.settings.manage'], second)
        self.assert_missing(self.switch_on(self.manager), self.branch, second)
        self.assertEqual(
            self.blocked(self.manager), [self.blocker(self.branch, 'no_process'), self.blocker(second, 'no_process')],
        )

    def test_a_caller_who_does_not_manage_every_branch_switches_nothing_on(self):
        self.seed_approval_process()
        for mode in ('isolated', 'delegated'):
            with self.subTest(mode=mode):
                self.set_branch_mode(mode)
                refused = self.switch_on(self.root_manager)
                self.assert_refused(refused, 422, 'approval_branches_unverified', 'order_approval')
                self.assertNotIn('details', refused.json())
                self.assertNotIn(self.branch.name, refused.text)
        self.assertEqual(self.settings().order_approval, 'off')
        self.assertIsNone(self.blocked(self.root_manager))
        self.assertIsNone(self.blocked(self.reader))
        saved = self.api_as(self.root_manager, 'PATCH', SETTINGS, {'revision': 1, 'order_threshold': 700})
        self.assertEqual((saved.status_code, saved.json()['order_threshold']), (200, 700.0), saved.text)

    def test_only_an_inherited_role_names_a_branch_whose_process_its_holder_cannot_create(self):
        self.seed_approval_process()
        for mode, code in (
            ('isolated', 'approval_branches_unverified'), ('delegated', 'approval_branches_unverified'), ('inherited', 'approval_process_missing'),
        ):
            with self.subTest(mode=mode):
                self.set_branch_mode(mode)
                self.work_in(self.root_manager, self.company)
                self.assert_refused(self.switch_on(), 422, code, 'order_approval')
                self.work_in(self.root_manager, self.branch)
                self.assert_refused(self.api('POST', DEFAULT_PROCESS, {}), 403, 'forbidden')
        # The root's session knows the inherited right, but the approval service writes in the working company alone.
        processes = self.env['liwan.operation.process'].with_user(self.root_manager).with_context(
            allowed_company_ids=[self.company.id, self.branch.id], liwan_capability_scope=((('purchase.settings.manage',), 'all'),),
        )
        with self.assertRaisesRegex(AccessError, 'Use the current company'):
            processes.create({'name': 'For the branch', 'execution_kind': 'purchase_order', 'company_id': self.branch.id})
        self.assertFalse(self.published(self.branch))

    def test_an_incomplete_branch_stops_only_a_change_to_another_approval_mode(self):
        self.seed_approval_process()
        self.set_approval('always')
        for user in (self.manager, self.root_manager):
            with self.subTest(user=user.login):
                threshold = self.settings().order_threshold + 100
                saved = self.api_as(user, 'PATCH', SETTINGS, {
                    'revision': self.settings().revision, 'order_threshold': threshold, 'order_approval': 'always',
                })
                self.assertEqual((saved.status_code, saved.json()['order_threshold']), (200, threshold), saved.text)
        self.assert_missing(self.switch_on(self.manager, 'above_threshold'), self.branch)
        self.assert_refused(self.switch_on(self.root_manager, 'above_threshold'), 422, 'approval_branches_unverified', 'order_approval')
        off = self.switch_on(self.root_manager, 'off')
        self.assertEqual((off.status_code, off.json()['order_approval']), (200, 'off'), off.text)

    def test_a_branch_session_answers_for_the_root_too_and_creates_the_process_of_its_branch(self):
        self.work_in(self.manager, self.branch)
        self.assertTrue(self.api('GET', SETTINGS).json()['can_manage'])
        created = self.api('POST', DEFAULT_PROCESS, {})
        self.assertEqual(created.status_code, 200, created.text)
        self.assertEqual(created.json()['approval']['process']['id'], self.published(self.branch).id)
        self.assertFalse(self.published(self.company))
        self.assert_missing(self.switch_on(), self.company)
        self.seed_approval_process()
        self.assertEqual(self.switch_on().status_code, 200)

    def test_a_branch_process_without_an_approver_is_listed_and_does_not_refuse(self):
        self.seed_approval_process()
        self.seed_approval_process(company=self.branch)
        self.env['liwan.access.service']._liwan_replace_assignments(self.branch_manager, [])
        # The root's manager inherits the approval right, which the session of a branch order does not know.
        self.set_branch_mode('inherited')
        for user in (self.manager, self.root_manager):
            with self.subTest(user=user.login):
                self.assertEqual(self.blocked(user), [self.blocker(self.branch, 'no_approver')])
        switched = self.switch_on(self.root_manager)
        self.assertEqual(switched.status_code, 200, switched.text)
        self.assertEqual(switched.json()['approval']['blocked_companies'], [self.blocker(self.branch, 'no_approver')])
        order = self.create_order(user=self.branch_buyer)
        refused = self.api_as(self.branch_buyer, 'POST', f"{ORDERS}/{order['id']}/submit-approval", {'revision': order['revision']})
        self.assert_refused(refused, 422, 'approval_process_missing')

    def test_an_archived_branch_does_not_count(self):
        self.seed_approval_process()
        self.seed_approval_process(company=self.branch)
        closed = self.env['res.company'].create({'name': 'Closed branch', 'parent_id': self.company.id})
        self.manager.write({'company_ids': [Command.link(closed.id)]})
        settings = self.settings().with_user(self.manager)
        self.assertIsNone(settings._liwan_blocked_companies(), 'nobody manages the settings in the new branch')
        # Last, and in the ORM: with Accounting installed, stock refuses the next flush once a company made in this
        # transaction is archived.
        closed.active = False
        self.assertEqual(settings._liwan_blocked_companies(), [])
        settings._liwan_validate_changes({'order_approval': 'always'})

    def test_a_company_created_under_an_active_policy_gets_the_default_process(self):
        branches = self.env['res.company']
        before = branches.create({'name': 'Before the policy', 'parent_id': self.company.id})
        self.set_approval('above_threshold', 100.0)
        after = branches.create([{'name': f'Under the policy {number}', 'parent_id': self.company.id} for number in (1, 2)])
        self.assertFalse(self.published(before))
        for company in after:
            process = self.published(company)
            self.assertEqual((len(process), process.purpose), (1, 'work'))
            self.assertEqual(process.step_ids.mapped('reviewer_resolver'), ['purchase_approvers'] * 2)
        self.assertFalse(self.published(self.company), 'an existing company gets its process from its manager')

    def test_a_company_created_without_the_application_gets_no_process(self):
        self.set_approval('always')
        set_probe_feature(self, 'purchase.enabled', enabled=False)
        self.assertFalse(self.published(self.env['res.company'].create({'name': 'No purchasing', 'parent_id': self.company.id})))

    def test_a_branch_reopened_from_read_only_gets_the_default_process_once(self):
        binding = self.bind_branch(self.branch)
        self.set_read_only(binding, True)
        self.set_read_only(binding, False)
        self.assertFalse(self.published(self.branch), 'no process is needed while the policy is off')
        self.set_read_only(binding, True)
        self.set_approval('always')
        self.set_read_only(binding, False)
        process = self.published(self.branch)
        self.assertEqual(len(process), 1)
        self.set_read_only(binding, True)
        self.set_read_only(binding, False)
        self.assertEqual(self.published(self.branch), process)

    def test_a_restored_branch_gets_the_default_process(self):
        profile = self.env.ref('liwan_platform.tenant_profile').with_context(**{OPERATOR_CONTEXT: True})
        for read_only in (False, True):
            with self.subTest(read_only=read_only):
                self.set_approval('off')
                closed = self.env['res.company'].create({'name': f'Closed branch {read_only}', 'parent_id': self.company.id})
                # Stock gives a new company its accounts while it is active, so they are stored before it is archived.
                self.env.flush_all()
                closed.active = False
                self.env.flush_all()
                self.set_approval('always')
                self.assertFalse(self.published(closed))
                binding = self.bind_branch(closed, state='archived', read_only=read_only)
                profile._liwan_restore_branch('restore', binding.branch_uid)
                self.assertEqual((closed.active, closed.liwan_read_only, len(self.published(closed))), (True, False, 1))

    def test_a_seeded_default_process_is_named_in_arabic_without_a_language(self):
        self.env['res.lang']._activate_lang('ar_001')
        self.set_approval('always')
        shell = self.env(context={key: value for key, value in self.env.context.items() if key != 'lang'})
        self.assertFalse(shell.lang)
        branch = shell['res.company'].create({'name': 'Arabic seed branch', 'parent_id': self.company.id})
        process = self.published(branch)
        self.assertEqual(
            [process.name, *process.step_ids.sorted('sequence').mapped('name')],
            ['اعتماد أوامر الشراء', 'مراجعة الشراء', 'الاعتماد النهائي'],
        )

    def test_a_company_created_without_arabic_active_gets_the_default_process(self):
        self.set_approval('always')
        langs = type(self.env['res.lang'])
        get_code = langs._get_code
        self.patch(langs, '_get_code', lambda model, code: False if code == 'ar_001' else get_code(model, code))
        shell = self.env(context={key: value for key, value in self.env.context.items() if key != 'lang'})
        branch = shell['res.company'].create({'name': 'No Arabic seed branch', 'parent_id': self.company.id})
        process = self.published(branch)
        self.assertEqual(len(process), 1)
        self.assertTrue(process.name)

    def test_reopening_a_read_only_branch_through_the_seat_route_seeds_its_process(self):
        admin = self._member('purchase_branch_seat_admin', self.company, 'liwan_core.role_system_admin')
        self.set_read_only(self.bind_branch(self.branch), True)
        self.set_approval('always')
        response = self.api_as(admin, 'PATCH', f'/api/v1/admin/branches/{self.branch.id}/seat', {'read_only': False})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(response.json()['read_only'])
        self.assertEqual(len(self.published(self.branch)), 1)
