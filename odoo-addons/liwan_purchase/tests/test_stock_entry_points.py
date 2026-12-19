# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The stock entry points the order and receipt services call, pinned so that a stock rename fails here and not in a
customer's receipt."""
import inspect

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'liwan')
class TestStockEntryPoints(TransactionCase):

    def test_the_order_still_exposes_its_transition_and_status_hooks(self):
        order = self.env['purchase.order']
        for name in ('button_confirm', 'button_cancel', 'button_approve', '_approval_allowed', '_create_picking', 'lock_for_update'):
            self.assertTrue(callable(getattr(order, name, None)), name)
        for name in ('state', 'receipt_status', 'invoice_status', 'picking_ids', 'invoice_ids', 'partner_ref', 'date_planned', 'note', 'currency_id', 'picking_type_id'):
            self.assertIn(name, order._fields, name)
        self.assertEqual(dict(order._fields['state'].selection).keys() & {'draft', 'sent', 'to approve', 'purchase', 'cancel'}, {'draft', 'sent', 'to approve', 'purchase', 'cancel'})
        self.assertEqual({value for value, _label in order._fields['receipt_status'].selection}, {'pending', 'partial', 'full'})
        self.assertEqual({value for value, _label in order._fields['invoice_status'].selection}, {'no', 'to invoice', 'invoiced'})

    def test_the_line_still_holds_its_quantities_and_the_price_rules_the_service_relies_on(self):
        line = self.env['purchase.order.line']
        for name in ('product_qty', 'qty_received', 'qty_received_manual', 'qty_received_method', 'qty_invoiced', 'price_unit', 'technical_price_unit', 'move_ids', 'tax_ids', 'date_planned', 'product_uom_id'):
            self.assertIn(name, line._fields, name)
        self.assertTrue(callable(getattr(line, '_compute_price_unit_and_date_planned_and_name', None)))
        self.assertTrue(callable(getattr(line, '_prepare_add_missing_fields', None)))
        self.assertTrue(line._fields['qty_received'].store)

    def test_the_receipt_is_still_validated_the_way_the_service_calls_it(self):
        picking, move = self.env['stock.picking'], self.env['stock.move']
        self.assertTrue(callable(getattr(picking, 'button_validate', None)))
        self.assertEqual(list(inspect.signature(type(picking).button_validate).parameters), ['self'])
        self.assertIn('picking_type_code', picking._fields)
        for name in ('quantity', 'picked', 'product_uom_qty', 'purchase_line_id', 'picking_id', 'state'):
            self.assertIn(name, move._fields, name)
        self.assertTrue(callable(getattr(move, '_is_purchase_return', None)))
        # Another module (SMS) overrides the hook last, so the attribute alone is not stock's: look through every override.
        hooks = [inspect.getsource(klass.__dict__['_pre_action_done_hook']) for klass in type(picking).__mro__ if '_pre_action_done_hook' in klass.__dict__]
        self.assertTrue(any('skip_backorder' in source for source in hooks))

    def test_the_report_engine_still_takes_the_data_the_pdf_route_passes(self):
        parameters = list(inspect.signature(type(self.env['ir.actions.report'])._render_qweb_pdf).parameters)
        self.assertEqual(parameters[1:], ['report_ref', 'res_ids', 'data'])
        self.assertTrue(callable(getattr(self.env['ir.actions.report'], 'get_wkhtmltopdf_state', None)))
