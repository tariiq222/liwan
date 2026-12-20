# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Fixtures of the approval tests: a published one-stage process of the approvers, a second approver and buyer, and the
routes of the approval."""
from .order_common import ORDERS, LiwanPurchaseOrderCase

OPERATION_REQUEST = 'liwan.operation.request'


class LiwanPurchaseApprovalCase(LiwanPurchaseOrderCase):
    """The order fixture plus the approval process: approval is ``always`` unless a test says otherwise."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.approver_two = cls.custom_user('purchase_approver_two', ['purchase.orders.read', 'purchase.orders.approve'])
        cls.buyer_two = cls._member('purchase_buyer_two', cls.company, 'liwan_purchase.role_purchase_buyer')
        cls.process = cls.seed_approval_process()

    def setUp(self):
        super().setUp()
        self.set_approval('always')

    def sent_order(self, sender=None, creator=None, body=None):
        """A draft of ``creator`` (the buyer) sent for approval by ``sender`` (the creator): the order as the sender reads it."""
        order = self.create_order(user=creator, body=body)
        return self.act(order, 'submit-approval', user=sender or creator or self.buyer)

    def approve(self, order, user=None, expect=200):
        return self.act(order, 'approval/approve', user=user or self.approver, expect=expect)

    def reject(self, order, comment='Too expensive', user=None, expect=200, **extra):
        return self.act(order, 'approval/reject', user=user or self.approver, expect=expect, comment=comment, **extra)

    def withdraw(self, order, user=None, expect=200):
        return self.act(order, 'approval/withdraw', user=user or self.buyer, expect=expect)

    def refused(self, order, action, user, status, code, **extra):
        response = self.api_as(user, 'POST', f"{ORDERS}/{order['id']}/{action}", {'revision': order['revision'], **extra})
        self.assert_refused(response, status, code)
        return response

    def fresh(self, order):
        """The order record read afresh, after routes ran in the same transaction."""
        self.env.invalidate_all()
        return self.record(order)

    def request_of(self, order):
        """The latest approval request of the order, as the superuser."""
        self.env.invalidate_all()
        return self.env[OPERATION_REQUEST].search([('purchase_order_id', '=', order['id'])], order='id desc', limit=1)

    def archive_process(self):
        self.process.write({'state': 'archived'})
