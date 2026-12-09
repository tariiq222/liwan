# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Stock security alerts of ``mail`` for credential changes made through the protected account operations.

It lives here, not in ``liwan_core``: ``mail`` defines ``_notify_security_setting_update`` without calling
``super()``, and a module loads after its dependencies, so an override only wins from a module that depends on ``mail``.
"""
from odoo import models

from odoo.addons.liwan_core.models.res_users import USER_WRITE_MARKER

# Credential fields whose stock security alert the protected account operations replace with the audit log.
SECURITY_NOTIFIED_FIELDS = frozenset({'password', 'login', 'email'})


class LiwanNotifyResUsers(models.Model):
    _inherit = 'res.users'

    def _notify_security_setting_update(self, subject, content, mail_values=None, **kwargs):
        marker = self.env.cr.precommit.data.get(USER_WRITE_MARKER, {})
        protected_credential_change = self.ids and all(
            SECURITY_NOTIFIED_FIELDS & marker.get(user_id, set()) for user_id in self.ids
        )
        if protected_credential_change:
            # Stock mail falls back to reading base.user_root when neither the
            # company nor the acting administrator has a sender address. That
            # cross-company read must stay denied. LiwanOS password, login and
            # email changes are instead recorded in the immutable access audit
            # and revoke existing sessions; the "email changed" alert would also
            # go to the address an administrator just corrected.
            return self.env['mail.mail']
        return super()._notify_security_setting_update(
            subject, content, mail_values=mail_values, **kwargs,
        )
