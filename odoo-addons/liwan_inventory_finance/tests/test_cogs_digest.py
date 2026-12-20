# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""An approved customer invoice of a real-time storable product still posts, and still reads as approved, once stock adds its
cost-of-goods lines at posting (the approval digest hashes every line, ``liwan_finance/models/approval_control.py``)."""
from unittest.mock import patch

from odoo import Command, fields
from odoo.tests import tagged

from .common import FINANCE_MANAGER, InventoryFinanceCase
from odoo.addons.liwan_inventory.tests.stock_support import (
    make_receipt,
    storable_product,
    validate,
)

FINANCE_SETTINGS = '/api/v1/finance/settings'
INVOICES = '/api/v1/finance/invoices'


@tagged('post_install', '-at_install', 'liwan')
class TestCogsDigest(InventoryFinanceCase):
    """The poster holds finance roles only, no Sales role: the case I4 must keep in mind (``i1-constraints-for-i4-p1.md``)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.write({'liwan_vat_registered': True, 'anglo_saxon_accounting': True})
        zatca = cls.env.ref('l10n_sa_edi.edi_sa_zatca')
        cls.env['account.journal'].search([('company_id', '=', cls.company.id)]).edi_format_ids = [Command.unlink(zatca.id)]
        cls.customer = cls.env['res.partner'].create({'name': 'Cogs customer', 'liwan_party': True})
        cls.reviewer = cls.holder('ivf_reviewer', cls.company, FINANCE_MANAGER)
        cls.goods = storable_product(cls.env, 'Cogs goods', standard_price=40.0, list_price=100.0)

    def setUp(self):
        super().setUp()
        self.set_valuation('real_time', 'average')
        deliveries = patch.object(type(self.env['liwan.inventory.settings']), '_liwan_delivery_pickings_enabled', lambda _self, _company: True)
        deliveries.start()
        self.addCleanup(deliveries.stop)

    def delivered_invoice(self, quantity=3):
        """A draft customer invoice of a sale whose goods were delivered, dated today."""
        order = self.env['sale.order'].create({
            'partner_id': self.customer.id, 'company_id': self.company.id,
            'order_line': [Command.create({'product_id': self.goods.id, 'product_uom_qty': quantity, 'price_unit': 100.0})],
        })
        validate(make_receipt(self.env, order.warehouse_id, [(self.goods, 10)]))
        order.action_confirm()
        [picking] = order.picking_ids
        for move in picking.move_ids:
            move.quantity = move.product_uom_qty
            move.picked = True
        validate(picking)
        [invoice] = order._create_invoices()
        invoice.invoice_date = fields.Date.context_today(self.company)
        return invoice

    def configure(self, **payload):
        revision = self.api_as(self.owner, 'GET', FINANCE_SETTINGS).json()['revision']
        response = self.api_as(self.owner, 'PATCH', FINANCE_SETTINGS, {'revision': revision, **payload})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def require_approval(self):
        active = self.configure(modules={'approvals': True})
        process = self.api_as(self.owner, 'POST', '/api/v1/finance/approval-processes/customer_invoice/default', {'revision': active['revision']})
        self.assertEqual(process.status_code, 201, process.text)
        self.configure(policy={'customer_invoice': {'approval': 'always'}})

    def approve(self, invoice):
        path = f'{INVOICES}/{invoice.id}/approval'
        detail = self.api_as(self.owner, 'GET', f'{INVOICES}/{invoice.id}').json()
        submitted = self.api_as(self.owner, 'POST', f'{path}/submit', {'document_revision': detail['approval']['document_revision']})
        self.assertEqual(submitted.status_code, 201, submitted.text)
        approval = submitted.json()['approval']
        decided = self.api_as(self.reviewer, 'POST', f'{path}/approve', {key: approval[key] for key in ('request_id', 'revision')})
        self.assertEqual(decided.status_code, 200, decided.text)

    def test_an_approved_invoice_posts_with_its_cogs_lines_and_still_reads_as_approved(self):
        self.require_approval()
        invoice = self.delivered_invoice()
        self.assertFalse(invoice.line_ids.filtered(lambda line: line.display_type == 'cogs'))
        self.approve(invoice)
        posted = self.api_as(self.owner, 'POST', f'{INVOICES}/{invoice.id}/post', {})
        self.assertEqual(posted.status_code, 200, posted.text)
        self.fresh()
        self.assertEqual(invoice.state, 'posted')
        cogs = invoice.line_ids.filtered(lambda line: line.display_type == 'cogs')
        self.assertTrue(cogs, 'stock adds its cost-of-goods lines at posting')
        self.assertEqual(round(sum(cogs.mapped('debit')), 2), 120.0)
        detail = self.api_as(self.owner, 'GET', f'{INVOICES}/{invoice.id}').json()
        self.assertEqual(detail['approval']['status'], 'approved')
        self.assertEqual(detail['approval']['blocked_actions'], [])
        self.assertTrue(self.env['liwan.finance.audit.event'].search_count([('action', '=', 'approval_consumed'), ('res_id', '=', invoice.id)]))

    def test_without_an_approval_policy_the_same_invoice_posts_with_the_same_lines(self):
        invoice = self.delivered_invoice()
        posted = self.api_as(self.owner, 'POST', f'{INVOICES}/{invoice.id}/post', {})
        self.assertEqual(posted.status_code, 200, posted.text)
        self.assertTrue(self.fresh().env['account.move'].browse(invoice.id).line_ids.filtered(lambda line: line.display_type == 'cogs'))
