# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A customer with an order, a quotation or an online transaction of its own is not attached to a company."""
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

from .test_contact_orders import WRITER_GROUPS, ContactOrdersCase
from odoo.addons.liwan_core.models.access_service import LiwanAccessRule


@tagged('post_install', '-at_install', 'liwan')
class TestCompanyJoin(ContactOrdersCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.writer = new_test_user(cls.env, login='company_join_writer', groups=WRITER_GROUPS)
        cls.branch = cls.env['res.company'].create({'name': 'Join branch', 'parent_id': cls.env.company.id})

    def transaction_of(self, partner, state):
        transaction = self.paymob_transaction(30.0, partner_id=partner.id)
        transaction.state = state
        return transaction

    def cancelled(self, order):
        order._action_cancel()
        self.assertEqual(order.state, 'cancel')

    def join(self, partner, company=None):
        """The writer, who sees no order or transaction, attaches ``partner``."""
        with self.assertRaises(AccessError):
            self.env['sale.order'].with_user(self.writer).search_count([])
        self.parties.with_user(self.writer)._liwan_update(partner.with_user(self.writer), {'parent_id': (company or self.new).id})
        self.env.invalidate_all()

    def test_a_customer_with_documents_is_refused(self):
        kinds = {
            'quotation': self.order_of,
            'sent quotation': lambda partner: self.order_of(partner).action_quotation_sent(),
            'sales order': lambda partner: self.order_of(partner).action_confirm(),
            'order of its contact': lambda partner: self.order_of(
                self.env['res.partner'].create({'name': 'Below', 'parent_id': partner.id, 'liwan_party': True}),
            ),
            'order of another branch': lambda partner: self.env['sale.order'].create({
                'partner_id': partner.id, 'company_id': self.branch.id,
            }),
            'started transaction': lambda partner: self.transaction_of(partner, 'draft'),
            'paid transaction': lambda partner: self.transaction_of(partner, 'done'),
        }
        for kind, make in kinds.items():
            with self.subTest(kind=kind):
                person = self.parties._liwan_create({'name': 'Erin'})
                make(person)
                with self.assertRaises(LiwanAccessRule) as refused:
                    self.join(person)
                self.assertEqual((refused.exception.code, refused.exception.status), ('customer_has_documents', 422))
                self.assertEqual(person.commercial_partner_id, person)

    def test_a_customer_with_none_or_only_cancelled_ones_joins(self):
        kinds = {
            'none': lambda partner: None,
            'cancelled order': lambda partner: self.cancelled(self.order_of(partner)),
            'cancelled transaction': lambda partner: self.transaction_of(partner, 'cancel'),
            'failed transaction': lambda partner: self.transaction_of(partner, 'error'),
        }
        for kind, make in kinds.items():
            with self.subTest(kind=kind):
                person = self.parties._liwan_create({'name': 'Erin'})
                make(person)
                self.join(person)
                self.assertEqual(person.commercial_partner_id, self.new)

    def test_a_contact_detached_by_mistake_goes_back(self):
        """What it ordered and paid for its company stayed with the company, so none of it is its own."""
        self.pay(self.online_order(), 40.0)
        self.leave(parent_id=False)
        self.join(self.contact, self.old)
        self.assertEqual(self.contact.commercial_partner_id, self.old)
