# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Remove the stock Odoo identity from system mail data: periodic digest mail, the sign-up reminder mail,
the OdooBot sender partner and the OdooBot chat greeting."""
from odoo import models

PLATFORM_NAME = 'نظام ليوان'
STOCK_CRON_XMLIDS = (
    'digest.ir_cron_digest_scheduler_action',
    'auth_signup.ir_cron_auth_signup_send_pending_user_reminder',
)


def _identity_email(env):
    """The platform no-reply address, or ``False`` when none is configured or it still names Odoo."""
    sender = env['liwan.outbound.mail']._liwan_sender()
    return sender if sender and 'odoo' not in sender.lower() else False


def clean_stock_mail_identity(env):
    """Idempotent: a second run writes nothing. Runs as the superuser (registry load and migration)."""
    for xmlid in STOCK_CRON_XMLIDS:
        cron = env.ref(xmlid, raise_if_not_found=False)
        if cron and cron.active:
            cron.active = False
    if 'digest.digest' in env:
        digests = env['digest.digest'].with_context(active_test=False).search([('state', '!=', 'deactivated')])
        if digests:
            digests.write({'state': 'deactivated'})
    partner = env.ref('base.partner_root', raise_if_not_found=False)
    if partner:
        values = {'name': PLATFORM_NAME, 'email': _identity_email(env), 'image_1920': False}
        changed = {key: value for key, value in values.items() if partner[key] != value}
        if changed:
            partner.write(changed)
    if 'odoobot_state' in env['res.users']._fields:
        users = env['res.users'].with_context(active_test=False).search([('odoobot_state', '!=', 'disabled')])
        if users:
            users.write({'odoobot_state': 'disabled'})


class LiwanStockMailCleanup(models.AbstractModel):
    """Runs the cleanup on every registry load, after all modules are loaded.

    ``digest`` and ``auth_signup`` are no dependency of this addon, so they may be installed after it (or
    re-create their cron on upgrade); only a hook that runs after the last module has loaded sees them.
    """
    _name = 'liwan.stock.mail.cleanup'
    _description = 'LiwanOS stock mail identity cleanup'
    _liwan_scope = 'global'

    def _register_hook(self):
        super()._register_hook()
        clean_stock_mail_identity(self.env)
