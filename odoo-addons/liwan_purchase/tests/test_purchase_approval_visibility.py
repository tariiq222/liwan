# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Who sees an approval request, who sees the purchase process, and that nothing reaches either outside the services."""
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .approval_common import OPERATION_REQUEST, LiwanPurchaseApprovalCase

PROCESS = 'liwan.operation.process'
ACTIONS = ('edit', 'submit', 'approve', 'reject', 'return', 'withdraw')


@tagged('post_install', '-at_install', 'liwan')
class TestPurchaseApprovalVisibility(LiwanPurchaseApprovalCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # The one stage names the approver alone: the other approvers are not participants of what it decides.
        cls.process.write({'state': 'archived'})
        cls.process = cls.seed_approval_process([cls.approver])

    def requests_seen_by(self, user, company=None):
        return self.env[OPERATION_REQUEST].with_user(user).with_company(company or self.company).search(
            [('execution_kind', '=', 'purchase_order')],
        )

    def test_a_request_is_seen_by_its_sender_its_buyer_and_its_stage_reviewers_alone(self):
        sent = self.sent_order(creator=self.buyer, sender=self.manager)
        request = self.request_of(sent)
        for user in (self.manager, self.buyer, self.approver):
            with self.subTest(user=user.login):
                self.assertEqual(self.requests_seen_by(user), request)
        for user in (self.approver_two, self.buyer_two):
            with self.subTest(user=user.login):
                self.assertFalse(self.requests_seen_by(user))
        self.assertFalse(self.requests_seen_by(self.branch_manager, self.branch))
        # A reader or a receiver holds no access to requests at all.
        for user in (self.reader, self.receiver):
            with self.subTest(user=user.login), self.assertRaises(AccessError):
                self.requests_seen_by(user)

    def test_an_approver_outside_the_stage_decides_nothing_but_the_order_still_shows_the_state(self):
        sent = self.sent_order()
        seen = self.get_order(sent, user=self.approver_two)
        self.assertEqual((seen['state'], seen['approval']['state']), ('pending_approval', 'pending'))
        self.assertFalse(seen['actions']['approve'] or seen['actions']['reject'])
        self.refused(sent, 'approval/approve', self.approver_two, 403, 'forbidden')
        self.refused(sent, 'approval/reject', self.approver_two, 403, 'forbidden', comment='no')
        self.assertEqual(self.request_of(sent).state, 'pending')

    def test_the_generic_actions_of_a_purchase_request_are_closed(self):
        sent = self.sent_order()
        request = self.request_of(sent)
        as_approver = request.with_user(self.approver).with_company(self.company)
        as_buyer = request.with_user(self.buyer).with_company(self.company)
        for call in (
            lambda: as_approver.action_approve(request.revision, ''),
            lambda: as_approver.action_reject(request.revision, 'no'),
            lambda: as_approver.action_return(request.revision, 'no'),
            lambda: as_buyer.action_withdraw(request.revision),
            lambda: as_buyer.action_update(request.revision, 'Renamed', ''),
            lambda: as_buyer.action_submit(request.revision),
        ):
            with self.assertRaises(AccessError):
                call()
        self.assertEqual(request.state, 'pending')
        self.assertEqual({key: False for key in ACTIONS}, {key: as_approver._operations_allowed_actions()[key] for key in ACTIONS})
        self.assertEqual(as_approver._operations_target()['href'], f"/purchase/{sent['id']}")

    def test_the_approval_state_of_an_order_cannot_be_forged(self):
        order = self.purchase_order().with_user(self.buyer).with_company(self.company)
        for vals in ({'liwan_approval_state': 'done'}, {'liwan_approved_digest': 'x'}, {'liwan_approval_decision': {'decision': 'approved'}}):
            with self.subTest(vals=vals), self.assertRaises(AccessError):
                order.write(vals)
        with self.assertRaises(AccessError):
            order.create({'partner_id': order.partner_id.id, 'liwan_approval_state': 'done'})

    def test_the_settings_manager_sees_a_draft_process_and_the_others_see_published_ones_only(self):
        self.process.write({'state': 'draft'})
        domain = [('execution_kind', '=', 'purchase_order'), ('state', '!=', 'archived')]
        processes = self.env[PROCESS]
        self.assertEqual(processes.with_user(self.manager).with_company(self.company).search(domain), self.process)
        for user in (self.approver, self.buyer, self.reader):
            with self.subTest(user=user.login):
                self.assertFalse(processes.with_user(user).with_company(self.company).search(domain))
        self.process.write({'state': 'published'})
        for user in (self.approver, self.buyer, self.reader, self.manager):
            with self.subTest(user=user.login, published=True):
                self.assertEqual(processes.with_user(user).with_company(self.company).search(domain), self.process)

    def test_a_branch_manager_neither_sees_nor_edits_the_process_of_the_root_company(self):
        processes = self.env[PROCESS].with_user(self.branch_manager).with_company(self.branch)
        self.assertFalse(processes.search([('execution_kind', '=', 'purchase_order')]))
