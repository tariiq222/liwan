# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .order_common import ORDERS, LiwanPurchaseOrderCase
from odoo.addons.liwan_api.tests.common import set_probe_feature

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
