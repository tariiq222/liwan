# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models

from odoo.addons.liwan_core.models.access_service import LiwanAccessRule


def _refuse(code, message, field=None, details=None):
    raise LiwanAccessRule(code, message, field=field, status=422, details=details)


class LiwanPurchaseReceiptService(models.AbstractModel):
    """One-step receiving of a confirmed purchase order: the quantity received per line, in one transaction.

    A goods line is received through the stock engine: the waiting receipt's move takes the quantity and stock's own
    validation does the rest, a part leaving a backorder for what is still to come (the validation's answer, a wizard,
    is not for an API caller and is ignored; the receipt must be done). A service line has no receipt: its received
    quantity is written and the order's chatter keeps the note. Everything runs as the caller, with no elevation.
    """

    _name = 'liwan.purchase.receipt.service'
    _description = 'LiwanOS Purchasing receipt service'

    @api.model
    def _liwan_receive(self, order_id, entries, revision):
        """Receive ``entries`` (``[{index, line_id, quantity}]``) of the order read at ``revision``.

        409 on a stale revision or a busy order, 422 ``invalid_state`` unless the order is confirmed, 422 ``invalid`` on
        a line that is not a product line of the order and 422 ``over_receipt`` on a quantity above what is still to
        receive. A refusal changes nothing.
        """
        order = self.env['liwan.purchase.order.service']._liwan_locked(order_id, revision)
        if order._liwan_wire_state() != 'confirmed':
            _refuse('invalid_state', 'only a confirmed order can be received')
        lines = order._liwan_product_lines()
        plan = [(self._liwan_line(entry, lines), entry['quantity'], f"lines.{entry['index']}") for entry in entries]
        for line, quantity, field in plan:
            remaining = line.product_qty - line.qty_received
            if line.product_uom_id.compare(quantity, remaining) > 0:
                _refuse(
                    'over_receipt', 'a line cannot be received for more than what is still to receive',
                    field=f'{field}.quantity', details={'max_quantity': max(remaining, 0.0)},
                )
        goods = [(line, quantity, field) for line, quantity, field in plan if line.product_id.type == 'consu']
        for line, quantity, _field in plan:
            if line.product_id.type != 'consu':
                line.write({'qty_received': line.qty_received + quantity})
        self._liwan_receive_goods(goods)
        self.env.flush_all()
        order.invalidate_recordset()
        order._liwan_bump_revision()
        order.message_post(body=self.env._(
            'Received: %s.', ', '.join(f'{line.product_id.display_name} x {quantity:g}' for line, quantity, _field in plan),
        ))
        return order

    @api.model
    def _liwan_line(self, entry, lines):
        """The product line ``entry['line_id']`` of the order, else 422 ``invalid`` on its ``line_id``."""
        line = lines.filtered(lambda candidate: candidate.id == entry['line_id'])
        if not line:
            _refuse('invalid', 'the line is not a line of this order', field=f"lines.{entry['index']}.line_id")
        return line

    @api.model
    def _liwan_receive_goods(self, goods):
        """Receive the goods ``[(line, quantity, field)]``: set the done quantity of each line's waiting moves, then
        validate each receipt that takes something, leaving what is not received to a backorder."""
        moves_by_line = {}
        for line, quantity, field in goods:
            moves, left = self._liwan_open_moves(line), quantity
            taken = {}
            for move in moves:
                take = min(left, move.product_uom_qty)
                taken[move] = take
                left -= take
            if line.product_uom_id.compare(left, 0.0) > 0:
                _refuse('invalid_state', 'no receipt is waiting for this line', field=f'{field}.quantity')
            moves_by_line[line] = taken
        quantities = {move: take for taken in moves_by_line.values() for move, take in taken.items()}
        pickings = self.env['stock.picking']
        for move, take in quantities.items():
            if take > 0:
                pickings |= move.picking_id
        for picking in pickings:
            for move in picking.move_ids.filtered(lambda candidate: candidate.state not in ('done', 'cancel')):
                move.quantity = quantities.get(move, 0.0)
                move.picked = move.quantity > 0
        for picking in pickings:
            picking.with_context(skip_backorder=True).button_validate()
            if picking.state != 'done':
                _refuse('invalid_state', 'the receipt could not be completed')

    @api.model
    def _liwan_open_moves(self, line):
        """The moves of ``line`` still waiting to be received, oldest first."""
        return line.move_ids.filtered(
            lambda move: move.state not in ('done', 'cancel')
            and move.product_id == line.product_id
            and move.picking_id
            and not move._is_purchase_return(),
        ).sorted('id')
