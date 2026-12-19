# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    def _get_sale_stock_move(self):
        """No delivery moves for these lines unless the tenant's deliveries are on (``liwan.inventory.settings``).

        ``stock_account`` asks every posted sales document for the stock moves of its lines
        (``account.move._post``, stock_account/models/account_move.py:42), and ``sale_stock`` answers by reading
        ``sale_line_ids.move_ids``, so a caller whose Sales visibility hides the order (a finance manager posting what Sales
        sold) is refused with a 403 on posting, whatever the product. While deliveries are off no sale line has a move
        (``sale.order.line._action_launch_stock_rule``), so there is nothing to read and the order is not read.
        """
        if not self.env['liwan.inventory.settings']._liwan_delivery_pickings_enabled(self.env.company):
            return self.env['stock.move']
        return super()._get_sale_stock_move()
