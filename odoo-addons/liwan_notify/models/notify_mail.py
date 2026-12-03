# Part of Odoo. See LICENSE file for full copyright and licensing details.
import logging

from odoo import api, models

from odoo.addons.liwan_core.models.mail_layout import Button

_logger = logging.getLogger(__name__)


class LiwanNotifyMail(models.AbstractModel):
    """The email that goes with a bell row: one bilingual message from the tenant's no-reply sender, sent after the commit.

    No elevation: ``liwan.outbound.mail`` reads the sender through the cached ``ir.config_parameter`` accessor and
    sends on its own cursor as the same user. A missing sender or recipient address, or a failed send, is logged
    and never fails the request.
    """
    _name = 'liwan.notify.mail'
    _description = 'LiwanOS notification email'
    _liwan_scope = 'global'

    @api.model
    def _liwan_send(self, user, subject, kicker, blocks, action=None):
        """Queue one email to ``user`` for after the commit, in the shared layout of ``liwan_core``.

        ``kicker`` is the (Arabic, English) tag and ``blocks`` the body; ``action`` is an optional
        ``(Arabic label, English label, path)`` that becomes the one button, linking to that page of the tenant.
        """
        outbound = self.env['liwan.outbound.mail']
        sender = outbound._liwan_sender()
        if not sender:
            _logger.warning('notification email skipped: no sender address is configured (mail.default.from)')
            return
        if not user.email or '@' not in user.email:
            _logger.warning('notification email skipped: user %s has no email address', user.id)
            return
        base_url = outbound._liwan_base_url()
        if action and not base_url:
            _logger.warning('notification email sent without its button: web.base.url is not a valid address')
        elif action:
            label_ar, label_en, path = action
            blocks = (*blocks, Button(label_ar, label_en, f'{base_url}{path}'))
        message = outbound._liwan_compose(sender, user.email, subject, kicker, blocks, base_url)
        outbound._liwan_send_after_commit('notification email', self.env.uid, lambda env: message)
