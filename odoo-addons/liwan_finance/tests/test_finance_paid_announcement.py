# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The stored announcement of a paid invoice: written with the claim whoever listens, and the source of the event."""
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .paid_event_common import ANNOUNCEMENT, CUSTOMER_REF, PaidEventMixin
from .write_common import LiwanFinanceWriteCase
from odoo.addons.liwan_api.tests.common import set_probe_feature
from odoo.addons.liwan_finance.serializers.paid_invoice import dump_paid_invoice_data

UNDO = 'undo the transaction'


@tagged('post_install', '-at_install', 'liwan')
class TestFinancePaidAnnouncement(PaidEventMixin, LiwanFinanceWriteCase):

    def only_announcement(self, move):
        announcement = self.announcements(move)
        self.assertEqual(len(announcement), 1)
        return announcement

    def content(self, move):
        announcement = self.only_announcement(move)
        return (
            announcement.customer_external_ref,
            [(line.position, line.product_code, line.quantity) for line in announcement.line_ids],
        )

    # --- what is stored --------------------------------------------------------------------------------

    def test_the_announcement_stores_what_the_event_says(self):
        move = self.make_move(lines=[
            self.line(self.credit, 2, sequence=20), self.line(self.crm, 5, sequence=10), self.line(self.codeless, 0.1, sequence=30),
        ])
        self.assertFalse(self.announcements(move))
        self.settle(move)
        self.env.flush_all()
        self.env.invalidate_all()
        announcement = self.only_announcement(move)
        self.assertEqual(announcement.announced_at, move.liwan_paid_announced_at)
        self.assertEqual(announcement.announced_at.microsecond, 0)
        self.assertEqual((announcement.company_id, announcement.line_ids.company_id), (self.company, self.company))
        self.assertEqual(self.content(move), (
            CUSTOMER_REF, [(0, 'APP-CRM', 5), (1, 'AI-CREDIT-100', 2), (2, False, 0.1)],
        ))
        self.assertEqual(dump_paid_invoice_data(announcement), self.data_of(self.only_event()))

    def test_later_changes_do_not_alter_it(self):
        move = self.make_move(lines=[self.line(self.crm, 5), self.line(self.credit, 2)])
        self.settle(move)
        said = self.data_of(self.only_event())
        self.credit_note(move, [self.line(self.crm, 5)])
        self.crm.default_code = 'APP-RENAMED'
        self.customer.ref = 'CUST-NEW'
        self.env.flush_all()
        self.env.invalidate_all()
        self.assertEqual(dump_paid_invoice_data(self.only_announcement(move)), said)
        self.assertNotEqual(move._liwan_paid_event_data(), said)

    def test_an_invoice_with_every_line_credited_has_an_announcement_without_lines(self):
        move = self.make_move(lines=[self.line(self.crm, 5)])
        self.credit_note(move, [self.line(self.crm, 5, price_unit=10)])
        self.settle(move)
        self.assertEqual(self.content(move), (CUSTOMER_REF, []))
        self.assertEqual(dump_paid_invoice_data(self.only_announcement(move))['lines'], [])

    def test_the_defaults_of_the_callers_context_are_not_stored(self):
        move = self.make_move()
        self.settle(move)
        self.unannounce(move)
        move.with_context(default_company_id=self.other_company.id, default_customer_external_ref='x')._liwan_announce_paid()
        self.assertEqual((self.only_announcement(move).company_id, self.content(move)[0]), (self.company, CUSTOMER_REF))

    def test_what_an_unannounced_invoice_would_say_needs_no_announcement(self):
        move = self.make_move()
        self.assertEqual(move._liwan_paid_event_data(), {
            'invoice_id': move.id, 'customer_external_ref': CUSTOMER_REF, 'lines': [{'product_code': 'APP-CRM', 'quantity': 2}],
        })
        self.assertFalse(self.announcements(move))

    # --- when it is stored -----------------------------------------------------------------------------

    def test_it_is_stored_when_nobody_listens(self):
        def no_endpoint():
            self.endpoints[self.company].unlink()

        def disabled_endpoint():
            self.endpoints[self.company].state = 'disabled'

        def closed(feature):
            return lambda: set_probe_feature(self, key=feature, enabled=False)

        for name, close in {
            'disabled endpoint': disabled_endpoint, 'no endpoint': no_endpoint,
            'integrations closed': closed('integrations.enabled'), 'finance closed': closed('finance.enabled'),
        }.items():
            with self.subTest(name):
                move = self.make_move()
                close()
                self.settle(move)
                self.assertFalse(self.events())
                self.assertEqual(self.content(move), (CUSTOMER_REF, [(0, 'APP-CRM', 2)]))

    def test_a_rollback_leaves_none(self):
        move = self.make_move()
        with self.assertRaises(RuntimeError), self.env.cr.savepoint():
            self.settle(move)
            self.assertTrue(self.announcements(move))
            raise RuntimeError(UNDO)
        self.env.invalidate_all()
        self.assertFalse(self.announcements(move))
        self.settle(move)
        self.only_announcement(move)

    def test_paying_again_changes_nothing(self):
        move = self.make_move()
        self.settle(move)
        announcement = self.only_announcement(move)
        announced = announcement.announced_at
        move.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable').remove_move_reconcile()
        self.settle(move)
        move._invoice_paid_hook()
        self.assertEqual((self.only_announcement(move), announcement.announced_at), (announcement, announced))

    def test_invoices_paid_together_have_their_own_announcement(self):
        moves = self.make_move() | self.make_move(lines=[self.line(self.credit, 3)])
        self.settle_together(moves)
        self.assertEqual(self.announcements(moves).move_id, moves)
        self.assertEqual(len(set(self.announcements(moves).mapped('announced_at'))), 1)
        self.assertEqual([self.content(move)[1] for move in moves], [[(0, 'APP-CRM', 2)], [(0, 'AI-CREDIT-100', 3)]])

    def test_a_bill_and_a_credit_note_have_none(self):
        refund = self.make_move('out_refund')
        self.settle(refund)
        self.assertFalse(self.announcements(refund))

    def test_a_deleted_invoice_takes_its_announcement_with_it(self):
        move = self.make_move(lines=[self.line(self.crm, 1, price_unit=0)])
        announcement = self.only_announcement(move)
        line = announcement.line_ids
        move.button_draft()
        move.with_context(force_delete=True).unlink()
        self.env.invalidate_all()
        self.assertFalse(announcement.exists() or line.exists())

    # --- who may touch it ------------------------------------------------------------------------------

    def test_nobody_writes_it(self):
        move = self.make_move()
        self.settle(move)
        announcement = self.only_announcement(move).with_user(self.manager)
        with self.assertRaises(AccessError):
            announcement.write({'customer_external_ref': 'x'})
        with self.assertRaises(AccessError):
            self.env[ANNOUNCEMENT].with_user(self.manager).create({'move_id': move.id})
        groups = self.env['ir.model.access'].search([
            ('model_id.model', '=like', f'{ANNOUNCEMENT}%'), '|', ('perm_write', '=', True), ('perm_create', '=', True),
        ])
        self.assertFalse(groups)
