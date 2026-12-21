# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import fields, models

from .constants import PAID_NOTICE_TEXT, SETTINGS_REFRESH
from odoo.addons.liwan_inbox.adapters import meta_catalog


class LiwanInboxChannel(models.Model):
    _inherit = 'liwan.inbox.channel'

    # Meta's commerce settings of the phone number (a mirror, read at most every SETTINGS_REFRESH) and its number
    # as customers see it (the click-to-chat link of catalog items).
    commerce_cart_enabled = fields.Boolean()
    commerce_catalog_visible = fields.Boolean()
    commerce_settings_read_at = fields.Datetime()
    commerce_phone = fields.Char()
    # The notice sent to the customer once an order is paid (inside the reply window only).
    paid_notice_enabled = fields.Boolean(default=True)
    paid_notice_text = fields.Char(default=PAID_NOTICE_TEXT)

    def _liwan_catalog(self):
        """The catalog of this channel's WhatsApp account (empty when none is connected)."""
        self.ensure_one()
        Catalog = self.env['liwan.inbox.catalog']
        if self.kind != 'whatsapp' or (self._liwan_is_twilio() and not self._liwan_has_meta()):
            return Catalog
        return Catalog.search([
            ('business_account_id', '=', self._liwan_meta_connection().external_id), ('company_id', '=', self.owner_company_id.id),
        ], limit=1)

    def _liwan_catalog_id(self):
        self.ensure_one()
        if not self.env['liwan.inbox.catalog']._liwan_enabled():
            return False
        return self._liwan_catalog().meta_catalog_id or False

    def _liwan_read_commerce(self, force=False):
        """Refresh the mirror of Meta's commerce settings and phone number unless it is recent."""
        self.ensure_one()
        now = fields.Datetime.now()
        if not force and self.commerce_settings_read_at and now - self.commerce_settings_read_at < SETTINGS_REFRESH:
            return
        credentials = self._liwan_credentials()
        settings = meta_catalog.get_commerce_settings(credentials)
        values = {
            'commerce_cart_enabled': settings['cart_enabled'], 'commerce_catalog_visible': settings['catalog_visible'],
            'commerce_settings_read_at': now,
        }
        if not self.commerce_phone:
            values['commerce_phone'] = meta_catalog.get_display_phone(credentials) or False
        self.write(values)
