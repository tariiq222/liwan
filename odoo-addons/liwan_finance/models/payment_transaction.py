# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models


class PaymentTransaction(models.Model):
    _inherit = 'payment.transaction'

    def _post_process(self):
        """Post what a confirmed online transaction posts (its draft invoices, its payment) as the ``gateway_payment``
        kind: the customer paid already, so the callback of the provider cannot be refused for a locked period and
        Odoo moves the dates as it always did. Transactions of any other state post nothing and keep stock's path."""
        done = self.filtered(lambda tx: tx.state == 'done')
        kind = self.env['account.move']._liwan_posting_kinds()['gateway_payment']
        super(PaymentTransaction, done.with_context(liwan_posting_kind=kind))._post_process()
        return super(PaymentTransaction, self - done)._post_process()
