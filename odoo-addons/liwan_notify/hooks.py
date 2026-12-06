# Part of Odoo. See LICENSE file for full copyright and licensing details.

from .models.stock_mail_cleanup import clean_stock_mail_identity


def post_init_hook(env):
    """A new database limits ``From`` to the platform domain before any tenant domain exists and sheds the stock Odoo mail identity."""
    env['liwan.mail.domain']._liwan_write_from_filter()
    clean_stock_mail_identity(env)
