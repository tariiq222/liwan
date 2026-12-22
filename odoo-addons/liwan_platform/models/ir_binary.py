# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models
from odoo.exceptions import AccessError


class LiwanPlatformIrBinary(models.AbstractModel):
    _inherit = 'ir.binary'

    def _find_record(self, xmlid=None, res_model='ir.attachment', res_id=None,
                     access_token=None, field=None):
        record = super()._find_record(
            xmlid=xmlid, res_model=res_model, res_id=res_id,
            access_token=access_token, field=field,
        )
        service = self.env['liwan.entitlement.service']
        user = self.env.user
        state = service._liwan_effective_state()
        refusal = 'demo_expired' if state == 'demo_expired' else 'tenant_suspended'
        if service._liwan_session_forbidden(user):
            raise AccessError(refusal)
        if (
            access_token
            and state in ('suspended', 'demo_expired', 'payment_suspended')
            and (state == 'demo_expired' or not service._liwan_support_login_allowed(user))
            and not self._liwan_public_branding_record(record)
        ):
            raise AccessError(refusal)
        if record._name == 'ir.attachment':
            record._liwan_assert_no_url_bytes()
        return record

    def _liwan_public_branding_record(self, record):
        if record._name == 'res.company':
            return True
        if record._name == 'ir.attachment':
            return record.res_model == 'res.company' and record.res_field in ('logo', 'logo_web')
        return False
