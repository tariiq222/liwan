# Part of Odoo. See LICENSE file for full copyright and licensing details.


def migrate(cr, version):
    """Mark every customer invoice that is already paid as announced, so the history is never sent as events.

    ``finance.invoice.paid`` is emitted when an invoice becomes paid from now on. Only rows without a mark are set, so
    the script is idempotent.
    """
    if not version:
        return
    cr.execute(
        "UPDATE account_move SET liwan_paid_announced_at = (now() AT TIME ZONE 'UTC') "
        "WHERE move_type = 'out_invoice' AND state = 'posted' AND payment_state IN ('paid', 'in_payment') "
        "AND liwan_paid_announced_at IS NULL",
    )
