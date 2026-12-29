# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import models

from odoo.addons.liwan_core.models.account_fence import ALL_FIELDS


class LiwanAuthPasskeyKey(models.Model):
    _inherit = 'auth.passkey.key'
    _liwan_demo_credentials = True
    # Stock names no other holder: a key signs in the user who created it.
    _liwan_account_fields = ALL_FIELDS
    _liwan_account_owner = 'create_uid'
