# Part of Odoo. See LICENSE file for full copyright and licensing details.


def migrate(cr, version):
    """Give every existing subscription the moment of its last revision bump: before this version a bump moved the write
    date, so that is the best record of it."""
    if not version:
        return
    cr.execute(
        "UPDATE liwan_subscription SET revised_at = date_trunc('second', COALESCE(write_date, create_date)) "
        "WHERE COALESCE(write_date, create_date) IS NOT NULL",
    )
