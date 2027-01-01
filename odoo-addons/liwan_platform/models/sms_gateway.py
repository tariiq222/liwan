# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models
from odoo.exceptions import AccessDenied, ValidationError

from odoo.addons.liwan_core.models.sms_gateway import (
    _SIGNIN_DELIVERY,
    _signin_delivery_valid,
)


class LiwanPlatformSmsGateway(models.AbstractModel):
    """A demo workspace delivers no SMS: the channel is unavailable, so core ``_liwan_send`` refuses before any provider."""
    _inherit = 'liwan.sms.gateway'

    @api.model
    def _liwan_demo(self):
        return not self.env['liwan.entitlement.service']._liwan_external_comms_allowed()

    @api.model
    def _liwan_sms_available(self):
        return not self._liwan_demo() and super()._liwan_sms_available()

    @api.model
    def _liwan_signin_user_allowed(self, user):
        if not super()._liwan_signin_user_allowed(user):
            return False
        try:
            return self.env['liwan.entitlement.service']._liwan_assert_login_allowed(user)
        except AccessDenied:
            return False

    @api.model
    def _liwan_code_delivery_allowed(self, purpose):
        return (super()._liwan_code_delivery_allowed(purpose) and not self._liwan_demo()
                and (purpose == 'signin' or not self.env['liwan.entitlement.service']._liwan_restore_hold_active()))

    @api.model
    def _liwan_require_delivery(self, channel, destination, body):
        # Unheld demo email retains its existing no-queue behavior in the mail owner.
        held = self.env['liwan.entitlement.service']._liwan_restore_hold_active()
        if (channel == 'sms' or held) and (self._liwan_demo() or (
                held and not _signin_delivery_valid(self.env, _SIGNIN_DELIVERY.get(), channel, destination, body))):
            msg = 'channel_unavailable'
            raise ValidationError(msg)
        return super()._liwan_require_delivery(channel, destination, body)

    @api.model
    def _liwan_authentica_exhausted(self):
        # The backup's balance query is provider work too; it may only follow the validated sign-in send.
        scope = _SIGNIN_DELIVERY.get()
        if self._liwan_demo() or (self.env['liwan.entitlement.service']._liwan_restore_hold_active()
                                 and not _signin_delivery_valid(self.env, scope, 'sms')):
            msg = 'channel_unavailable'
            raise ValidationError(msg)
        return super()._liwan_authentica_exhausted()

    @api.model
    def _liwan_send_authentica(self, mobile, code):
        self._liwan_require_delivery('sms', mobile, code)
        return super()._liwan_send_authentica(mobile, code)

    @api.model
    def _liwan_send_twilio(self, mobile, code):
        self._liwan_require_delivery('sms', mobile, code)
        return super()._liwan_send_twilio(mobile, code)


class LiwanPlatformLoginCodeQuota(models.Model):
    """The tenant's daily SMS budgets follow the purchased seats."""
    _inherit = 'liwan.login.code.quota'

    @api.model
    def _liwan_seat_count(self):
        """``users.limit``; a plan without a seat limit is sized by the accounts that can hold a seat."""
        entitlement = self.env['liwan.entitlement.service']
        limit = entitlement._liwan_limit_value('users.limit')
        return len(entitlement._liwan_seat_users()) if limit is None else limit


class LiwanPlatformLoginCodeAllowances(models.AbstractModel):
    _inherit = 'liwan.entitlement.service'

    @api.model
    def _liwan_read_only_allowances(self):
        """The budget alert is the system's own bookkeeping: whoever may still ask for a code may write it."""
        allowances = super()._liwan_read_only_allowances()
        allowances['plumbing'] |= {'liwan.login.code.alert'}
        return allowances
