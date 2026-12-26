# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The approval gate of a purchase order: when it is needed, its flow, its freeze and stamp, and the process behind it."""
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import tagged

from .approval_common import LiwanPurchaseApprovalCase
from .order_common import ORDERS
from odoo.addons.liwan_approval_service.models.common import TOKEN
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule

SETTINGS = '/api/v1/purchase/settings'
DEFAULT_PROCESS = f'{SETTINGS}/approval/default-process'
SETTINGS_KEYS = {
    'order_approval', 'order_threshold', 'currency', 'receipt_mode', 'receipt_mode_effective', 'approval', 'can_manage',
    'revision',
}
DECISION_KEYS = {'decision', 'comment', 'decided_by', 'decided_at'}


@tagged('post_install', '-at_install', 'liwan')
class TestPurchaseApproval(LiwanPurchaseApprovalCase):

    def price(self, amount, **extra):
        return self.body(self.line(self.goods, 1.0, unit_price=amount), **extra)

    # ---- when approval is needed ----

    def test_with_approval_off_an_order_needs_none_and_cannot_be_sent(self):
        self.set_approval('off')
        order = self.create_order()
        self.assertFalse(order['actions']['submit_approval'])
        self.refused(order, 'submit-approval', self.buyer, 422, 'invalid_state')
        self.assertEqual(self.act(order, 'confirm')['state'], 'confirmed')

    def test_with_approval_always_even_a_free_order_goes_through_approval(self):
        order = self.create_order(body=self.price(0.0))
        self.assertTrue(order['approval']['required'])
        self.assertTrue(order['actions']['submit_approval'])
        self.assertFalse(order['actions']['confirm'])
        sent = self.act(order, 'submit-approval')
        self.assertEqual(sent['state'], 'pending_approval')

    def test_above_the_threshold_only_the_orders_over_it_are_sent_and_equal_is_below(self):
        self.set_approval('above_threshold', 100.0)
        equal = self.create_order(body=self.price(100.0))
        above = self.create_order(body=self.price(100.01))
        self.assertEqual([equal['actions']['submit_approval'], above['actions']['submit_approval']], [False, True])
        self.refused(equal, 'submit-approval', self.buyer, 422, 'invalid_state')
        self.assertEqual(self.act(above, 'submit-approval')['state'], 'pending_approval')
        self.assertEqual(self.act(equal, 'confirm')['state'], 'confirmed')

    def test_a_foreign_total_is_converted_to_the_root_currency_before_it_is_compared(self):
        self.set_approval('above_threshold', 100.0)
        foreign = self.env['res.currency'].search([('id', '!=', self.company.currency_id.id), ('active', 'in', (True, False))], limit=1)
        foreign.active = True
        self.env['res.currency.rate'].search([('currency_id', '=', foreign.id)]).unlink()
        # One company-currency unit is a thousandth of the foreign one: a foreign 1.0 is worth 1000.
        self.env['res.currency.rate'].create({'currency_id': foreign.id, 'name': '2020-01-01', 'rate': 0.001, 'company_id': self.company.root_id.id})
        order = self.create_order(body=self.price(1.0, currency_id=foreign.id))
        self.assertTrue(order['actions']['submit_approval'])
        self.assertEqual(self.act(order, 'submit-approval')['state'], 'pending_approval')

    # ---- the flow ----

    def test_an_order_is_sent_approved_and_then_confirmed_by_its_buyer(self):
        order = self.create_order()
        sent = self.act(order, 'submit-approval')
        self.assertEqual((sent['state'], sent['approval']['state'], sent['revision']), ('pending_approval', 'pending', order['revision'] + 1))
        self.assertIsInstance(sent['approval']['request_id'], int)
        self.assertFalse(sent['approval']['required'])
        self.assertEqual(
            sent['actions'],
            {'edit': False, 'submit_approval': False, 'withdraw_approval': True, 'approve': False, 'reject': False,
             'confirm': False, 'cancel': False, 'receive': False},
        )
        self.refused(sent, 'confirm', self.buyer, 422, 'approval_required')
        seen_by_approver = self.get_order(sent, user=self.approver)
        self.assertTrue(seen_by_approver['actions']['approve'] and seen_by_approver['actions']['reject'])
        approved = self.approve(sent)
        self.assertEqual((approved['state'], approved['approval']['state']), ('approved', 'done'))
        decision = approved['approval']['last_decision']
        self.assertEqual(set(decision), DECISION_KEYS)
        self.assertEqual((decision['decision'], decision['comment'], decision['decided_by']['id']), ('approved', None, self.approver.id))
        self.assertTrue(self.get_order(approved)['actions']['confirm'])
        confirmed = self.act(approved, 'confirm')
        self.assertEqual(confirmed['state'], 'confirmed')
        self.assertEqual(self.fresh(confirmed).state, 'purchase')

    def test_every_reader_sees_the_approval_state_whoever_may_read_the_request(self):
        sent = self.sent_order()
        for user in (self.reader, self.receiver, self.approver_two, self.manager):
            with self.subTest(user=user.login):
                seen = self.get_order(sent, user=user)
                self.assertEqual((seen['state'], seen['approval']['state']), ('pending_approval', 'pending'))
        listed = self.api_as(self.reader, 'GET', f'{ORDERS}?state=pending_approval').json()
        self.assertEqual([item['id'] for item in listed['items']], [sent['id']])
        self.assertEqual(self.api_as(self.reader, 'GET', f'{ORDERS}?state=draft').json()['total'], 0)

    def test_a_two_stage_process_needs_both_stages_before_the_stamp(self):
        self.archive_process()
        self.seed_approval_process([self.approver], [self.approver_two])
        sent = self.sent_order()
        first = self.approve(sent, user=self.approver)
        self.assertEqual((first['state'], first['approval']['last_decision']), ('pending_approval', None))
        self.assertEqual(self.approve(first, user=self.approver_two)['state'], 'approved')

    def test_one_approver_cannot_decide_two_stages_of_the_same_order(self):
        self.archive_process()
        self.seed_approval_process([self.approver, self.approver_two], [self.approver, self.approver_two])
        sent = self.sent_order()
        first = self.approve(sent, user=self.approver)
        self.assertEqual(first['state'], 'pending_approval')
        self.assertFalse(self.get_order(first, user=self.approver)['actions']['approve'])
        self.refused(first, 'approval/approve', self.approver, 403, 'forbidden')
        self.refused(first, 'approval/reject', self.approver, 403, 'forbidden', comment='changed my mind')
        self.assertTrue(self.get_order(first, user=self.approver_two)['actions']['approve'])
        self.assertEqual(self.approve(first, user=self.approver_two)['state'], 'approved')

    def test_the_purchase_process_cannot_be_configured_or_published_in_single_mode(self):
        self.set_approval('off')
        steps = [{'name': 'Approvers', 'reviewer_ids': [self.approver.id, self.approver_two.id], 'resolver': None}]
        process = self.as_manager(self.process)
        with self.assertRaises(ValidationError):
            process.action_configure(process.revision, 'Purchase approval', '', 'purchase_order', steps, purpose='work', stage_approval_mode='single')
        process.action_configure(process.revision, 'Purchase approval', '', 'purchase_order', steps, purpose='work')
        self.assertEqual(self.process.stage_approval_mode, 'per_stage')
        self.process.with_context(_operations_write=TOKEN).write({'stage_approval_mode': 'single'})
        with self.assertRaises(ValidationError):
            self.as_manager(self.process).action_publish(self.process.revision)
        self.assertEqual((self.process.state, self.process.stage_approval_mode), ('draft', 'single'))
        self.process.with_context(_operations_write=TOKEN).write({'stage_approval_mode': 'per_stage'})
        self.as_manager(self.process).action_publish(self.process.revision)
        self.assertEqual(self.process.state, 'published')

    def test_a_request_stored_in_single_mode_still_needs_a_second_approver(self):
        self.archive_process()
        self.seed_approval_process([self.approver, self.approver_two], [self.approver, self.approver_two])
        sent = self.sent_order()
        self.request_of(sent).with_context(_operations_write=TOKEN).write({'stage_approval_mode': 'single'})
        stamped = self.approve(sent, user=self.approver)
        self.assertEqual(stamped['state'], 'pending_approval')
        self.assertEqual(stamped['approval']['last_decision'], None)
        self.assertFalse(self.get_order(stamped, user=self.approver)['actions']['approve'])
        self.assertEqual(self.approve(stamped, user=self.approver_two)['state'], 'approved')

    def test_a_rejection_needs_its_comment_and_returns_the_order_to_its_buyer(self):
        sent = self.sent_order()
        for body in ({}, {'comment': ''}, {'comment': '   '}, {'comment': 7}, {'comment': 'x' * 1001}):
            with self.subTest(body=body):
                response = self.api_as(self.approver, 'POST', f"{ORDERS}/{sent['id']}/approval/reject", {'revision': sent['revision'], **body})
                self.assert_refused(response, 422, 'invalid', 'comment')
        rejected = self.reject(sent, 'Too expensive')
        self.assertEqual((rejected['state'], rejected['approval']['request_id']), ('draft', None))
        decision = rejected['approval']['last_decision']
        self.assertEqual((decision['decision'], decision['comment'], decision['decided_by']['id']), ('rejected', 'Too expensive', self.approver.id))
        self.assertTrue(self.get_order(rejected)['actions']['edit'])
        rejected_request = self.request_of(rejected)
        self.assertEqual(rejected_request.state, 'rejected')
        again = self.act(rejected, 'submit-approval')
        self.assertEqual(again['state'], 'pending_approval')
        self.assertNotEqual(self.request_of(again), rejected_request)

    def test_the_bodies_take_the_revision_and_nothing_else_and_a_stale_one_is_a_conflict(self):
        sent = self.sent_order()
        for action, user in (('approval/withdraw', self.buyer), ('approval/approve', self.approver), ('approval/reject', self.approver)):
            with self.subTest(action=action):
                path = f"{ORDERS}/{sent['id']}/{action}"
                extra = {'comment': 'no'} if action.endswith('reject') else {}
                self.assert_refused(self.api_as(user, 'POST', path, {**extra}), 422, 'invalid', 'revision')
                self.assert_refused(self.api_as(user, 'POST', path, {'revision': sent['revision'], 'force': True, **extra}), 422, 'invalid', 'force')
                self.assert_refused(self.api_as(user, 'POST', path, {'revision': sent['revision'] - 1, **extra}), 409, 'conflict')
        draft = self.create_order()
        self.assert_refused(self.api_as(self.buyer, 'POST', f"{ORDERS}/{draft['id']}/submit-approval", {'revision': draft['revision'], 'x': 1}), 422, 'invalid', 'x')
        self.refused(draft, 'approval/approve', self.approver, 422, 'invalid_state')
        self.refused(draft, 'approval/withdraw', self.buyer, 422, 'invalid_state')

    def test_only_the_holders_of_the_capabilities_act(self):
        draft = self.create_order()
        for user in (self.reader, self.receiver, self.approver):
            self.refused(draft, 'submit-approval', user, 403, 'forbidden')
        sent = self.act(draft, 'submit-approval')
        for user in (self.reader, self.receiver, self.buyer):
            self.refused(sent, 'approval/approve', user, 403, 'forbidden')
            self.refused(sent, 'approval/reject', user, 403, 'forbidden', comment='no')

    def test_a_reviewer_who_lost_the_permission_decides_nothing(self):
        sent = self.sent_order()
        self.env['liwan.access.service']._liwan_replace_assignments(self.approver, [])
        self.refused(sent, 'approval/approve', self.approver, 403, 'forbidden')
        self.assertEqual(self.get_order(sent)['state'], 'pending_approval')

    # ---- who may not review ----

    def test_the_sender_and_the_creator_of_an_order_cannot_review_it(self):
        sent = self.sent_order(creator=self.manager, sender=self.manager)
        self.assertFalse(self.get_order(sent, user=self.manager)['actions']['approve'])
        self.refused(sent, 'approval/approve', self.manager, 403, 'forbidden')
        self.refused(sent, 'approval/reject', self.manager, 403, 'forbidden', comment='no')
        # The approvers who are neither decide it.
        self.assertEqual(self.approve(sent, user=self.approver)['state'], 'approved')

    def test_a_sender_who_is_not_the_creator_cannot_review_either(self):
        order = self.create_order(user=self.buyer)
        sent = self.act(order, 'submit-approval', user=self.manager)
        self.refused(sent, 'approval/approve', self.manager, 403, 'forbidden')

    # ---- the freeze ----

    def test_an_order_in_approval_is_frozen_while_pending_and_once_approved(self):
        sent = self.sent_order()
        patch = f"{ORDERS}/{sent['id']}"
        for stage in ('pending', 'approved'):
            with self.subTest(stage=stage):
                response = self.api_as(self.buyer, 'PATCH', patch, {'revision': sent['revision'], 'note': 'x'})
                self.assert_refused(response, 422, 'approval_frozen')
                order = self.fresh(sent)
                with self.assertRaises(LiwanAccessRule) as frozen:
                    order.with_user(self.buyer).write({'partner_id': self.env['res.partner'].create({'name': 'Other vendor'}).id})
                self.assertEqual(frozen.exception.code, 'approval_frozen')
                with self.assertRaises(LiwanAccessRule):
                    order.order_line.with_user(self.buyer).write({'price_unit': 1.0})
                with self.assertRaises(LiwanAccessRule):
                    order.with_user(self.buyer).unlink()
                if stage == 'pending':
                    sent = self.approve(sent)

    def test_the_stamp_holds_only_while_the_order_is_what_was_approved(self):
        approved = self.approve(self.sent_order())
        self.env.cr.execute('UPDATE purchase_order_line SET price_unit = price_unit + 1 WHERE order_id = %s', [approved['id']])
        self.env.invalidate_all()
        self.refused(approved, 'confirm', self.buyer, 422, 'approval_stale')
        self.assertEqual(self.fresh(approved).state, 'draft')

    def test_an_order_changed_after_it_was_sent_cannot_be_approved(self):
        sent = self.sent_order()
        self.env.cr.execute('UPDATE purchase_order_line SET product_qty = product_qty + 1 WHERE order_id = %s', [sent['id']])
        self.env.invalidate_all()
        self.refused(sent, 'approval/approve', self.approver, 422, 'approval_stale')
        self.assertEqual(self.request_of(sent).state, 'pending')

    # ---- the stamp is not reusable ----

    def test_a_cancelled_approved_order_gives_up_its_stamp(self):
        approved = self.approve(self.sent_order())
        cancelled = self.act(approved, 'cancel')
        self.assertEqual(cancelled['state'], 'cancelled')
        self.assertFalse(self.fresh(cancelled).liwan_approval_request_id)
        self.assertEqual(self.request_of(cancelled).state, 'done')
        self.refused(cancelled, 'confirm', self.buyer, 422, 'invalid_state')

    def test_withdrawing_an_approved_order_takes_its_stamp_with_it(self):
        approved = self.approve(self.sent_order())
        back = self.withdraw(approved)
        self.assertEqual((back['state'], back['approval']['state'], back['approval']['request_id']), ('draft', None, None))
        self.refused(back, 'confirm', self.buyer, 422, 'approval_required')
        self.assertTrue(self.get_order(back)['actions']['edit'])
        self.assertEqual(self.request_of(back).state, 'done')

    def test_a_pending_order_is_withdrawn_by_its_sender_or_its_buyer_and_only_by_them(self):
        order = self.create_order(user=self.buyer)
        sent = self.act(order, 'submit-approval', user=self.manager)
        self.refused(sent, 'approval/withdraw', self.buyer_two, 403, 'forbidden')
        back = self.withdraw(sent, user=self.buyer)
        self.assertEqual(back['state'], 'draft')
        self.assertEqual(self.request_of(back).state, 'withdrawn')
        again = self.act(back, 'submit-approval', user=self.manager)
        self.assertEqual(self.withdraw(again, user=self.manager)['state'], 'draft')

    def test_an_order_in_approval_must_be_withdrawn_before_it_is_cancelled(self):
        sent = self.sent_order()
        self.refused(sent, 'cancel', self.buyer, 422, 'invalid_state')

    # ---- the policy and the process ----

    def test_a_pending_request_stays_decidable_after_the_policy_is_switched_off(self):
        sent = self.sent_order()
        self.set_approval('off')
        self.refused(sent, 'confirm', self.buyer, 422, 'approval_required')
        approved = self.approve(sent)
        self.assertEqual(approved['state'], 'approved')
        self.assertEqual(self.act(approved, 'confirm')['state'], 'confirmed')

    def test_an_order_cannot_be_sent_without_a_published_process(self):
        self.archive_process()
        order = self.create_order()
        self.refused(order, 'submit-approval', self.buyer, 422, 'approval_process_missing')

    def test_an_order_cannot_be_sent_to_a_process_nobody_can_decide(self):
        self.archive_process()
        self.seed_approval_process([self.approver])
        self.env['liwan.access.service']._liwan_replace_assignments(self.approver, [])
        order = self.create_order()
        self.refused(order, 'submit-approval', self.buyer, 422, 'approval_process_missing')

    def test_an_approval_mode_needs_a_published_process(self):
        self.archive_process()
        self.manage_every_branch(self.manager)
        response = self.api_as(self.manager, 'PATCH', SETTINGS, {'revision': 1, 'order_approval': 'above_threshold', 'order_threshold': 5})
        self.assert_refused(response, 422, 'approval_process_missing', 'order_approval')
        self.assertEqual((self.settings().order_approval, self.settings().revision), ('always', 1))
        self.assertEqual(self.api_as(self.manager, 'PATCH', SETTINGS, {'revision': 1, 'order_approval': 'off'}).status_code, 200)

    def test_the_settings_carry_the_process_and_whether_it_can_decide(self):
        body = self.api_as(self.reader, 'GET', SETTINGS).json()
        self.assertEqual(body['approval'], {'process': {'id': self.process.id, 'name': self.process.name}, 'ready': True, 'blocked_companies': None})
        self.archive_process()
        self.seed_approval_process([self.approver])
        self.assertTrue(self.api_as(self.reader, 'GET', SETTINGS).json()['approval']['ready'])
        self.env['liwan.access.service']._liwan_replace_assignments(self.approver, [])
        self.assertFalse(self.api_as(self.reader, 'GET', SETTINGS).json()['approval']['ready'])

    def test_the_default_process_has_two_stages_of_the_approvers_and_is_made_once(self):
        self.archive_process()
        response = self.api_as(self.manager, 'POST', DEFAULT_PROCESS, {})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(set(body), SETTINGS_KEYS)
        self.assertTrue(body['approval']['ready'])
        process = self.env['liwan.operation.process'].browse(body['approval']['process']['id'])
        self.assertEqual((process.state, process.purpose, process.execution_kind, len(process.step_ids)), ('published', 'work', 'purchase_order', 2))
        self.assertEqual({step.reviewer_resolver for step in process.step_ids}, {'purchase_approvers'})
        self.assert_refused(self.api_as(self.manager, 'POST', DEFAULT_PROCESS, {}), 409, 'conflict')
        sent = self.sent_order()
        self.assertEqual(self.approve(self.approve(sent, user=self.approver), user=self.approver_two)['state'], 'approved')

    def test_only_a_settings_manager_of_the_root_company_makes_the_default_process(self):
        self.archive_process()
        for user in (self.buyer, self.approver, self.reader):
            self.assert_refused(self.api_as(user, 'POST', DEFAULT_PROCESS, {}), 403, 'forbidden')
        self.assert_refused(self.api_as(self.branch_manager, 'POST', DEFAULT_PROCESS, {}), 403, 'forbidden')
        self.assert_refused(self.api_as(self.manager, 'POST', DEFAULT_PROCESS, {'x': 1}), 422, 'invalid', 'x')
        self.assertFalse(self.env['liwan.operation.process'].search_count([('state', '=', 'published'), ('execution_kind', '=', 'purchase_order')]))

    def as_manager(self, process):
        return process.with_user(self.manager).with_company(self.company)

    def assert_in_use(self, process):
        with self.assertRaises(LiwanAccessRule) as in_use:
            process.action_archive(process.revision)
        self.assertEqual((in_use.exception.code, in_use.exception.status), ('process_in_use', 422))

    def test_the_process_cannot_be_archived_while_the_policy_sends_orders_to_it(self):
        self.assert_in_use(self.as_manager(self.process))
        self.assertEqual(self.process.state, 'published')

    def test_the_process_cannot_be_archived_while_an_order_waits_on_it(self):
        self.sent_order()
        self.set_approval('off')
        self.assert_in_use(self.as_manager(self.process))

    def test_the_process_is_archived_once_nothing_needs_it(self):
        self.set_approval('off')
        process = self.as_manager(self.process)
        process.action_archive(process.revision)
        self.assertEqual(self.process.state, 'archived')

    def test_a_company_has_one_published_work_process_whose_named_reviewers_may_approve(self):
        with self.assertRaises(ValidationError):
            self.seed_approval_process()
        self.archive_process()
        with self.assertRaises(ValidationError):
            self.env['liwan.operation.process']._operations_seed(
                self.company, {'name': 'Employee affairs', 'execution_kind': 'purchase_order', 'purpose': 'employee'},
                [{'name': 'Stage', 'reviewer_ids': [], 'resolver': 'purchase_approvers'}],
            )
        with self.assertRaises(ValidationError):
            self.seed_approval_process([self.buyer])

    def test_the_approval_hooks_are_not_reachable_without_the_services(self):
        with self.assertRaises(AccessError):
            self.env['liwan.operation.request'].with_user(self.buyer).create({
                'name': 'Direct', 'process_id': self.process.id, 'target_id': self.purchase_order().id,
            })
